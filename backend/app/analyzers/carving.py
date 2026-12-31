"""Safe binwalk signature scanning, foremost carving, and bounded archive extraction."""

from __future__ import annotations

import bz2
import ctypes
import errno
import gzip
import hashlib
import logging
import lzma
import os
import posixpath
import re
import selectors
import shutil
import signal
import stat
import struct
import sys
import tarfile
import tempfile
import threading
import uuid
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import IO, Any

from app.analyzers.base import (
    AnalyzerContext,
    AnalyzerResult,
    AnalyzerStatus,
    BaseAnalyzer,
)
from app.analyzers.registry import register_analyzer
from app.utils.runner import RunResult, run_tool

logger = logging.getLogger(__name__)

DEFAULT_MAX_EXTRACTED_BYTES = 20 * 1024 * 1024  # 20 MiB total budget across all outputs
DEFAULT_MAX_SINGLE_FILE_BYTES = 10 * 1024 * 1024  # 10 MiB per extracted/carved file
DEFAULT_MAX_EXTRACTED_FILES = 100
DEFAULT_MAX_RECURSION_DEPTH = 3
DEFAULT_MAX_RAW_CARVED_FILES = 150
DEFAULT_MAX_AUDIT_BYTES = 1024 * 1024  # 1 MiB cap for foremost audit.txt
DEFAULT_MAX_COMPRESSION_RATIO = 100.0
DEFAULT_COMPRESSION_RATIO_FLOOR_BYTES = 64 * 1024
DEFAULT_MAX_ARCHIVE_SCAN_ENTRIES = 1000
DEFAULT_MAX_TRAVERSAL_ENTRIES = 2000
MAX_OUTPUT_CHARS = 65_536
MAX_META_LIST_ITEMS = 200
_STREAM_CHUNK_BYTES = 65_536
_WATCHDOG_POLL_INTERVAL = 0.002
_MAX_SIGNATURES_SHOWN = 2000
_ZLIB_PROBE_MAX_BYTES = 65_536

_BINWALK_LINE_RE = re.compile(r"^\s*(\d+)\s+(0x[0-9A-Fa-f]+)\s+(.+?)\s*$")
_FOREMOST_ENTRY_RE = re.compile(
    r"^\s*(\d+):\s+(\S+)\s+(\d+(?:\.\d+)?)\s*([KMG]?B)\s+(\d+)\s*(?:(.+))?$",
    re.IGNORECASE,
)

# Maps magic-byte prefixes / MIME subtypes to extensions foremost writes for self-matches.
_IMAGE_FAMILY_EXTS: dict[str, frozenset[str]] = {
    "png": frozenset({"png"}),
    "jpeg": frozenset({"jpg", "jpeg"}),
    "jpg": frozenset({"jpg", "jpeg"}),
    "gif": frozenset({"gif"}),
    "bmp": frozenset({"bmp"}),
    "tiff": frozenset({"tif", "tiff"}),
    "webp": frozenset({"webp"}),
}

_ARCHIVE_SIGNATURES: tuple[tuple[str, str], ...] = (
    ("zip archive", ".zip"),
    ("posix tar archive", ".tar"),
    ("gzip compressed", ".gz"),
    ("bzip2 compressed", ".bz2"),
    ("xz compressed", ".xz"),
    ("lzma compressed", ".lzma"),
    ("zlib compressed", ".zlib"),
)


@dataclass(frozen=True, slots=True)
class BinwalkSignature:
    """Single parsed row from a ``binwalk`` signature scan."""

    offset: int
    hex_offset: str
    description: str


@dataclass(frozen=True, slots=True)
class ForemostAuditEntry:
    """Single parsed carved-file row from foremost ``audit.txt``."""

    num: int
    filename: str
    size_text: str
    offset: int
    comment: str


@dataclass(frozen=True, slots=True)
class CarvedArtifact:
    """Metadata for a safely staged and verified output file."""

    rel_path: str
    tool: str
    size: int
    sha256: str
    depth: int = 0
    source_offset: int | None = None
    origin_archive: str | None = None

    def to_meta(self) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "path": self.rel_path,
            "tool": self.tool,
            "size": self.size,
            "sha256": self.sha256,
            "depth": self.depth,
        }
        if self.source_offset is not None:
            entry["offset"] = self.source_offset
        if self.origin_archive is not None:
            entry["origin"] = self.origin_archive
        return entry


@dataclass
class ExtractionSecurityState:
    """Tracks neutralised path traversal, symlinks, and zip-bomb resource limits."""

    max_bytes: int
    max_single_bytes: int
    max_files: int
    max_depth: int
    max_ratio: float = DEFAULT_MAX_COMPRESSION_RATIO
    bytes_used: int = 0
    live_disk_bytes: int = 0
    peak_disk_bytes: int = 0
    files_written: int = 0
    zip_slip_blocked: int = 0
    symlink_blocked: int = 0
    zip_bomb_blocked: bool = False
    depth_limit_hit: bool = False
    live_quota_aborted: bool = False
    blocked_entries: list[str] = field(default_factory=list)
    limit_reasons: list[str] = field(default_factory=list)

    def reserve_disk_bytes(self, amount: int, label: str) -> None:
        """Enforce aggregate disk budget before writing any bytes to disk."""
        if amount <= 0:
            return
        if (
            self.live_disk_bytes + amount > self.max_bytes
            or self.bytes_used + amount > self.max_bytes
        ):
            self.record_bomb_stop(
                f"{label}: total extraction exceeds {self.max_bytes:,}-byte limit"
            )
            raise _ExtractionBudgetError
        self.live_disk_bytes += amount
        self.peak_disk_bytes = max(self.peak_disk_bytes, self.live_disk_bytes)

    def release_disk_bytes(self, amount: int) -> None:
        """Release live disk accounting after deleting temporary or duplicate files."""
        if amount > 0:
            self.live_disk_bytes = max(0, self.live_disk_bytes - amount)

    def sync_peak_disk_bytes(self, measured_bytes: int) -> None:
        """Update observed high-water disk usage across the carving workspace."""
        self.peak_disk_bytes = max(self.peak_disk_bytes, measured_bytes)

    def record_blocked(self, category: str, detail: str) -> None:
        if category == "zip_slip":
            self.zip_slip_blocked += 1
        elif category == "symlink":
            self.symlink_blocked += 1
        if len(self.blocked_entries) < 25:
            self.blocked_entries.append(detail[:160])

    def record_bomb_stop(self, reason: str) -> None:
        self.zip_bomb_blocked = True
        if reason not in self.limit_reasons and len(self.limit_reasons) < 10:
            self.limit_reasons.append(reason)

    def record_depth_limit(self, reason: str) -> None:
        self.depth_limit_hit = True
        self.zip_bomb_blocked = True
        if reason not in self.limit_reasons and len(self.limit_reasons) < 10:
            self.limit_reasons.append(reason)

    @property
    def remaining_bytes(self) -> int:
        return max(0, min(self.max_bytes - self.bytes_used, self.max_bytes - self.live_disk_bytes))

    @property
    def remaining_files(self) -> int:
        return max(0, self.max_files - self.files_written)


class _ExtractionBudgetError(Exception):
    """Raised immediately inside streaming extractors when a quota is reached."""


class UnsafeArchivePathError(ValueError):
    """Raised when an archive member attempts path traversal or escapes the sandbox."""


def parse_binwalk_output(stdout: str) -> list[BinwalkSignature]:
    """Parse ``binwalk`` stdout lines into structured signature records."""
    entries: list[BinwalkSignature] = []
    for line in stdout.splitlines():
        match = _BINWALK_LINE_RE.match(line)
        if not match:
            continue
        offset = int(match.group(1))
        hex_offset = match.group(2)
        description = match.group(3).strip()
        entries.append(
            BinwalkSignature(offset=offset, hex_offset=hex_offset, description=description)
        )
        if len(entries) >= _MAX_SIGNATURES_SHOWN:
            break
    return entries


def parse_foremost_audit(audit_text: str) -> list[ForemostAuditEntry]:
    """Parse carved-entry rows from foremost ``audit.txt``."""
    entries: list[ForemostAuditEntry] = []
    for line in audit_text.splitlines():
        match = _FOREMOST_ENTRY_RE.match(line)
        if not match:
            continue
        entries.append(
            ForemostAuditEntry(
                num=int(match.group(1)),
                filename=match.group(2),
                size_text=f"{match.group(3)} {match.group(4)}",
                offset=int(match.group(5)),
                comment=(match.group(6) or "").strip(),
            )
        )
    return entries


def _detect_image_family(file_path: Path, mime: str) -> str:
    """Identify the uploaded image's real format family from magic bytes then MIME."""
    try:
        with file_path.open("rb") as fh:
            head = fh.read(16)
    except OSError:
        head = b""

    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head.startswith(b"BM"):
        return "bmp"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return "tiff"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "webp"

    subtype = mime.split(";", 1)[0].strip().lower().partition("/")[2]
    return subtype


def _sha256_file(path: Path) -> tuple[int, str]:
    """Compute file size and SHA-256 hex digest without following symlinks."""
    digest = hashlib.sha256()
    total = 0
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError("Refusing to hash non-regular file")
        with os.fdopen(fd, "rb", closefd=False) as fh:
            while chunk := fh.read(_STREAM_CHUNK_BYTES):
                total += len(chunk)
                digest.update(chunk)
    finally:
        os.close(fd)
    return total, digest.hexdigest()


def _read_foremost_audit_bounded(
    foremost_dir: Path, max_bytes: int = DEFAULT_MAX_AUDIT_BYTES
) -> tuple[str | None, str | None]:
    """Read ``audit.txt`` strictly inside *foremost_dir*, rejecting symlinks and capping size."""
    if not foremost_dir.exists() or foremost_dir.is_symlink() or not foremost_dir.is_dir():
        return None, None

    audit_path = foremost_dir / "audit.txt"
    if not audit_path.exists() and not audit_path.is_symlink():
        return None, None
    if audit_path.is_symlink():
        return None, "Skipped foremost audit.txt: symlink rejected"

    try:
        dir_resolved = foremost_dir.resolve(strict=True)
        audit_resolved = audit_path.resolve(strict=True)
    except OSError:
        return None, "Skipped foremost audit.txt: unable to resolve path safely"

    if not audit_resolved.is_relative_to(dir_resolved) or audit_resolved == dir_resolved:
        return None, "Skipped foremost audit.txt: path escapes foremost directory"

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(audit_path, flags)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EACCES):
            return None, "Skipped foremost audit.txt: symlink or inaccessible file rejected"
        return None, None

    chunks: list[bytes] = []
    total = 0
    truncated = False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "Skipped foremost audit.txt: non-regular file rejected"
        with os.fdopen(fd, "rb", closefd=False) as fh:
            while total <= max_bytes:
                to_read = min(_STREAM_CHUNK_BYTES, (max_bytes + 1) - total)
                chunk = fh.read(to_read)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
    except OSError:
        return None, "Skipped foremost audit.txt: read error"
    finally:
        os.close(fd)

    raw = b"".join(chunks)
    if len(raw) > max_bytes:
        raw = raw[:max_bytes]
        truncated = True
    note = f"foremost audit.txt truncated at {max_bytes:,}-byte limit" if truncated else None
    return raw.decode("utf-8", errors="replace"), note


def _is_trivial_self_match(
    carved_path: Path,
    carved_size: int,
    carved_sha256: str,
    orig_size: int,
    orig_sha256: str,
    orig_family: str,
    audit_by_name: dict[str, ForemostAuditEntry],
) -> bool:
    """Return True if a foremost output merely re-carves the original container image."""
    if carved_sha256 == orig_sha256 and carved_size == orig_size:
        return True

    entry = audit_by_name.get(carved_path.name)
    ext = carved_path.suffix.lstrip(".").lower()
    expected_exts = _IMAGE_FAMILY_EXTS.get(orig_family, frozenset())
    if entry is not None and entry.offset == 0 and ext in expected_exts:
        return True

    return bool(entry is None and ext in expected_exts and carved_size == orig_size)


def sanitize_member_path(raw_name: str, base_dir: Path) -> Path:
    """Resolve an archive member path strictly inside *base_dir* or raise UnsafeArchivePathError."""
    if not raw_name or "\x00" in raw_name:
        raise UnsafeArchivePathError(f"Invalid empty or NUL path: {raw_name!r}")

    normalized_slashes = raw_name.replace("\\", "/")
    if normalized_slashes.startswith(("/", "//")):
        raise UnsafeArchivePathError(f"Absolute or UNC path rejected: {raw_name!r}")

    win_path = PureWindowsPath(raw_name)
    win_norm = PureWindowsPath(normalized_slashes)
    if win_path.drive or win_norm.drive or (len(normalized_slashes) >= 2 and normalized_slashes[1] == ":"):
        raise UnsafeArchivePathError(f"Drive-prefixed path rejected: {raw_name!r}")

    posix = PurePosixPath(posixpath.normpath(normalized_slashes))
    clean_parts: list[str] = []
    for part in normalized_slashes.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise UnsafeArchivePathError(f"Parent traversal segment rejected: {raw_name!r}")
        clean_parts.append(part)

    if not clean_parts or ".." in posix.parts:
        raise UnsafeArchivePathError(f"Empty or traversing path rejected: {raw_name!r}")

    base_resolved = base_dir.resolve()
    candidate = base_dir.joinpath(*clean_parts)

    # Reject any pre-existing symlink along parent segments inside base_dir.
    probe = base_dir
    for part in clean_parts:
        probe = probe / part
        if probe.is_symlink():
            raise UnsafeArchivePathError(f"Symlink component rejected: {raw_name!r}")

    resolved = candidate.resolve()
    if not resolved.is_relative_to(base_resolved) or resolved == base_resolved:
        raise UnsafeArchivePathError(f"Path escapes extraction root: {raw_name!r}")
    return candidate


def _measure_dir_usage(root: Path) -> tuple[int, int, bool]:
    """Measure live disk bytes, file count, and whether any symlink/special file appeared."""
    if not root.exists():
        return 0, 0, False
    total_bytes = 0
    file_count = 0
    unsafe_entry = False
    seen_inodes: set[tuple[int, int]] = set()
    stack: list[Path] = [root]

    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    mode = st.st_mode
                    if stat.S_ISLNK(mode) or not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                        unsafe_entry = True
                    if stat.S_ISDIR(mode):
                        stack.append(Path(entry.path))
                    elif stat.S_ISREG(mode):
                        file_count += 1
                        key = (st.st_dev, st.st_ino)
                        if key not in seen_inodes:
                            seen_inodes.add(key)
                            total_bytes += max(st.st_size, st.st_blocks * 512)
        except OSError:
            continue
    return total_bytes, file_count, unsafe_entry


def _terminate_process_group(pgid: int) -> None:
    """Immediately terminate only the tracked child process group."""
    if pgid <= 0:
        return
    if os.name == "posix":
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    else:
        try:
            os.kill(pgid, signal.SIGTERM)
        except OSError:
            pass


_INOTIFY_EVENT_HDR = struct.Struct("iIII")
_IN_MODIFY = 0x00000002
_IN_ATTRIB = 0x00000004
_IN_CLOSE_WRITE = 0x00000008
_IN_MOVED_TO = 0x00000080
_IN_CREATE = 0x00000100
_IN_ISDIR = 0x40000000
_INOTIFY_MASK = _IN_CREATE | _IN_MODIFY | _IN_ATTRIB | _IN_CLOSE_WRITE | _IN_MOVED_TO


def _load_linux_libc() -> Any | None:
    """Return ctypes libc handle supporting Linux inotify_init1, or None."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        if not hasattr(libc, "inotify_init1") or not hasattr(libc, "inotify_add_watch"):
            return None
        libc.inotify_init1.argtypes = [ctypes.c_int]
        libc.inotify_init1.restype = ctypes.c_int
        libc.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        libc.inotify_add_watch.restype = ctypes.c_int
        return libc
    except OSError:
        return None


class _InotifyTreeWatcher:
    """Event-driven Linux inotify directory tree watcher for immediate write detection."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._libc = _load_linux_libc()
        self.fd: int = -1
        self._wd_to_path: dict[int, Path] = {}
        self._watched_paths: set[Path] = set()
        if self._libc is not None:
            flags = getattr(os, "O_NONBLOCK", 0o4000) | getattr(os, "O_CLOEXEC", 0o2000000)
            fd = self._libc.inotify_init1(flags)
            if fd >= 0:
                self.fd = fd

    @property
    def available(self) -> bool:
        return self.fd >= 0

    def sync_watches(self) -> None:
        """Register inotify watches on *root* and any newly created non-symlink subdirectories."""
        if not self.available or not self.root.exists() or self.root.is_symlink():
            return
        self._add_watch_dir(self.root)
        stack = [self.root]
        while stack:
            current = stack.pop()
            try:
                with os.scandir(current) as it:
                    for entry in it:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                sub = Path(entry.path)
                                self._add_watch_dir(sub)
                                stack.append(sub)
                        except OSError:
                            continue
            except OSError:
                continue

    def _add_watch_dir(self, directory: Path) -> None:
        if not self.available or directory in self._watched_paths or directory.is_symlink():
            return
        assert self._libc is not None
        wd = self._libc.inotify_add_watch(self.fd, os.fsencode(directory), _INOTIFY_MASK)
        if wd >= 0:
            self._wd_to_path[wd] = directory
            self._watched_paths.add(directory)

    def drain_events(self) -> None:
        """Drain queued inotify events and attach watches to newly created subdirectories."""
        if not self.available:
            return
        while True:
            try:
                buf = os.read(self.fd, 65_536)
            except BlockingIOError:
                break
            except OSError:
                break
            if not buf:
                break
            offset = 0
            while offset + _INOTIFY_EVENT_HDR.size <= len(buf):
                wd, mask, _cookie, name_len = _INOTIFY_EVENT_HDR.unpack_from(buf, offset)
                offset += _INOTIFY_EVENT_HDR.size
                raw_name = buf[offset : offset + name_len].split(b"\x00", 1)[0]
                offset += name_len
                if (mask & _IN_ISDIR) and raw_name and wd in self._wd_to_path:
                    subdir = self._wd_to_path[wd] / os.fsdecode(raw_name)
                    self._add_watch_dir(subdir)

    def close(self) -> None:
        if self.fd >= 0:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = -1


class _LiveQuotaWatchdog:
    """Monitors an extraction directory while a single spawned process group runs."""

    def __init__(
        self,
        watch_dir: Path,
        *,
        max_bytes: int,
        max_files: int,
        poll_interval: float | None = None,
    ) -> None:
        self.watch_dir = watch_dir
        self.max_bytes = max_bytes
        self.max_files = max_files
        self.poll_interval = _WATCHDOG_POLL_INTERVAL if poll_interval is None else poll_interval
        self.stop_event = threading.Event()
        self.cancel_event = threading.Event()
        self.abort_reason: str | None = None
        self.peak_bytes = 0
        self.peak_files = 0
        self._lock = threading.Lock()
        self._pgid: int | None = None
        self._killed = False
        self._exited = False
        self._final_scan_done = False
        self._final_exceeded = False
        self._thread = threading.Thread(target=self._run, name="carving-quota-watchdog", daemon=True)

    def bind_pgid(self, pgid: int) -> None:
        """Bind the active spawned process-group ID; terminate immediately if already aborted."""
        should_kill = False
        with self._lock:
            if self._exited:
                return
            self._pgid = pgid
            if self.abort_reason is not None and not self._killed:
                self._killed = True
                self._pgid = None
                should_kill = True
        if should_kill:
            _terminate_process_group(pgid)

    def mark_exited(self, _pgid: int | None = None) -> None:
        """Disarm process-group signaling once the spawned child process exits."""
        with self._lock:
            self._exited = True
            self._pgid = None

    def _trigger_abort(self, reason: str) -> None:
        pgid_to_kill: int | None = None
        with self._lock:
            if self.abort_reason is None:
                self.abort_reason = reason
            self.cancel_event.set()
            if not self._exited and self._pgid is not None and not self._killed:
                self._killed = True
                pgid_to_kill = self._pgid
                self._pgid = None
        if pgid_to_kill is not None:
            _terminate_process_group(pgid_to_kill)

    def _scan_violation(self) -> str | None:
        """Measure staging directory without signaling any process group."""
        total_bytes, file_count, unsafe_entry = _measure_dir_usage(self.watch_dir)
        self.peak_bytes = max(self.peak_bytes, total_bytes)
        self.peak_files = max(self.peak_files, file_count)

        if unsafe_entry:
            return "Tool produced unsafe symlink or special file"
        if total_bytes > self.max_bytes:
            return f"Tool disk write limit exceeded ({total_bytes:,} > {self.max_bytes:,} bytes)"
        if file_count > self.max_files:
            return f"Tool output file count exceeded ({file_count} > {self.max_files})"
        return None

    def _enforce_live_usage(self) -> bool:
        """Check staging usage during active execution and kill the live process group if over."""
        reason = self._scan_violation()
        if reason is None:
            return False
        self._trigger_abort(reason)
        return True

    def start(self) -> None:
        self._thread.start()

    def validate_final_usage(self) -> bool:
        """Run a single post-exit validation scan without signaling any process group."""
        self.mark_exited()
        if self._final_scan_done:
            return self._final_exceeded

        reason = self._scan_violation()
        if reason is not None:
            with self._lock:
                if self.abort_reason is None:
                    self.abort_reason = reason
                self.cancel_event.set()

        self._final_exceeded = reason is not None or self.abort_reason is not None
        self._final_scan_done = True
        return self._final_exceeded

    def stop(self) -> None:
        """Stop the background monitor and drop the process-group reference without validating."""
        self.mark_exited()
        self.stop_event.set()
        self._thread.join(timeout=1.5)

    def _run(self) -> None:
        watcher = _InotifyTreeWatcher(self.watch_dir)
        selector: selectors.DefaultSelector | None = None
        if watcher.available:
            selector = selectors.DefaultSelector()
            selector.register(watcher.fd, selectors.EVENT_READ)
            watcher.sync_watches()
        try:
            while not self.stop_event.is_set():
                if watcher.available and selector is not None:
                    watcher.sync_watches()
                    selector.select(timeout=self.poll_interval)
                    watcher.drain_events()
                else:
                    if self.stop_event.wait(self.poll_interval):
                        break
                if self.stop_event.is_set():
                    break
                if self._enforce_live_usage():
                    return
        finally:
            if selector is not None:
                selector.close()
            watcher.close()


def _stream_copy_bounded(
    src: IO[bytes],
    dest_path: Path,
    security: ExtractionSecurityState,
    *,
    label: str,
    compressed_size: int | None = None,
) -> tuple[int, str]:
    """Stream *src* into *dest_path* checking aggregate write-time budgets and ratio per chunk."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    digest = hashlib.sha256()

    try:
        with dest_path.open("wb") as out_fh:
            while chunk := src.read(_STREAM_CHUNK_BYTES):
                next_written = written + len(chunk)
                if next_written > security.max_single_bytes:
                    security.record_bomb_stop(
                        f"{label}: single file exceeds {security.max_single_bytes:,}-byte limit"
                    )
                    raise _ExtractionBudgetError
                if (
                    compressed_size is not None
                    and compressed_size > 0
                    and next_written > DEFAULT_COMPRESSION_RATIO_FLOOR_BYTES
                ):
                    ratio = next_written / compressed_size
                    if ratio > security.max_ratio:
                        security.record_bomb_stop(
                            f"{label}: compression ratio {ratio:.1f}:1 exceeds {security.max_ratio:.0f}:1 limit"
                        )
                        raise _ExtractionBudgetError
                security.reserve_disk_bytes(len(chunk), label)
                try:
                    out_fh.write(chunk)
                except BaseException:
                    security.release_disk_bytes(len(chunk))
                    raise
                digest.update(chunk)
                written = next_written
                security.bytes_used += len(chunk)
    except BaseException:
        dest_path.unlink(missing_ok=True)
        security.release_disk_bytes(written)
        security.bytes_used = max(0, security.bytes_used - written)
        raise

    return written, digest.hexdigest()


def _detect_archive_suffix(path: Path) -> str | None:
    """Return canonical archive extension from suffix or magic header if supported."""
    name_lower = path.name.lower()
    for ext in (".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz", ".zip", ".tar", ".gz", ".bz2", ".xz"):
        if name_lower.endswith(ext):
            return ext
    try:
        with path.open("rb") as fh:
            head = fh.read(520)
    except OSError:
        return None

    if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return ".zip"
    if head.startswith(b"\x1f\x8b\x08"):
        return ".gz"
    if head.startswith(b"BZh"):
        return ".bz2"
    if head.startswith(b"\xfd7zXZ\x00"):
        return ".xz"
    if len(head) >= 265 and head[257:262] == b"ustar":
        return ".tar"
    return None


def _is_zip_info_unsafe_link(info: zipfile.ZipInfo) -> bool:
    """Return True when ZipInfo POSIX file mode encodes a symlink or special file."""
    unix_mode = info.external_attr >> 16
    if unix_mode == 0:
        return False
    fmt = stat.S_IFMT(unix_mode)
    return fmt not in (0, stat.S_IFREG, stat.S_IFDIR)


def _extract_archive_recursive(
    archive_path: Path,
    extract_root: Path,
    rel_prefix: str,
    security: ExtractionSecurityState,
    *,
    tool_label: str,
    depth: int,
    origin_name: str,
) -> list[CarvedArtifact]:
    """Safely unpack ZIP/TAR/compressed archives within depth, file-count, and byte limits."""
    suffix = _detect_archive_suffix(archive_path)
    if suffix is None:
        return []

    if depth > security.max_depth:
        security.record_depth_limit(
            f"{origin_name}: archive nesting exceeds max depth {security.max_depth}"
        )
        return []

    results: list[CarvedArtifact] = []
    nested_queue: list[tuple[Path, str, str]] = []

    if suffix == ".zip":
        results.extend(
            _extract_zip(
                archive_path,
                extract_root,
                rel_prefix,
                security,
                tool_label=tool_label,
                depth=depth,
                origin_name=origin_name,
                nested_queue=nested_queue,
            )
        )
    elif suffix in (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz"):
        results.extend(
            _extract_tar(
                archive_path,
                extract_root,
                rel_prefix,
                security,
                tool_label=tool_label,
                depth=depth,
                origin_name=origin_name,
                nested_queue=nested_queue,
            )
        )
    elif suffix in (".gz", ".bz2", ".xz"):
        results.extend(
            _extract_single_compressed(
                archive_path,
                suffix,
                extract_root,
                rel_prefix,
                security,
                tool_label=tool_label,
                depth=depth,
                origin_name=origin_name,
                nested_queue=nested_queue,
            )
        )

    for nested_path, nested_subprefix, nested_origin in nested_queue:
        if security.zip_bomb_blocked or security.remaining_bytes <= 0 or security.remaining_files <= 0:
            break
        nested_dest = extract_root / nested_subprefix
        results.extend(
            _extract_archive_recursive(
                nested_path,
                nested_dest,
                f"{rel_prefix}/{nested_subprefix}",
                security,
                tool_label=tool_label,
                depth=depth + 1,
                origin_name=nested_origin,
            )
        )

    return results


def _extract_zip(
    archive_path: Path,
    extract_root: Path,
    rel_prefix: str,
    security: ExtractionSecurityState,
    *,
    tool_label: str,
    depth: int,
    origin_name: str,
    nested_queue: list[tuple[Path, str, str]],
) -> list[CarvedArtifact]:
    artifacts: list[CarvedArtifact] = []
    try:
        zf = zipfile.ZipFile(archive_path, "r")
    except (zipfile.BadZipFile, OSError):
        return artifacts

    with zf:
        for scanned_entries, info in enumerate(zf.infolist(), start=1):
            if scanned_entries > DEFAULT_MAX_ARCHIVE_SCAN_ENTRIES:
                security.record_bomb_stop(
                    f"{origin_name}: archive entry count exceeds {DEFAULT_MAX_ARCHIVE_SCAN_ENTRIES}"
                )
                break
            if info.is_dir():
                continue
            if _is_zip_info_unsafe_link(info):
                security.record_blocked("symlink", f"symlink/special entry in {origin_name}: {info.filename}")
                continue
            try:
                target = sanitize_member_path(info.filename, extract_root)
            except UnsafeArchivePathError as exc:
                security.record_blocked("zip_slip", str(exc))
                continue

            if security.files_written >= security.max_files:
                security.record_bomb_stop(
                    f"{origin_name}: file count limit ({security.max_files}) reached"
                )
                break

            # Quick header check before streaming; real byte counter still governs actual inflation.
            if info.file_size > security.max_single_bytes:
                security.record_bomb_stop(
                    f"{info.filename}: declared size {info.file_size:,} exceeds single-file cap"
                )
                break
            if info.file_size > security.remaining_bytes:
                security.record_bomb_stop(
                    f"{info.filename}: declared size exceeds remaining byte budget"
                )
                break
            if (
                info.compress_size > 0
                and info.file_size > DEFAULT_COMPRESSION_RATIO_FLOOR_BYTES
                and (info.file_size / info.compress_size) > security.max_ratio
            ):
                ratio = info.file_size / info.compress_size
                security.record_bomb_stop(
                    f"{info.filename}: declared compression ratio {ratio:.1f}:1 exceeds {security.max_ratio:.0f}:1 limit"
                )
                break

            try:
                with zf.open(info, "r") as member_stream:
                    size, digest = _stream_copy_bounded(
                        member_stream,
                        target,
                        security,
                        label=info.filename,
                        compressed_size=info.compress_size,
                    )
            except _ExtractionBudgetError:
                break
            except (RuntimeError, zipfile.BadZipFile, zlib.error, EOFError, OSError):
                target.unlink(missing_ok=True)
                continue

            security.files_written += 1
            rel = f"{rel_prefix}/{target.relative_to(extract_root).as_posix()}"
            artifacts.append(
                CarvedArtifact(
                    rel_path=rel,
                    tool=tool_label,
                    size=size,
                    sha256=digest,
                    depth=depth,
                    origin_archive=origin_name,
                )
            )
            if _detect_archive_suffix(target) is not None:
                sub = f"nested_{security.files_written}"
                nested_queue.append((target, sub, info.filename))
    return artifacts


def _extract_tar(
    archive_path: Path,
    extract_root: Path,
    rel_prefix: str,
    security: ExtractionSecurityState,
    *,
    tool_label: str,
    depth: int,
    origin_name: str,
    nested_queue: list[tuple[Path, str, str]],
) -> list[CarvedArtifact]:
    artifacts: list[CarvedArtifact] = []
    try:
        with tarfile.open(archive_path, "r:*") as tf:
            scanned_entries = 0
            while (member := tf.next()) is not None:
                scanned_entries += 1
                if scanned_entries > DEFAULT_MAX_ARCHIVE_SCAN_ENTRIES:
                    security.record_bomb_stop(
                        f"{origin_name}: tar entry count exceeds {DEFAULT_MAX_ARCHIVE_SCAN_ENTRIES}"
                    )
                    break
                if member.isdir():
                    continue
                if member.issym() or member.islnk() or not member.isreg():
                    security.record_blocked("symlink", f"unsafe link/node in {origin_name}: {member.name}")
                    continue
                try:
                    target = sanitize_member_path(member.name, extract_root)
                except UnsafeArchivePathError as exc:
                    security.record_blocked("zip_slip", str(exc))
                    continue

                if security.files_written >= security.max_files:
                    security.record_bomb_stop(
                        f"{origin_name}: file count limit ({security.max_files}) reached"
                    )
                    break
                if member.size > security.max_single_bytes or member.size > security.remaining_bytes:
                    security.record_bomb_stop(f"{member.name}: tar entry exceeds byte budget")
                    break

                stream = tf.extractfile(member)
                if stream is None:
                    continue
                try:
                    with stream:
                        size, digest = _stream_copy_bounded(
                            stream, target, security, label=member.name
                        )
                except _ExtractionBudgetError:
                    break
                except (tarfile.TarError, OSError, EOFError, zlib.error):
                    target.unlink(missing_ok=True)
                    continue

                security.files_written += 1
                rel = f"{rel_prefix}/{target.relative_to(extract_root).as_posix()}"
                artifacts.append(
                    CarvedArtifact(
                        rel_path=rel,
                        tool=tool_label,
                        size=size,
                        sha256=digest,
                        depth=depth,
                        origin_archive=origin_name,
                    )
                )
                if _detect_archive_suffix(target) is not None:
                    sub = f"nested_{security.files_written}"
                    nested_queue.append((target, sub, member.name))
    except (tarfile.TarError, OSError, EOFError, lzma.LZMAError, zlib.error):
        return artifacts
    return artifacts


def _extract_single_compressed(
    archive_path: Path,
    suffix: str,
    extract_root: Path,
    rel_prefix: str,
    security: ExtractionSecurityState,
    *,
    tool_label: str,
    depth: int,
    origin_name: str,
    nested_queue: list[tuple[Path, str, str]],
) -> list[CarvedArtifact]:
    if security.files_written >= security.max_files:
        security.record_bomb_stop(f"{origin_name}: file count limit ({security.max_files}) reached")
        return []

    inner_name = archive_path.name
    if inner_name.lower().endswith(suffix) and len(inner_name) > len(suffix):
        inner_name = inner_name[: -len(suffix)]
    else:
        inner_name = f"{archive_path.stem}_decompressed"
    try:
        target = sanitize_member_path(inner_name, extract_root)
    except UnsafeArchivePathError as exc:
        security.record_blocked("zip_slip", str(exc))
        return []

    opener = {".gz": gzip.open, ".bz2": bz2.open, ".xz": lzma.open}[suffix]
    try:
        comp_size = archive_path.stat().st_size
    except OSError:
        comp_size = None
    try:
        with opener(archive_path, "rb") as stream:
            size, digest = _stream_copy_bounded(
                stream,
                target,
                security,
                label=inner_name,
                compressed_size=comp_size,
            )
    except _ExtractionBudgetError:
        return []
    except (OSError, EOFError, lzma.LZMAError, zlib.error):
        target.unlink(missing_ok=True)
        return []

    security.files_written += 1
    rel = f"{rel_prefix}/{target.relative_to(extract_root).as_posix()}"
    artifact = CarvedArtifact(
        rel_path=rel,
        tool=tool_label,
        size=size,
        sha256=digest,
        depth=depth,
        origin_archive=origin_name,
    )
    if _detect_archive_suffix(target) is not None:
        sub = f"nested_{security.files_written}"
        nested_queue.append((target, sub, inner_name))
    return [artifact]


def _png_iend_end_offset(file_path: Path) -> int | None:
    """Stream *file_path* to return the byte offset after PNG IEND, or None."""
    iend_marker = b"\x00\x00\x00\x00IEND\xaeB`\x82"
    marker_len = len(iend_marker)
    overlap = b""
    offset = 0
    try:
        with file_path.open("rb") as fh:
            while chunk := fh.read(_STREAM_CHUNK_BYTES):
                window = overlap + chunk
                pos = window.find(iend_marker)
                if pos != -1:
                    return offset - len(overlap) + pos + marker_len
                offset += len(chunk)
                overlap = window[-(marker_len - 1) :]
    except OSError:
        return None
    return None


def _find_zip_exact_end(zip_path: Path) -> int | None:
    """Locate the first valid ZIP End-of-Central-Directory boundary in *zip_path*."""
    try:
        file_size = zip_path.stat().st_size
    except OSError:
        return None
    if file_size < 22:
        return None

    eocd_sig = b"PK\x05\x06"
    overlap = b""
    base_offset = 0
    try:
        with zip_path.open("rb") as fh:
            while chunk := fh.read(_STREAM_CHUNK_BYTES):
                window = overlap + chunk
                start_idx = 0
                while True:
                    found = window.find(eocd_sig, start_idx)
                    if found == -1:
                        break
                    pos = base_offset - len(overlap) + found
                    if pos + 22 <= file_size:
                        if found + 22 <= len(window):
                            eocd = window[found : found + 22]
                        else:
                            cur = fh.tell()
                            fh.seek(pos)
                            eocd = fh.read(22)
                            fh.seek(cur)
                        if len(eocd) == 22:
                            (
                                disk_num,
                                cd_disk,
                                _disk_entries,
                                total_entries,
                                cd_size,
                                cd_offset,
                                comment_len,
                            ) = struct.unpack("<HHHHIIH", eocd[4:22])
                            end_pos = pos + 22 + comment_len
                            if (
                                disk_num == 0
                                and cd_disk == 0
                                and end_pos <= file_size
                                and cd_offset + cd_size <= pos
                            ):
                                cd_ok = total_entries == 0
                                if not cd_ok and cd_size >= 4:
                                    cur = fh.tell()
                                    fh.seek(cd_offset)
                                    cd_magic = fh.read(4)
                                    fh.seek(cur)
                                    cd_ok = cd_magic == b"PK\x01\x02"
                                if cd_ok:
                                    return end_pos
                    start_idx = found + 4
                base_offset += len(chunk)
                overlap = window[-21:]
    except OSError:
        return None
    return None


def _trim_zip_to_first_archive(
    dest_path: Path,
    size: int,
    digest: str,
    security: ExtractionSecurityState,
) -> tuple[int, str]:
    """Trim concatenated trailing data beyond the first valid ZIP EOCD boundary."""
    exact_end = _find_zip_exact_end(dest_path)
    if exact_end is None or exact_end >= size or exact_end <= 0:
        return size, digest
    with dest_path.open("r+b") as fh:
        fh.truncate(exact_end)
    surplus = size - exact_end
    security.release_disk_bytes(surplus)
    security.bytes_used = max(0, security.bytes_used - surplus)
    return _sha256_file(dest_path)


def _carve_binwalk_offset_stream(
    source_path: Path,
    sig: BinwalkSignature,
    dest_path: Path,
    security: ExtractionSecurityState,
    *,
    png_iend_end: int | None = None,
) -> tuple[int, str] | None:
    """Slice an embedded binwalk-detected archive stream into *dest_path* bounded by quota."""
    desc_lower = sig.description.lower()
    is_zip = "zip archive" in desc_lower
    is_zlib = "zlib compressed" in desc_lower
    matched_ext: str | None = None
    for needle, ext in _ARCHIVE_SIGNATURES:
        if needle in desc_lower:
            matched_ext = ext
            break
    if matched_ext is None:
        return None
    if security.files_written >= security.max_files:
        security.record_bomb_stop("binwalk carving: file count budget reached")
        return None

    try:
        file_size = source_path.stat().st_size
    except OSError:
        return None
    if sig.offset < 0 or sig.offset >= file_size:
        return None

    if is_zip:
        # Locate actual Zip slice `[sig.offset:]` safely in bounded bytes, then trim beyond EOCD.
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with source_path.open("rb") as fh:
                fh.seek(sig.offset)
                size, digest = _stream_copy_bounded(
                    fh, dest_path, security, label=f"offset_{sig.offset}.zip"
                )
        except _ExtractionBudgetError:
            return None
        size, digest = _trim_zip_to_first_archive(dest_path, size, digest, security)
        try:
            with zipfile.ZipFile(dest_path, "r"):
                pass
        except (zipfile.BadZipFile, OSError):
            # Clean up false-positive zip signature slices and refund budget cleanly.
            dest_path.unlink(missing_ok=True)
            security.release_disk_bytes(size)
            security.bytes_used = max(0, security.bytes_used - size)
            return None
        return size, digest

    if is_zlib:
        # Ignore PNG IDAT zlib streams located inside the container image before IEND.
        if png_iend_end is not None and sig.offset < png_iend_end:
            return None
        # Validate genuine appended/standalone zlib stream.
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        decompressor = zlib.decompressobj()
        written = 0
        comp_bytes = 0
        digest = hashlib.sha256()
        try:
            with source_path.open("rb") as src_fh, dest_path.open("wb") as out_fh:
                src_fh.seek(sig.offset)
                while not decompressor.eof:
                    if decompressor.unconsumed_tail:
                        in_buf = decompressor.unconsumed_tail
                    else:
                        comp_chunk = src_fh.read(_STREAM_CHUNK_BYTES)
                        if not comp_chunk:
                            break
                        comp_bytes += len(comp_chunk)
                        in_buf = comp_chunk
                    max_step = min(
                        _ZLIB_PROBE_MAX_BYTES,
                        security.remaining_bytes + 1,
                        max(1, security.max_single_bytes - written + 1),
                    )
                    plain = decompressor.decompress(in_buf, max_length=max_step)
                    next_written = written + len(plain)
                    if next_written > security.max_single_bytes:
                        security.record_bomb_stop(
                            f"zlib stream at offset {sig.offset} exceeds single-file cap"
                        )
                        raise _ExtractionBudgetError
                    if (
                        comp_bytes > 0
                        and next_written > DEFAULT_COMPRESSION_RATIO_FLOOR_BYTES
                        and (next_written / comp_bytes) > security.max_ratio
                    ):
                        ratio = next_written / comp_bytes
                        security.record_bomb_stop(
                            f"zlib stream at offset {sig.offset}: compression ratio {ratio:.1f}:1 exceeds {security.max_ratio:.0f}:1 limit"
                        )
                        raise _ExtractionBudgetError
                    if plain:
                        security.reserve_disk_bytes(len(plain), f"zlib@{sig.offset}")
                        try:
                            out_fh.write(plain)
                        except BaseException:
                            security.release_disk_bytes(len(plain))
                            raise
                        digest.update(plain)
                        written = next_written
                        security.bytes_used += len(plain)
            if not decompressor.eof or written == 0:
                dest_path.unlink(missing_ok=True)
                security.release_disk_bytes(written)
                security.bytes_used = max(0, security.bytes_used - written)
                return None
            return written, digest.hexdigest()
        except _ExtractionBudgetError:
            dest_path.unlink(missing_ok=True)
            security.release_disk_bytes(written)
            security.bytes_used = max(0, security.bytes_used - written)
            return None
        except (zlib.error, OSError):
            dest_path.unlink(missing_ok=True)
            security.release_disk_bytes(written)
            security.bytes_used = max(0, security.bytes_used - written)
            return None

    # Generic gzip/bz2/xz/tar stream at non-zero offset (avoid false-positives at 0 inside regular images).
    if sig.offset == 0:
        return None
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with source_path.open("rb") as fh:
            fh.seek(sig.offset)
            size, digest = _stream_copy_bounded(
                fh, dest_path, security, label=f"offset_{sig.offset}{matched_ext}"
            )
    except _ExtractionBudgetError:
        return None
    if _detect_archive_suffix(dest_path) is None:
        dest_path.unlink(missing_ok=True)
        security.release_disk_bytes(size)
        security.bytes_used = max(0, security.bytes_used - size)
        return None
    return size, digest


def _build_foremost_argv(file_path: Path, foremost_out: Path, max_single_bytes: int) -> list[str]:
    """Build foremost argv, adding prlimit single-file enforcement when available."""
    cmd = ["foremost", "-i", str(file_path), "-o", str(foremost_out), "-q"]
    if shutil.which("prlimit"):
        return ["prlimit", f"--fsize={max_single_bytes}", "--", *cmd]
    return cmd


def _format_carving_report(
    filename: str,
    orig_size: int,
    orig_sha256: str,
    signatures: list[BinwalkSignature],
    audit_entries: list[ForemostAuditEntry],
    skipped_self_matches: set[str],
    artifacts: list[CarvedArtifact],
    security: ExtractionSecurityState,
    tool_notes: list[str],
) -> str:
    """Render readable signature table, audit notes, security status, and merged files."""
    shown_sigs = signatures[:MAX_META_LIST_ITEMS]
    shown_audit = audit_entries[:MAX_META_LIST_ITEMS]
    shown_artifacts = artifacts[:MAX_META_LIST_ITEMS]

    lines = [
        f"File: {filename} ({orig_size:,} bytes, sha256={orig_sha256[:16]}...)",
        "",
        "=== Binwalk Signature Scan ===",
    ]
    if shown_sigs:
        lines.append(f"{'DECIMAL':<12} {'HEXADECIMAL':<14} DESCRIPTION")
        for sig in shown_sigs:
            lines.append(f"{sig.offset:<12} {sig.hex_offset:<14} {sig.description}")
        if len(signatures) > len(shown_sigs):
            lines.append(
                f"... ({len(signatures) - len(shown_sigs)} more binwalk signatures omitted)"
            )
    else:
        lines.append("No signatures reported.")

    lines.extend(["", "=== Foremost Carving Audit ==="])
    if shown_audit:
        for entry in shown_audit:
            suffix = " [ignored: container self-match]" if entry.filename in skipped_self_matches else ""
            lines.append(
                f"#{entry.num} {entry.filename} | {entry.size_text} | offset={entry.offset}{suffix}"
            )
        if len(audit_entries) > len(shown_audit):
            lines.append(
                f"... ({len(audit_entries) - len(shown_audit)} more audit entries omitted)"
            )
    else:
        lines.append("No carved entries in audit.txt.")

    lines.extend(["", "=== Merged Carved & Extracted Files ==="])
    if shown_artifacts:
        lines.append(f"{'TOOL':<18} {'SIZE':>10} {'SHA-256':<64} PATH")
        for art in shown_artifacts:
            lines.append(f"{art.tool:<18} {art.size:>10} {art.sha256:<64} {art.rel_path}")
        if len(artifacts) > len(shown_artifacts):
            lines.append(
                f"... ({len(artifacts) - len(shown_artifacts)} more files omitted)"
            )
    else:
        lines.append("No embedded files carved.")

    lines.extend(["", "=== Safety & Resource Limits ==="])
    lines.append(
        f"Extracted bytes: {security.bytes_used:,} / {security.max_bytes:,} | "
        f"Peak disk: {security.peak_disk_bytes:,} / {security.max_bytes:,} | "
        f"Files: {len(artifacts)} / {security.max_files} | "
        f"Max depth: {security.max_depth} | "
        f"Max ratio: {security.max_ratio:.0f}:1"
    )
    if security.zip_slip_blocked or security.symlink_blocked:
        lines.append(
            f"NEUTRALIZED traversal/links: zip_slip={security.zip_slip_blocked}, "
            f"symlinks={security.symlink_blocked}"
        )
    if security.zip_bomb_blocked or security.live_quota_aborted:
        lines.append(
            "NEUTRALIZED zip-bomb / resource limit: " + "; ".join(security.limit_reasons)
        )
    for note in tool_notes:
        lines.append(f"Note: {note}")

    text = "\n".join(lines) + "\n"
    if len(text) > MAX_OUTPUT_CHARS:
        marker = f"\n... [output truncated to {MAX_OUTPUT_CHARS} chars]\n"
        return text[: MAX_OUTPUT_CHARS - len(marker)] + marker
    return text


@register_analyzer
class CarvingAnalyzer(BaseAnalyzer):
    """Detect and safely carve embedded files via binwalk, foremost, and bounded extraction."""

    name = "carving"
    label = "File Carving (binwalk + foremost)"
    supported_mimes = frozenset({"image/*"})
    needs_password = False
    deep_only = False
    timeout = 60.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        try:
            info = ctx.file_path.stat()
        except OSError:
            return AnalyzerResult(status="error", summary="Unable to inspect uploaded image file")

        if not stat.S_ISREG(info.st_mode):
            return AnalyzerResult(status="error", summary="Uploaded path is not a regular file")

        orig_size, orig_sha256 = _sha256_file(ctx.file_path)
        orig_family = _detect_image_family(ctx.file_path, ctx.normalized_mime)

        security = ExtractionSecurityState(
            max_bytes=DEFAULT_MAX_EXTRACTED_BYTES,
            max_single_bytes=DEFAULT_MAX_SINGLE_FILE_BYTES,
            max_files=DEFAULT_MAX_EXTRACTED_FILES,
            max_depth=DEFAULT_MAX_RECURSION_DEPTH,
        )

        ctx.result_dir.mkdir(parents=True, exist_ok=True)
        final_dir = ctx.result_dir / self.name
        tool_notes: list[str] = []
        signatures: list[BinwalkSignature] = []
        audit_entries: list[ForemostAuditEntry] = []
        merged: list[CarvedArtifact] = []
        seen_hashes: dict[str, int] = {}
        covered_ranges: list[tuple[int, int]] = []
        skipped_self_matches: set[str] = set()

        with tempfile.TemporaryDirectory(prefix="carving-job-") as job_tmp_str:
            job_tmp = Path(job_tmp_str)
            stage_out = job_tmp / "staged"
            carved_stage = stage_out / "carved"
            extracted_stage = stage_out / "extracted"
            carved_stage.mkdir(parents=True, exist_ok=True)
            extracted_stage.mkdir(parents=True, exist_ok=True)

            # 1. Run binwalk signature scan via run_tool().
            binwalk_proc = self._run_binwalk_scan(ctx.file_path, job_tmp, tool_notes)
            if binwalk_proc is not None and binwalk_proc.timed_out:
                return AnalyzerResult(
                    status="timeout",
                    summary="binwalk signature scan timed out",
                    output=binwalk_proc.stderr or binwalk_proc.stdout,
                )
            if binwalk_proc is not None and binwalk_proc.returncode == 0:
                signatures = parse_binwalk_output(binwalk_proc.stdout)

            # 2. Run foremost carving into job_tmp with live disk-quota monitoring.
            nonce = uuid.uuid4().hex[:8]
            foremost_dir = job_tmp / f"foremost-{nonce}"
            foremost_proc, watchdog_abort = self._run_foremost(
                ctx.file_path, foremost_dir, job_tmp, security, tool_notes
            )
            if watchdog_abort is not None:
                security.live_quota_aborted = True
                security.record_bomb_stop(watchdog_abort)
            if foremost_proc is not None and foremost_proc.timed_out and watchdog_abort is None:
                return AnalyzerResult(
                    status="timeout",
                    summary="foremost carving timed out",
                    output=foremost_proc.stderr or foremost_proc.stdout,
                )

            # Parse foremost audit.txt safely (containment, symlink rejection, bounded read).
            audit_text, audit_note = _read_foremost_audit_bounded(foremost_dir)
            if audit_note is not None:
                tool_notes.append(audit_note)
            if audit_text:
                audit_entries = parse_foremost_audit(audit_text)
            audit_by_name = {entry.filename: entry for entry in audit_entries}

            self._collect_foremost_outputs(
                foremost_dir,
                carved_stage,
                extracted_stage,
                orig_size=orig_size,
                orig_sha256=orig_sha256,
                orig_family=orig_family,
                audit_by_name=audit_by_name,
                skipped_self_matches=skipped_self_matches,
                covered_ranges=covered_ranges,
                security=security,
                merged=merged,
                seen_hashes=seen_hashes,
            )
            shutil.rmtree(foremost_dir, ignore_errors=True)

            # 3. Also carve & unpack embedded archive streams indicated by binwalk signatures.
            png_iend_end = _png_iend_end_offset(ctx.file_path) if orig_family == "png" else None
            self._collect_binwalk_streams(
                ctx.file_path,
                signatures,
                carved_stage,
                extracted_stage,
                png_iend_end=png_iend_end,
                covered_ranges=covered_ranges,
                security=security,
                merged=merged,
                seen_hashes=seen_hashes,
            )

            # Publish non-empty safe results cleanly into ctx.result_dir/carving.
            self._publish_results(stage_out, final_dir, merged)

        # Determine final analyzer status cleanly.
        both_failed = (
            (binwalk_proc is None or binwalk_proc.returncode not in (0,))
            and (foremost_proc is None or foremost_proc.returncode not in (0,))
            and not security.zip_bomb_blocked
            and not merged
        )
        status: AnalyzerStatus
        if both_failed:
            status = "error"
            summary = "Both binwalk and foremost failed to run"
        elif (
            merged
            or security.zip_slip_blocked > 0
            or security.symlink_blocked > 0
            or security.zip_bomb_blocked
        ):
            status = "found"
            parts = [f"Carved/extracted {len(merged)} file(s)"]
            if signatures:
                parts.append(f"{len(signatures)} binwalk signature(s)")
            if security.zip_slip_blocked or security.symlink_blocked:
                parts.append(
                    f"blocked {security.zip_slip_blocked + security.symlink_blocked} unsafe path(s)"
                )
            if security.zip_bomb_blocked:
                parts.append("neutralised zip-bomb limits")
            summary = "; ".join(parts)[:500]
        else:
            status = "nothing"
            summary = (
                f"No hidden files carved ({len(signatures)} container signature(s))"
                if signatures
                else "No hidden files or embedded archives found"
            )

        output = _format_carving_report(
            ctx.file_path.name,
            orig_size,
            orig_sha256,
            signatures,
            audit_entries,
            skipped_self_matches,
            merged,
            security,
            tool_notes,
        )

        meta: dict[str, Any] = {
            "binwalk_signatures": [
                {
                    "offset": s.offset,
                    "hex_offset": s.hex_offset,
                    "description": s.description,
                }
                for s in signatures[:MAX_META_LIST_ITEMS]
            ],
            "binwalk_signatures_total": len(signatures),
            "binwalk_signatures_truncated": len(signatures) > MAX_META_LIST_ITEMS,
            "foremost_audit": [
                {
                    "num": e.num,
                    "filename": e.filename,
                    "size": e.size_text,
                    "offset": e.offset,
                    "comment": e.comment,
                }
                for e in audit_entries[:MAX_META_LIST_ITEMS]
            ],
            "foremost_audit_total": len(audit_entries),
            "foremost_audit_truncated": len(audit_entries) > MAX_META_LIST_ITEMS,
            "extracted_files": [art.to_meta() for art in merged[:MAX_META_LIST_ITEMS]],
            "output_truncated": len(output) >= MAX_OUTPUT_CHARS,
            "security": {
                "max_extracted_bytes": security.max_bytes,
                "extracted_bytes": security.bytes_used,
                "peak_disk_bytes": security.peak_disk_bytes,
                "max_files": security.max_files,
                "file_count": len(merged),
                "max_depth": security.max_depth,
                "max_compression_ratio": security.max_ratio,
                "zip_slip_blocked": security.zip_slip_blocked,
                "symlink_blocked": security.symlink_blocked,
                "zip_bomb_blocked": security.zip_bomb_blocked,
                "depth_limit_hit": security.depth_limit_hit,
                "live_quota_aborted": security.live_quota_aborted,
                "blocked_entries": list(security.blocked_entries),
                "limit_reasons": list(security.limit_reasons),
            },
        }

        return AnalyzerResult(
            status=status,
            summary=summary,
            output=output,
            files=[art.rel_path for art in merged],
            meta=meta,
        )

    def _run_binwalk_scan(
        self, file_path: Path, cwd: Path, notes: list[str]
    ) -> RunResult | None:
        # binwalk silently skips signature output if $HOME/.config/binwalk is not writable
        # (common in unprivileged --user containers where HOME=/).
        home = os.environ.get("HOME", "")
        child_env: dict[str, str] | None = None
        if not home or not os.path.isdir(home) or not os.access(home, os.W_OK | os.X_OK):
            child_env = dict(os.environ)
            child_env["HOME"] = str(cwd)
        try:
            proc = run_tool(
                ["binwalk", str(file_path)],
                cwd=cwd,
                timeout=min(self.timeout, 30.0),
                env=child_env,
            )
        except FileNotFoundError:
            notes.append("binwalk binary is unavailable")
            return None
        except OSError as exc:
            notes.append(f"binwalk execution failed ({type(exc).__name__})")
            return None
        if proc.returncode not in (0, None) and not proc.timed_out:
            notes.append(f"binwalk exited with code {proc.returncode}")
        return proc

    def _run_foremost(
        self,
        file_path: Path,
        foremost_dir: Path,
        cwd: Path,
        security: ExtractionSecurityState,
        notes: list[str],
    ) -> tuple[RunResult | None, str | None]:
        watchdog = _LiveQuotaWatchdog(
            foremost_dir,
            max_bytes=security.max_bytes,
            max_files=DEFAULT_MAX_RAW_CARVED_FILES,
        )
        single_cap = min(security.max_single_bytes, security.max_bytes)
        argv = _build_foremost_argv(file_path, foremost_dir, single_cap)
        proc: RunResult | None = None
        watchdog.start()
        try:
            proc = run_tool(
                argv,
                cwd=cwd,
                timeout=min(self.timeout, 30.0),
                on_spawn=watchdog.bind_pgid,
                on_exit=watchdog.mark_exited,
                cancel_event=watchdog.cancel_event,
            )
        except FileNotFoundError:
            notes.append("foremost binary is unavailable")
        except OSError as exc:
            notes.append(f"foremost execution failed ({type(exc).__name__})")
        finally:
            watchdog.stop()

        exceeded = watchdog.validate_final_usage()
        security.sync_peak_disk_bytes(watchdog.peak_bytes)
        if exceeded:
            shutil.rmtree(foremost_dir, ignore_errors=True)
            return proc, watchdog.abort_reason
        if proc is None:
            return None, None
        if proc.returncode not in (0, None) and not proc.timed_out:
            notes.append(f"foremost exited with code {proc.returncode}")
        return proc, None

    def _register_artifact(
        self,
        art: CarvedArtifact,
        merged: list[CarvedArtifact],
        seen_hashes: dict[str, int],
    ) -> bool:
        """Deduplicate identical SHA-256 carved files while merging discovering tool names."""
        existing_idx = seen_hashes.get(art.sha256)
        if existing_idx is not None:
            prev = merged[existing_idx]
            tools = prev.tool.split("+")
            if art.tool not in tools:
                merged[existing_idx] = CarvedArtifact(
                    rel_path=prev.rel_path,
                    tool="+".join([*tools, art.tool]),
                    size=prev.size,
                    sha256=prev.sha256,
                    depth=min(prev.depth, art.depth),
                    source_offset=prev.source_offset if prev.source_offset is not None else art.source_offset,
                    origin_archive=prev.origin_archive or art.origin_archive,
                )
            return False
        seen_hashes[art.sha256] = len(merged)
        merged.append(art)
        return True

    def _collect_foremost_outputs(
        self,
        foremost_dir: Path,
        carved_stage: Path,
        extracted_stage: Path,
        *,
        orig_size: int,
        orig_sha256: str,
        orig_family: str,
        audit_by_name: dict[str, ForemostAuditEntry],
        skipped_self_matches: set[str],
        covered_ranges: list[tuple[int, int]],
        security: ExtractionSecurityState,
        merged: list[CarvedArtifact],
        seen_hashes: dict[str, int],
    ) -> None:
        if not foremost_dir.exists() or foremost_dir.is_symlink() or not foremost_dir.is_dir():
            return
        foremost_resolved = foremost_dir.resolve()
        candidates: list[Path] = []
        scanned_entries = 0
        for root_str, dir_names, file_names in os.walk(foremost_dir, followlinks=False):
            root_path = Path(root_str)
            safe_dirs: list[str] = []
            for dname in sorted(dir_names):
                scanned_entries += 1
                if scanned_entries > DEFAULT_MAX_TRAVERSAL_ENTRIES:
                    security.record_bomb_stop(
                        f"foremost traversal limit ({DEFAULT_MAX_TRAVERSAL_ENTRIES}) exceeded"
                    )
                    break
                dpath = root_path / dname
                try:
                    dst_stat = dpath.lstat()
                except OSError:
                    continue
                if stat.S_ISLNK(dst_stat.st_mode):
                    security.record_blocked("symlink", f"foremost directory symlink ignored: {dname}")
                    continue
                safe_dirs.append(dname)
            dir_names[:] = safe_dirs
            if scanned_entries > DEFAULT_MAX_TRAVERSAL_ENTRIES:
                break
            for fname in sorted(file_names):
                if fname == "audit.txt":
                    continue
                scanned_entries += 1
                if scanned_entries > DEFAULT_MAX_TRAVERSAL_ENTRIES:
                    security.record_bomb_stop(
                        f"foremost traversal limit ({DEFAULT_MAX_TRAVERSAL_ENTRIES}) exceeded"
                    )
                    break
                candidates.append(root_path / fname)
            if scanned_entries > DEFAULT_MAX_TRAVERSAL_ENTRIES:
                break
        # Pass 1: move valid unique carved files into carved_stage and delete raw duplicates/self-matches
        # before archive inflation so foremost_dir cannot double workspace peak disk usage.
        staged_archives: list[tuple[Path, str, str]] = []
        for cand in candidates:
            try:
                st = cand.lstat()
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode) or not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
                security.record_blocked("symlink", f"foremost unsafe path ignored: {cand.name}")
                cand.unlink(missing_ok=True)
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            try:
                if not cand.resolve(strict=True).is_relative_to(foremost_resolved):
                    security.record_blocked("zip_slip", f"foremost path escaped root: {cand.name}")
                    continue
            except OSError:
                continue

            size, digest = _sha256_file(cand)
            if _is_trivial_self_match(
                cand, size, digest, orig_size, orig_sha256, orig_family, audit_by_name
            ):
                skipped_self_matches.add(cand.name)
                cand.unlink(missing_ok=True)
                continue

            if size > security.max_single_bytes:
                cand.unlink(missing_ok=True)
                security.record_bomb_stop(
                    f"foremost output {cand.name} exceeds single-file budget"
                )
                break
            if security.files_written >= security.max_files:
                cand.unlink(missing_ok=True)
                security.record_bomb_stop(
                    f"carved file count limit ({security.max_files}) reached"
                )
                break

            dest_name = f"foremost_{cand.name}"
            dest_path = carved_stage / dest_name
            if digest in seen_hashes:
                cand.unlink(missing_ok=True)
                self._register_artifact(
                    CarvedArtifact(
                        rel_path=f"{self.name}/carved/{dest_name}",
                        tool="foremost",
                        size=size,
                        sha256=digest,
                    ),
                    merged,
                    seen_hashes,
                )
                continue

            try:
                security.reserve_disk_bytes(size, dest_name)
            except _ExtractionBudgetError:
                cand.unlink(missing_ok=True)
                break

            os.replace(cand, dest_path)
            security.bytes_used += size
            if _detect_archive_suffix(dest_path) == ".zip":
                size, digest = _trim_zip_to_first_archive(dest_path, size, digest, security)
            security.files_written += 1
            entry = audit_by_name.get(cand.name)
            if entry is not None:
                covered_ranges.append((entry.offset, entry.offset + size))
            art = CarvedArtifact(
                rel_path=f"{self.name}/carved/{dest_name}",
                tool="foremost",
                size=size,
                sha256=digest,
                depth=0,
                source_offset=entry.offset if entry else None,
            )
            self._register_artifact(art, merged, seen_hashes)
            if _detect_archive_suffix(dest_path) is not None:
                staged_archives.append((dest_path, cand.stem, dest_name))

        # Remove any remaining foremost artifacts before archive extraction starts.
        shutil.rmtree(foremost_dir, ignore_errors=True)

        # Pass 2: safely extract staged archives under aggregate write-time byte tracking.
        for dest_path, cand_stem, dest_name in staged_archives:
            if security.zip_bomb_blocked or security.remaining_bytes <= 0 or security.remaining_files <= 0:
                break
            archive_sub = f"foremost_{cand_stem}"
            extract_dest = extracted_stage / archive_sub
            unpacked = _extract_archive_recursive(
                dest_path,
                extract_dest,
                f"{self.name}/extracted/{archive_sub}",
                security,
                tool_label="foremost+archive",
                depth=1,
                origin_name=dest_name,
            )
            for inner in unpacked:
                is_new = self._register_artifact(inner, merged, seen_hashes)
                if not is_new:
                    rel_sub = Path(inner.rel_path).relative_to(self.name)
                    (extracted_stage.parent / rel_sub).unlink(missing_ok=True)
                    security.release_disk_bytes(inner.size)
                    security.bytes_used = max(0, security.bytes_used - inner.size)
                    security.files_written = max(0, security.files_written - 1)

    def _collect_binwalk_streams(
        self,
        source_path: Path,
        signatures: list[BinwalkSignature],
        carved_stage: Path,
        extracted_stage: Path,
        *,
        png_iend_end: int | None,
        covered_ranges: list[tuple[int, int]],
        security: ExtractionSecurityState,
        merged: list[CarvedArtifact],
        seen_hashes: dict[str, int],
    ) -> None:
        for idx, sig in enumerate(signatures):
            if security.zip_bomb_blocked or security.remaining_bytes <= 0 or security.remaining_files <= 0:
                break
            if any(start <= sig.offset < end for start, end in covered_ranges):
                continue
            desc_lower = sig.description.lower()
            matched_ext: str | None = None
            for needle, ext in _ARCHIVE_SIGNATURES:
                if needle in desc_lower:
                    matched_ext = ext
                    break
            if matched_ext is None:
                continue

            carved_name = f"binwalk_{idx}_{sig.offset}{matched_ext}"
            carved_dest = carved_stage / carved_name
            carved_res = _carve_binwalk_offset_stream(
                source_path, sig, carved_dest, security, png_iend_end=png_iend_end
            )
            if carved_res is None:
                continue
            size, digest = carved_res
            covered_ranges.append((sig.offset, sig.offset + size))

            if digest in seen_hashes:
                # Duplicate of foremost-carved archive: delete redundant file copy and merge attribution.
                carved_dest.unlink(missing_ok=True)
                security.release_disk_bytes(size)
                security.bytes_used = max(0, security.bytes_used - size)
                self._register_artifact(
                    CarvedArtifact(
                        rel_path=f"{self.name}/carved/{carved_name}",
                        tool="binwalk",
                        size=size,
                        sha256=digest,
                        source_offset=sig.offset,
                    ),
                    merged,
                    seen_hashes,
                )
                continue

            security.files_written += 1
            art = CarvedArtifact(
                rel_path=f"{self.name}/carved/{carved_name}",
                tool="binwalk",
                size=size,
                sha256=digest,
                depth=0,
                source_offset=sig.offset,
            )
            self._register_artifact(art, merged, seen_hashes)

            if _detect_archive_suffix(carved_dest) is not None:
                archive_sub = f"binwalk_{sig.offset}"
                extract_dest = extracted_stage / archive_sub
                unpacked = _extract_archive_recursive(
                    carved_dest,
                    extract_dest,
                    f"{self.name}/extracted/{archive_sub}",
                    security,
                    tool_label="binwalk+archive",
                    depth=1,
                    origin_name=carved_name,
                )
                for inner in unpacked:
                    is_new = self._register_artifact(inner, merged, seen_hashes)
                    if not is_new:
                        rel_sub = Path(inner.rel_path).relative_to(self.name)
                        (extracted_stage.parent / rel_sub).unlink(missing_ok=True)
                        security.release_disk_bytes(inner.size)
                        security.bytes_used = max(0, security.bytes_used - inner.size)
                        security.files_written = max(0, security.files_written - 1)

    def _publish_results(
        self, stage_out: Path, final_dir: Path, merged: list[CarvedArtifact]
    ) -> None:
        """Stage all validated outputs beside *final_dir* and swap atomically."""
        if not merged:
            return
        stage_resolved = stage_out.resolve()
        final_parent = final_dir.parent
        final_parent.mkdir(parents=True, exist_ok=True)

        pending_dir = final_parent / f".{final_dir.name}.pending-{uuid.uuid4().hex[:8]}"
        backup_dir: Path | None = None
        pending_dir.mkdir(parents=True, exist_ok=True)
        try:
            for art in merged:
                rel_inside = Path(art.rel_path).relative_to(self.name)
                src = stage_out / rel_inside
                if src.is_symlink() or not src.is_file():
                    raise OSError(f"Missing or invalid staged artifact: {rel_inside}")
                if not src.resolve(strict=True).is_relative_to(stage_resolved):
                    raise UnsafeArchivePathError(f"Artifact escapes stage root: {rel_inside}")
                dst = pending_dir / rel_inside
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

            if final_dir.exists() or final_dir.is_symlink():
                backup_dir = final_parent / f".{final_dir.name}.backup-{uuid.uuid4().hex[:8]}"
                os.replace(final_dir, backup_dir)

            try:
                os.replace(pending_dir, final_dir)
            except BaseException:
                if backup_dir is not None and backup_dir.exists() and not final_dir.exists():
                    try:
                        os.replace(backup_dir, final_dir)
                    except OSError:
                        pass
                raise
        except BaseException:
            shutil.rmtree(pending_dir, ignore_errors=True)
            raise
        else:
            if backup_dir is not None:
                shutil.rmtree(backup_dir, ignore_errors=True)
