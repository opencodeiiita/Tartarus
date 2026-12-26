"""Embedded file carving and safe archive extraction using binwalk and foremost."""

from __future__ import annotations

import bz2
import gzip
import hashlib
import lzma
import os
import re
import shutil
import signal
import stat
import struct
import tarfile
import tempfile
import threading
import zipfile
import zlib
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from stat import S_ISREG
from typing import Any, BinaryIO

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.registry import register_analyzer
from app.utils.runner import RunResult, run_tool

DEFAULT_MAX_EXTRACTED_BYTES = 20 * 1024 * 1024  # 20 MiB total across all outputs
DEFAULT_MAX_SINGLE_FILE_BYTES = 10 * 1024 * 1024  # 10 MiB per extracted file
DEFAULT_MAX_EXTRACTED_FILES = 100
DEFAULT_MAX_RECURSION_DEPTH = 3
DEFAULT_MAX_COMPRESSION_RATIO = 100
DEFAULT_RATIO_CHECK_MIN_BYTES = 1024 * 1024  # 1 MiB threshold before ratio check
_STREAM_CHUNK_BYTES = 64 * 1024
_WATCH_POLL_SECONDS = 0.01
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_BINWALK_SIG_RE = re.compile(
    r"^\s*(?P<offset>\d+)\s+(?P<hex>0x[0-9a-fA-F]+)\s+(?P<desc>.+?)\s*$"
)
_FOREMOST_AUDIT_RE = re.compile(
    r"^\s*(?P<num>\d+):\s+(?P<name>\S+)\s+(?P<size>\d+(?:\.\d+)?\s*[KMGT]?B)\s+(?P<offset>\d+)(?:\s+(?P<comment>.*?))?\s*$"
)

_MIME_EXTENSIONS: dict[str, frozenset[str]] = {
    "image/png": frozenset({".png"}),
    "image/jpeg": frozenset({".jpg", ".jpeg"}),
    "image/bmp": frozenset({".bmp"}),
    "image/x-ms-bmp": frozenset({".bmp"}),
    "image/gif": frozenset({".gif"}),
    "image/webp": frozenset({".webp"}),
    "image/tiff": frozenset({".tif", ".tiff"}),
}

_COVER_DESC_PREFIXES: dict[str, tuple[str, ...]] = {
    "image/png": ("png image",),
    "image/jpeg": ("jpeg image", "tiff image data"),
    "image/bmp": ("pc bitmap",),
    "image/x-ms-bmp": ("pc bitmap",),
    "image/gif": ("gif image",),
    "image/webp": ("riff",),
    "image/tiff": ("tiff image data",),
}


class _SecurityViolation(Exception):
    """Raised internally when a carved path or archive violates safety bounds."""

    def __init__(self, kind: str, message: str, *, path: str | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.path = path


@dataclass(frozen=True)
class BinwalkSignature:
    """Single row parsed from a ``binwalk`` signature scan table."""

    offset: int
    offset_hex: str
    description: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "offset": self.offset,
            "offset_hex": self.offset_hex,
            "description": self.description,
        }


@dataclass(frozen=True)
class ForemostEntry:
    """Single row parsed from ``foremost``'s ``audit.txt``."""

    num: int
    name: str
    size_str: str
    offset: int
    comment: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "num": self.num,
            "name": self.name,
            "size": self.size_str,
            "offset": self.offset,
            "comment": self.comment,
        }


@dataclass
class ExtractionLimits:
    """Configurable safety bounds for carved and unpacked files."""

    max_total_bytes: int = DEFAULT_MAX_EXTRACTED_BYTES
    max_single_file_bytes: int = DEFAULT_MAX_SINGLE_FILE_BYTES
    max_files: int = DEFAULT_MAX_EXTRACTED_FILES
    max_recursion_depth: int = DEFAULT_MAX_RECURSION_DEPTH
    max_compression_ratio: int = DEFAULT_MAX_COMPRESSION_RATIO
    ratio_check_min_bytes: int = DEFAULT_RATIO_CHECK_MIN_BYTES


@dataclass
class ExtractionBudget:
    """Mutable resource counter shared across all tools and nested archives."""

    limits: ExtractionLimits = field(default_factory=ExtractionLimits)
    total_bytes: int = 0
    file_count: int = 0
    peak_temp_bytes: int = 0
    rejected_paths: list[str] = field(default_factory=list)
    limits_hit: list[str] = field(default_factory=list)
    security_warnings: list[str] = field(default_factory=list)

    @property
    def remaining_bytes(self) -> int:
        return max(0, self.limits.max_total_bytes - self.total_bytes)

    @property
    def remaining_files(self) -> int:
        return max(0, self.limits.max_files - self.file_count)

    def record_warning(self, kind: str, message: str, *, path: str | None = None) -> None:
        if kind not in self.limits_hit:
            self.limits_hit.append(kind)
        if message not in self.security_warnings:
            self.security_warnings.append(message)
        if path is not None and path not in self.rejected_paths:
            self.rejected_paths.append(path)


@dataclass
class StagedArtifact:
    """Validated file sitting inside the job's temporary staging area."""

    staging_path: Path
    display_name: str
    tool: str
    size: int
    sha256: str
    depth: int = 0
    source_archive: str | None = None


def parse_binwalk_output(stdout: str) -> list[BinwalkSignature]:
    """Parse ``binwalk`` stdout into structured signature entries."""
    signatures: list[BinwalkSignature] = []
    for raw_line in stdout.splitlines():
        match = _BINWALK_SIG_RE.match(raw_line)
        if not match:
            continue
        signatures.append(
            BinwalkSignature(
                offset=int(match.group("offset")),
                offset_hex=match.group("hex").lower(),
                description=match.group("desc").strip(),
            )
        )
    return signatures


def parse_foremost_audit(audit_text: str) -> list[ForemostEntry]:
    """Parse ``foremost`` ``audit.txt`` file records."""
    entries: list[ForemostEntry] = []
    for raw_line in audit_text.splitlines():
        match = _FOREMOST_AUDIT_RE.match(raw_line)
        if not match:
            continue
        entries.append(
            ForemostEntry(
                num=int(match.group("num")),
                name=match.group("name").strip(),
                size_str=match.group("size").strip(),
                offset=int(match.group("offset")),
                comment=(match.group("comment") or "").strip(),
            )
        )
    return entries


def _find_png_iend_end(path: Path) -> int | None:
    """Return byte offset immediately after PNG IEND, or None if not a valid PNG."""
    try:
        with path.open("rb") as fh:
            if fh.read(len(_PNG_SIGNATURE)) != _PNG_SIGNATURE:
                return None
            offset = len(_PNG_SIGNATURE)
            while True:
                header = fh.read(8)
                if len(header) < 8:
                    return None
                length = struct.unpack(">I", header[:4])[0]
                chunk_type = header[4:8]
                fh.seek(length + 4, os.SEEK_CUR)
                offset += 12 + length
                if chunk_type == b"IEND":
                    return offset
    except OSError:
        return None


def _is_cover_signature(
    sig: BinwalkSignature,
    *,
    input_mime: str,
    png_iend_end: int | None,
) -> bool:
    """Identify benign cover-image signatures (offset-0 header and PNG IDAT zlib)."""
    desc_lower = sig.description.lower()
    if sig.offset == 0:
        prefixes = _COVER_DESC_PREFIXES.get(input_mime, ())
        if any(desc_lower.startswith(prefix) for prefix in prefixes):
            return True
    return (
        input_mime == "image/png"
        and png_iend_end is not None
        and sig.offset < png_iend_end
        and desc_lower.startswith("zlib compressed data")
    )


def _is_benign_binwalk_png_zlib(
    candidate: Path,
    *,
    tool: str,
    input_mime: str,
    png_iend_end: int | None,
    deep: bool,
) -> bool:
    """Ignore raw PNG IDAT .zlib slices carved before IEND in standard mode."""
    if (
        deep
        or tool != "binwalk"
        or input_mime != "image/png"
        or png_iend_end is None
        or candidate.suffix.lower() != ".zlib"
    ):
        return False
    try:
        offset = int(candidate.stem, 16)
    except ValueError:
        return False
    return offset < png_iend_end


def _sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest in bounded memory."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_STREAM_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_and_size(path: Path) -> tuple[int, str]:
    """Compute file size and SHA-256 hex digest in bounded memory."""
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as fh:
        while chunk := fh.read(_STREAM_CHUNK_BYTES):
            total += len(chunk)
            digest.update(chunk)
    return total, digest.hexdigest()


def _sanitize_member_path(raw_name: str) -> PurePosixPath:
    """Validate an archive member path against Zip-slip / path traversal."""
    if not raw_name or "\x00" in raw_name:
        raise _SecurityViolation(
            "zip_slip",
            f"Rejected archive member with invalid characters: {raw_name!r}",
            path=raw_name,
        )
    normalized_raw = raw_name.replace("\\", "/")
    if PureWindowsPath(raw_name).drive or PureWindowsPath(normalized_raw).drive:
        raise _SecurityViolation(
            "zip_slip",
            f"Rejected archive member with drive prefix: {raw_name!r}",
            path=raw_name,
        )
    posix = PurePosixPath(normalized_raw)
    if posix.is_absolute() or not posix.parts or ".." in posix.parts or "." in posix.parts:
        raise _SecurityViolation(
            "zip_slip",
            f"Rejected path-traversal archive member: {raw_name!r}",
            path=raw_name,
        )
    return posix


def _ensure_safe_disk_entry(candidate: Path, root: Path) -> tuple[Path, int]:
    """Verify *candidate* is a regular file strictly inside *root* and return ``(resolved, size)``."""
    resolved_root = root.resolve()
    try:
        rel = candidate.relative_to(root)
    except ValueError as exc:
        raise _SecurityViolation(
            "zip_slip",
            f"Rejected path outside extraction root: {candidate}",
            path=str(candidate),
        ) from exc

    current = root
    for part in rel.parts:
        current = current / part
        try:
            st = current.lstat()
        except OSError as exc:
            raise _SecurityViolation(
                "zip_slip",
                f"Rejected unreadable extracted entry: {rel.as_posix()}",
                path=rel.as_posix(),
            ) from exc
        if stat.S_ISLNK(st.st_mode):
            raise _SecurityViolation(
                "zip_slip",
                f"Rejected symlink in extracted output: {rel.as_posix()}",
                path=rel.as_posix(),
            )

    resolved_candidate = candidate.resolve()
    if not resolved_candidate.is_relative_to(resolved_root):
        raise _SecurityViolation(
            "zip_slip",
            f"Rejected path escaping extraction directory: {rel.as_posix()}",
            path=rel.as_posix(),
        )

    final_stat = candidate.lstat()
    if not S_ISREG(final_stat.st_mode):
        raise _SecurityViolation(
            "zip_slip",
            f"Rejected non-regular file in extracted output: {rel.as_posix()}",
            path=rel.as_posix(),
        )
    return resolved_candidate, final_stat.st_size


def _detect_archive_kind(path: Path) -> str | None:
    """Detect archive/compressed container type from magic bytes."""
    try:
        with path.open("rb") as fh:
            head = fh.read(265)
    except OSError:
        return None

    if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return "zip"
    if head.startswith(b"\x1f\x8b\x08"):
        return "gzip"
    if head.startswith(b"BZh") and len(head) >= 4 and head[3:4] in b"123456789":
        return "bzip2"
    if head.startswith(b"\xfd7zXZ\x00"):
        return "xz"
    if len(head) >= 262 and head[257:262] == b"ustar":
        return "tar"
    return None


def _stream_to_file_bounded(
    src: BinaryIO,
    dest: Path,
    *,
    budget: ExtractionBudget,
    compressed_size: int | None = None,
    declared_size: int | None = None,
    label: str,
) -> tuple[int, str]:
    """Copy *src* to *dest* in bounded chunks, stopping immediately on zip bombs."""
    limits = budget.limits
    if budget.remaining_files <= 0:
        raise _SecurityViolation(
            "file_count_limit",
            f"Stopped extraction: file count limit ({limits.max_files}) reached",
            path=label,
        )

    if declared_size is not None:
        if declared_size > limits.max_single_file_bytes:
            raise _SecurityViolation(
                "zip_bomb",
                f"Rejected {label}: declared size ({declared_size} B) exceeds single-file cap",
                path=label,
            )
        if declared_size > budget.remaining_bytes:
            raise _SecurityViolation(
                "zip_bomb",
                f"Rejected {label}: declared size ({declared_size} B) exceeds remaining byte budget",
                path=label,
            )
        if (
            compressed_size is not None
            and compressed_size > 0
            and declared_size > limits.ratio_check_min_bytes
            and (declared_size / compressed_size) > limits.max_compression_ratio
        ):
            raise _SecurityViolation(
                "zip_bomb",
                f"Rejected {label}: excessive compression ratio detected",
                path=label,
            )

    dest.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    written = 0
    try:
        with dest.open("wb") as out:
            while True:
                chunk = src.read(_STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                written += len(chunk)
                if written > limits.max_single_file_bytes:
                    raise _SecurityViolation(
                        "zip_bomb",
                        f"Aborted {label}: decompressed size exceeded single-file cap ({limits.max_single_file_bytes} B)",
                        path=label,
                    )
                if budget.total_bytes + written > limits.max_total_bytes:
                    raise _SecurityViolation(
                        "zip_bomb",
                        f"Aborted {label}: total extracted bytes exceeded cap ({limits.max_total_bytes} B)",
                        path=label,
                    )
                if (
                    compressed_size is not None
                    and compressed_size > 0
                    and written > limits.ratio_check_min_bytes
                    and (written / compressed_size) > limits.max_compression_ratio
                ):
                    raise _SecurityViolation(
                        "zip_bomb",
                        f"Aborted {label}: compression ratio exceeded {limits.max_compression_ratio}:1",
                        path=label,
                    )
                digest.update(chunk)
                out.write(chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        raise

    budget.total_bytes += written
    budget.file_count += 1
    budget.peak_temp_bytes = max(budget.peak_temp_bytes, budget.total_bytes)
    return written, digest.hexdigest()


def _safe_extract_archive(
    archive_path: Path,
    unpack_root: Path,
    *,
    budget: ExtractionBudget,
    tool: str,
    depth: int,
    archive_label: str,
) -> list[StagedArtifact]:
    """Safely unpack ZIP/TAR/GZ/BZ2/XZ archives with zip-slip and zip-bomb guards."""
    kind = _detect_archive_kind(archive_path)
    if kind is None:
        return []

    if depth > budget.limits.max_recursion_depth:
        budget.record_warning(
            "recursion_depth_limit",
            f"Stopped recursive extraction of {archive_label}: max depth ({budget.limits.max_recursion_depth}) exceeded",
            path=archive_label,
        )
        return []

    results: list[StagedArtifact] = []
    sub_root = Path(tempfile.mkdtemp(prefix=f"d{depth}-", dir=unpack_root))
    resolved_sub_root = sub_root.resolve()

    def _next_target(rel: PurePosixPath) -> Path:
        target = (sub_root / rel.as_posix()).resolve()
        if not target.is_relative_to(resolved_sub_root):
            raise _SecurityViolation(
                "zip_slip",
                f"Rejected path escaping unpack directory: {rel.as_posix()}",
                path=rel.as_posix(),
            )
        return target

    def _maybe_recurse(extracted_path: Path, member_label: str) -> None:
        if _detect_archive_kind(extracted_path) is not None:
            results.extend(
                _safe_extract_archive(
                    extracted_path,
                    unpack_root,
                    budget=budget,
                    tool=tool,
                    depth=depth + 1,
                    archive_label=member_label,
                )
            )

    if kind == "zip":
        try:
            with zipfile.ZipFile(archive_path, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        try:
                            _sanitize_member_path(info.filename.rstrip("/"))
                        except _SecurityViolation as exc:
                            budget.record_warning(exc.kind, exc.message, path=exc.path)
                        continue

                    try:
                        mode = info.external_attr >> 16
                        if stat.S_ISLNK(mode):
                            raise _SecurityViolation(
                                "zip_slip",
                                f"Rejected symlink member inside ZIP: {info.filename!r}",
                                path=info.filename,
                            )
                        rel = _sanitize_member_path(info.filename)
                        target = _next_target(rel)
                        if info.flag_bits & 0x1:
                            budget.record_warning(
                                "encrypted_archive_member",
                                f"Skipped encrypted ZIP member: {rel.as_posix()}",
                                path=rel.as_posix(),
                            )
                            continue
                        with zf.open(info, "r") as member_stream:
                            size, sha256 = _stream_to_file_bounded(
                                member_stream,
                                target,
                                budget=budget,
                                compressed_size=info.compress_size,
                                declared_size=info.file_size,
                                label=rel.as_posix(),
                            )
                    except _SecurityViolation as exc:
                        budget.record_warning(exc.kind, exc.message, path=exc.path)
                        if exc.kind in {"zip_bomb", "file_count_limit"}:
                            break
                        continue
                    except (zipfile.BadZipFile, RuntimeError, zlib.error, EOFError, OSError) as exc:
                        budget.record_warning(
                            "corrupt_archive",
                            f"Corrupt ZIP member {info.filename!r}: {type(exc).__name__}",
                        )
                        continue

                    results.append(
                        StagedArtifact(
                            staging_path=target,
                            display_name=rel.as_posix(),
                            tool=tool,
                            size=size,
                            sha256=sha256,
                            depth=depth,
                            source_archive=archive_label,
                        )
                    )
                    _maybe_recurse(target, rel.as_posix())
        except (zipfile.BadZipFile, OSError) as exc:
            budget.record_warning(
                "corrupt_archive",
                f"Could not read ZIP archive {archive_label}: {type(exc).__name__}",
            )
        return results

    if kind == "tar":
        try:
            with tarfile.open(archive_path, "r:*") as tf:
                for member in tf.getmembers():
                    if member.isdir():
                        try:
                            _sanitize_member_path(member.name.rstrip("/"))
                        except _SecurityViolation as exc:
                            budget.record_warning(exc.kind, exc.message, path=exc.path)
                        continue
                    try:
                        if member.issym() or member.islnk() or not member.isfile():
                            raise _SecurityViolation(
                                "zip_slip",
                                f"Rejected non-regular/link TAR member: {member.name!r}",
                                path=member.name,
                            )
                        rel = _sanitize_member_path(member.name)
                        target = _next_target(rel)
                        extracted = tf.extractfile(member)
                        if extracted is None:
                            continue
                        with extracted:
                            size, sha256 = _stream_to_file_bounded(
                                extracted,
                                target,
                                budget=budget,
                                declared_size=member.size,
                                label=rel.as_posix(),
                            )
                    except _SecurityViolation as exc:
                        budget.record_warning(exc.kind, exc.message, path=exc.path)
                        if exc.kind in {"zip_bomb", "file_count_limit"}:
                            break
                        continue
                    except (tarfile.TarError, EOFError, OSError) as exc:
                        budget.record_warning(
                            "corrupt_archive",
                            f"Corrupt TAR member {member.name!r}: {type(exc).__name__}",
                        )
                        continue

                    results.append(
                        StagedArtifact(
                            staging_path=target,
                            display_name=rel.as_posix(),
                            tool=tool,
                            size=size,
                            sha256=sha256,
                            depth=depth,
                            source_archive=archive_label,
                        )
                    )
                    _maybe_recurse(target, rel.as_posix())
        except (tarfile.TarError, EOFError, OSError) as exc:
            budget.record_warning(
                "corrupt_archive",
                f"Could not read TAR archive {archive_label}: {type(exc).__name__}",
            )
        return results

    opener = {"gzip": gzip.open, "bzip2": bz2.open, "xz": lzma.open}[kind]
    inner_name = archive_path.stem or "decompressed.bin"
    if inner_name == archive_path.name:
        inner_name = f"{archive_path.name}.out"
    try:
        rel = _sanitize_member_path(inner_name)
        target = _next_target(rel)
        compressed_size = archive_path.stat().st_size
        with opener(archive_path, "rb") as stream:
            size, sha256 = _stream_to_file_bounded(
                stream,
                target,
                budget=budget,
                compressed_size=compressed_size,
                label=rel.as_posix(),
            )
    except _SecurityViolation as exc:
        budget.record_warning(exc.kind, exc.message, path=exc.path)
        return results
    except (OSError, EOFError, zlib.error, lzma.LZMAError) as exc:
        budget.record_warning(
            "corrupt_archive",
            f"Could not decompress {kind} payload {archive_label}: {type(exc).__name__}",
        )
        return results

    results.append(
        StagedArtifact(
            staging_path=target,
            display_name=rel.as_posix(),
            tool=tool,
            size=size,
            sha256=sha256,
            depth=depth,
            source_archive=archive_label,
        )
    )
    _maybe_recurse(target, rel.as_posix())
    return results


def _matches_input_image_type(suffix: str, input_mime: str) -> bool:
    ext = suffix.lower()
    expected = _MIME_EXTENSIONS.get(input_mime, frozenset())
    return ext in expected


def _kill_direct_child_sessions() -> None:
    """Force-terminate any active child process groups spawned via ``run_tool``."""
    if os.name != "posix":
        return
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return

    my_pid = os.getpid()
    my_pgrp = -1
    with suppress(OSError):
        my_pgrp = os.getpgid(0)

    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == my_pid:
            continue
        try:
            raw = (entry / "stat").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        rparen = raw.rfind(")")
        if rparen == -1:
            continue
        fields = raw[rparen + 2 :].split()
        if len(fields) < 3:
            continue
        try:
            ppid = int(fields[1])
            pgrp = int(fields[2])
        except ValueError:
            continue
        if ppid == my_pid and pgrp > 0 and pgrp != my_pgrp:
            with suppress(ProcessLookupError, PermissionError, OSError):
                os.killpg(pgrp, signal.SIGKILL)


def _prune_watch_dir(
    watch_dir: Path,
    *,
    max_total_bytes: int,
    max_single_file_bytes: int,
    max_files: int,
    skip_names: frozenset[str],
    budget: ExtractionBudget,
    tool: str,
) -> tuple[int, bool]:
    """Scan *watch_dir* live; kill/prune immediately if limits or symlinks are violated."""
    entries: list[tuple[Path, int, str]] = []
    total_bytes = 0
    tripped = False

    for dirpath, dirnames, filenames in os.walk(watch_dir, followlinks=False):
        current_dir = Path(dirpath)
        safe_dirs: list[str] = []
        for dname in sorted(dirnames):
            cand_dir = current_dir / dname
            if cand_dir.is_symlink():
                rel = cand_dir.relative_to(watch_dir).as_posix()
                budget.record_warning(
                    "zip_slip",
                    f"Rejected symlink directory in {tool} output: {rel}",
                    path=rel,
                )
                with suppress(OSError):
                    cand_dir.unlink()
                tripped = True
                continue
            safe_dirs.append(dname)
        dirnames[:] = safe_dirs

        for fname in sorted(filenames):
            if fname in skip_names:
                continue
            cand = current_dir / fname
            try:
                st = cand.lstat()
            except OSError:
                continue
            rel = cand.relative_to(watch_dir).as_posix()
            if stat.S_ISLNK(st.st_mode) or not S_ISREG(st.st_mode):
                budget.record_warning(
                    "zip_slip",
                    f"Rejected non-regular/symlink {tool} output: {rel}",
                    path=rel,
                )
                with suppress(OSError):
                    cand.unlink()
                tripped = True
                continue

            if st.st_size > max_single_file_bytes:
                budget.record_warning(
                    "zip_bomb",
                    f"Aborted {tool}: carved file {rel} exceeded single-file cap ({max_single_file_bytes} B)",
                    path=rel,
                )
                with suppress(OSError):
                    cand.unlink()
                tripped = True
                continue

            total_bytes += st.st_size
            entries.append((cand, st.st_size, rel))

    observed_before_prune = total_bytes

    if len(entries) > max_files:
        tripped = True
        budget.record_warning(
            "file_count_limit",
            f"Aborted {tool}: extracted file count exceeded cap ({max_files})",
        )
        for cand, sz, _rel in entries[max_files:]:
            with suppress(OSError):
                cand.unlink()
            total_bytes -= sz
        entries = entries[:max_files]

    if total_bytes > max_total_bytes:
        tripped = True
        budget.record_warning(
            "zip_bomb",
            f"Aborted {tool}: total extracted bytes exceeded cap ({max_total_bytes} B)",
        )
        for cand, sz, _rel in sorted(entries, key=lambda item: item[1], reverse=True):
            if total_bytes <= max_total_bytes:
                break
            with suppress(OSError):
                cand.unlink()
            total_bytes -= sz

    return observed_before_prune, tripped


def _run_tool_with_disk_guard(
    argv: list[str],
    *,
    cwd: Path,
    watch_dir: Path,
    budget: ExtractionBudget,
    tool: str,
    timeout: float,
    skip_names: frozenset[str] = frozenset(),
) -> tuple[RunResult | None, bool, bool]:
    """Run ``run_tool`` while enforcing live byte and file-count caps on *watch_dir*."""
    stop_event = threading.Event()
    guard_lock = threading.Lock()
    guard_state = {"tripped": False, "peak_bytes": 0}

    remaining_bytes = budget.remaining_bytes
    remaining_files = budget.remaining_files
    max_single = budget.limits.max_single_file_bytes

    def _monitor() -> None:
        while not stop_event.is_set():
            with guard_lock:
                observed, tripped = _prune_watch_dir(
                    watch_dir,
                    max_total_bytes=remaining_bytes,
                    max_single_file_bytes=max_single,
                    max_files=remaining_files,
                    skip_names=skip_names,
                    budget=budget,
                    tool=tool,
                )
                guard_state["peak_bytes"] = max(guard_state["peak_bytes"], observed)
                if tripped:
                    guard_state["tripped"] = True
                    _kill_direct_child_sessions()
            stop_event.wait(_WATCH_POLL_SECONDS)

    monitor_thread = threading.Thread(target=_monitor, daemon=True)
    monitor_thread.start()

    proc: RunResult | None = None
    available = True
    try:
        proc = run_tool(argv, cwd=cwd, timeout=timeout)
    except FileNotFoundError:
        available = False
    except OSError:
        available = True
    finally:
        stop_event.set()
        monitor_thread.join(timeout=1.0)
        with guard_lock:
            final_observed, final_tripped = _prune_watch_dir(
                watch_dir,
                max_total_bytes=remaining_bytes,
                max_single_file_bytes=max_single,
                max_files=remaining_files,
                skip_names=skip_names,
                budget=budget,
                tool=tool,
            )
            guard_state["peak_bytes"] = max(guard_state["peak_bytes"], final_observed)
            if final_tripped:
                guard_state["tripped"] = True

    budget.peak_temp_bytes = max(
        budget.peak_temp_bytes,
        budget.total_bytes + int(guard_state["peak_bytes"]),
    )
    return proc, available, bool(guard_state["tripped"])


def _collect_tool_directory(
    tool_dir: Path,
    unpack_root: Path,
    *,
    tool: str,
    input_size: int,
    input_sha256: str,
    input_mime: str,
    png_iend_end: int | None,
    deep: bool,
    budget: ExtractionBudget,
    audit_by_name: dict[str, ForemostEntry] | None = None,
    ignored_self_matches: list[str] | None = None,
    skip_names: frozenset[str] = frozenset(),
) -> list[StagedArtifact]:
    """Validate every file produced in *tool_dir* (count/size before hashing) and unpack archives."""
    artifacts: list[StagedArtifact] = []
    if not tool_dir.is_dir():
        return artifacts

    for dirpath, dirnames, filenames in os.walk(tool_dir, followlinks=False):
        current_dir = Path(dirpath)
        safe_dirnames: list[str] = []
        for dname in sorted(dirnames):
            candidate_dir = current_dir / dname
            if candidate_dir.is_symlink():
                rel = candidate_dir.relative_to(tool_dir).as_posix()
                budget.record_warning(
                    "zip_slip",
                    f"Rejected symlink directory in {tool} output: {rel}",
                    path=rel,
                )
                continue
            safe_dirnames.append(dname)
        dirnames[:] = safe_dirnames

        for fname in sorted(filenames):
            if fname in skip_names:
                continue
            candidate = current_dir / fname
            try:
                safe_path, size = _ensure_safe_disk_entry(candidate, tool_dir)
            except _SecurityViolation as exc:
                budget.record_warning(exc.kind, exc.message, path=exc.path)
                continue

            rel_label = candidate.relative_to(tool_dir).as_posix()

            # Check cheap filename/offset/size rules BEFORE reading or hashing bytes.
            if audit_by_name is not None:
                audit_entry = audit_by_name.get(fname)
                if (
                    audit_entry is not None
                    and audit_entry.offset == 0
                    and _matches_input_image_type(candidate.suffix, input_mime)
                ):
                    if ignored_self_matches is not None:
                        ignored_self_matches.append(rel_label)
                    continue

            if _is_benign_binwalk_png_zlib(
                candidate,
                tool=tool,
                input_mime=input_mime,
                png_iend_end=png_iend_end,
                deep=deep,
            ):
                continue

            # Only check exact SHA-256 self-match when file length matches input_size.
            sha256: str | None = None
            if size == input_size:
                try:
                    sha256 = _sha256_file(safe_path)
                except OSError:
                    continue
                if sha256 == input_sha256:
                    if ignored_self_matches is not None:
                        ignored_self_matches.append(rel_label)
                    continue

            if budget.remaining_files <= 0:
                budget.record_warning(
                    "file_count_limit",
                    f"Stopped collecting {tool} output: file count limit ({budget.limits.max_files}) reached",
                    path=rel_label,
                )
                return artifacts

            if size > budget.limits.max_single_file_bytes:
                budget.record_warning(
                    "zip_bomb",
                    f"Rejected {tool} carved file {rel_label}: size ({size} B) exceeds single-file cap",
                    path=rel_label,
                )
                continue

            if budget.total_bytes + size > budget.limits.max_total_bytes:
                budget.record_warning(
                    "zip_bomb",
                    f"Rejected {tool} carved file {rel_label}: total extracted bytes exceeded cap ({budget.limits.max_total_bytes} B)",
                    path=rel_label,
                )
                return artifacts

            if sha256 is None:
                try:
                    sha256 = _sha256_file(safe_path)
                except OSError:
                    continue

            budget.total_bytes += size
            budget.file_count += 1
            budget.peak_temp_bytes = max(budget.peak_temp_bytes, budget.total_bytes)
            artifacts.append(
                StagedArtifact(
                    staging_path=safe_path,
                    display_name=fname,
                    tool=tool,
                    size=size,
                    sha256=sha256,
                    depth=0,
                )
            )

            if _detect_archive_kind(safe_path) is not None:
                artifacts.extend(
                    _safe_extract_archive(
                        safe_path,
                        unpack_root,
                        budget=budget,
                        tool=tool,
                        depth=1,
                        archive_label=rel_label,
                    )
                )

    return artifacts


def _safe_publish_name(raw_name: str, used: set[str]) -> str:
    """Create a collision-free plain filename safe for ``result_dir/carving/``."""
    base = raw_name.replace("\\", "/").split("/")[-1]
    cleaned = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in base).strip(".")
    if not cleaned or cleaned in {".", ".."}:
        cleaned = "carved.bin"
    cleaned = cleaned[:120]

    candidate = cleaned
    counter = 1
    while candidate in used:
        stem = Path(cleaned).stem or "carved"
        suffix = "".join(Path(cleaned).suffixes)
        candidate = f"{stem}_{counter}{suffix}"
        counter += 1
    used.add(candidate)
    return candidate


def _publish_merged_artifacts(
    staged: list[StagedArtifact],
    result_dir: Path,
    analyzer_name: str,
) -> list[dict[str, Any]]:
    """Copy validated unique artifacts into ``result_dir/<analyzer_name>/``."""
    if not staged:
        return []

    out_dir = result_dir / analyzer_name
    out_dir.mkdir(parents=True, exist_ok=True)
    used_names: set[str] = set()
    by_sha: dict[str, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []

    for item in staged:
        existing = by_sha.get(item.sha256)
        if existing is not None:
            if item.tool not in existing["tools"]:
                existing["tools"].append(item.tool)
            continue

        filename = _safe_publish_name(item.display_name, used_names)
        dest = out_dir / filename
        shutil.copyfile(item.staging_path, dest)
        rel_path = f"{analyzer_name}/{filename}"
        record: dict[str, Any] = {
            "path": rel_path,
            "name": item.display_name,
            "tool": item.tool,
            "tools": [item.tool],
            "size": item.size,
            "sha256": item.sha256,
            "depth": item.depth,
        }
        if item.source_archive is not None:
            record["source_archive"] = item.source_archive
        by_sha[item.sha256] = record
        ordered.append(record)

    return ordered


def _format_output(
    *,
    filename: str,
    signatures: list[BinwalkSignature],
    binwalk_raw: str,
    binwalk_available: bool,
    binwalk_timed_out: bool,
    binwalk_failed: bool,
    foremost_entries: list[ForemostEntry],
    ignored_self_matches: list[str],
    foremost_available: bool,
    foremost_timed_out: bool,
    foremost_failed: bool,
    merged_files: list[dict[str, Any]],
    budget: ExtractionBudget,
) -> str:
    """Format the binwalk signature table, foremost audit summary, and carved files."""
    lines: list[str] = [f"File: {filename}"]

    lines.append("")
    lines.append("Binwalk Signature Scan:")
    if not binwalk_available:
        lines.append("  binwalk binary is unavailable on host.")
    elif binwalk_timed_out:
        lines.append("  binwalk timed out.")
    elif binwalk_failed:
        lines.append("  binwalk exited with a non-zero error code.")
    elif binwalk_raw.strip():
        for raw_line in binwalk_raw.strip().splitlines():
            lines.append(f"  {raw_line}")
    elif signatures:
        lines.append("  DECIMAL       HEXADECIMAL     DESCRIPTION")
        lines.append("  ----------------------------------------------------------------")
        for sig in signatures:
            lines.append(f"  {sig.offset:<13d} {sig.offset_hex:<15s} {sig.description}")
    else:
        lines.append("  No signatures matched.")

    lines.append("")
    lines.append("Foremost Audit:")
    if not foremost_available:
        lines.append("  foremost binary is unavailable on host.")
    elif foremost_timed_out:
        lines.append("  foremost timed out.")
    elif foremost_failed:
        lines.append("  foremost exited with a non-zero error code.")
    elif foremost_entries:
        for entry in foremost_entries:
            lines.append(
                f"  {entry.num}: {entry.name} ({entry.size_str}) @ offset {entry.offset}"
            )
        if ignored_self_matches:
            lines.append(
                f"  Ignored {len(ignored_self_matches)} trivial self-match(es)."
            )
    else:
        lines.append("  No carved files reported in audit.txt.")

    lines.append("")
    lines.append("Extracted / Carved Files:")
    if merged_files:
        for item in merged_files:
            tools_label = "+".join(item["tools"])
            lines.append(
                f"  - {item['path']} (tool={tools_label}, size={item['size']} B, sha256={item['sha256']})"
            )
    else:
        lines.append("  None.")

    if budget.security_warnings:
        lines.append("")
        lines.append("Security Guards Triggered:")
        for warning in budget.security_warnings:
            lines.append(f"  - {warning}")

    return "\n".join(lines) + "\n"


def _run_optional_tool(
    argv: list[str],
    *,
    cwd: Path,
    timeout: float,
) -> tuple[RunResult | None, bool]:
    """Run a CLI tool via ``run_tool``, returning ``(result, available)``."""
    try:
        return run_tool(argv, cwd=cwd, timeout=timeout), True
    except FileNotFoundError:
        return None, False
    except OSError:
        return None, True


@register_analyzer
class CarvingAnalyzer(BaseAnalyzer):
    """Carve and safely unpack hidden files via ``binwalk`` and ``foremost``."""

    name = "carving"
    label = "File Carving (binwalk & foremost)"
    supported_mimes = frozenset({"image/*"})
    needs_password = False
    deep_only = False
    timeout = 60.0

    def __init__(self, limits: ExtractionLimits | None = None) -> None:
        self.limits = limits or ExtractionLimits()

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        try:
            info = ctx.file_path.stat()
        except OSError:
            return AnalyzerResult(
                status="error",
                summary="Unable to inspect uploaded file",
            )

        if not S_ISREG(info.st_mode):
            return AnalyzerResult(
                status="error",
                summary="Uploaded path is not a regular file",
            )

        try:
            input_size, input_sha256 = _sha256_and_size(ctx.file_path)
        except OSError:
            return AnalyzerResult(
                status="error",
                summary="Unable to read uploaded file",
            )

        input_mime = ctx.normalized_mime
        png_iend_end = _find_png_iend_end(ctx.file_path) if input_mime == "image/png" else None
        input_path = str(ctx.file_path.resolve())
        ctx.result_dir.mkdir(parents=True, exist_ok=True)

        budget = ExtractionBudget(limits=self.limits)
        signatures: list[BinwalkSignature] = []
        non_cover_signatures: list[BinwalkSignature] = []
        binwalk_raw = ""
        binwalk_available = True
        binwalk_timed_out = False
        binwalk_failed = False

        foremost_entries: list[ForemostEntry] = []
        ignored_self_matches: list[str] = []
        foremost_available = True
        foremost_timed_out = False
        foremost_failed = False

        staged_artifacts: list[StagedArtifact] = []
        step_timeout = max(5.0, self.timeout / 3.0)

        with tempfile.TemporaryDirectory(prefix="carving-", dir=ctx.result_dir) as tmp_str:
            tmp_root = Path(tmp_str)
            binwalk_dir = tmp_root / "binwalk"
            foremost_dir = tmp_root / "foremost"
            unpack_root = tmp_root / "unpacked"
            binwalk_dir.mkdir(parents=True, exist_ok=True)
            unpack_root.mkdir(parents=True, exist_ok=True)

            # 1. Binwalk signature scan (and bounded carving when non-cover signatures appear)
            scan_proc, binwalk_available = _run_optional_tool(
                ["binwalk", input_path],
                cwd=tmp_root,
                timeout=step_timeout,
            )
            if scan_proc is not None:
                if scan_proc.timed_out:
                    binwalk_timed_out = True
                elif scan_proc.returncode not in (0, None):
                    binwalk_failed = True
                else:
                    binwalk_raw = scan_proc.stdout
                    signatures = parse_binwalk_output(scan_proc.stdout)
                    non_cover_signatures = [
                        sig
                        for sig in signatures
                        if not _is_cover_signature(
                            sig,
                            input_mime=input_mime,
                            png_iend_end=png_iend_end,
                        )
                    ]

                if not binwalk_timed_out and not binwalk_failed and (non_cover_signatures or ctx.deep):
                    extract_proc, _, extract_tripped = _run_tool_with_disk_guard(
                        [
                            "binwalk",
                            "-e",
                            "--carve",
                            f"--size={self.limits.max_single_file_bytes}",
                            f"--count={self.limits.max_files}",
                            "--directory",
                            str(binwalk_dir),
                            input_path,
                        ],
                        cwd=tmp_root,
                        watch_dir=binwalk_dir,
                        budget=budget,
                        tool="binwalk",
                        timeout=step_timeout,
                    )
                    if extract_proc is not None:
                        if extract_proc.timed_out:
                            binwalk_timed_out = True
                            budget.record_warning(
                                "binwalk_timeout",
                                "binwalk extraction timed out; partial files checked safely",
                            )
                        elif not extract_tripped and extract_proc.returncode not in (0, None):
                            binwalk_failed = True

                staged_artifacts.extend(
                    _collect_tool_directory(
                        binwalk_dir,
                        unpack_root,
                        tool="binwalk",
                        input_size=input_size,
                        input_sha256=input_sha256,
                        input_mime=input_mime,
                        png_iend_end=png_iend_end,
                        deep=ctx.deep,
                        budget=budget,
                        ignored_self_matches=ignored_self_matches,
                    )
                )

            # 2. Foremost carving & audit.txt parsing (guarded live during extraction)
            foremost_proc, foremost_available, foremost_tripped = _run_tool_with_disk_guard(
                ["foremost", "-i", input_path, "-o", str(foremost_dir), "-q"],
                cwd=tmp_root,
                watch_dir=foremost_dir,
                budget=budget,
                tool="foremost",
                timeout=step_timeout,
                skip_names=frozenset({"audit.txt"}),
            )
            if foremost_proc is not None:
                if foremost_proc.timed_out:
                    foremost_timed_out = True
                elif not foremost_tripped and foremost_proc.returncode not in (0, None):
                    foremost_failed = True

                audit_path = foremost_dir / "audit.txt"
                if audit_path.is_file() and not audit_path.is_symlink():
                    try:
                        audit_text = audit_path.read_text(encoding="utf-8", errors="replace")
                        foremost_entries = parse_foremost_audit(audit_text)
                    except OSError:
                        foremost_entries = []

                audit_by_name = {entry.name: entry for entry in foremost_entries}
                staged_artifacts.extend(
                    _collect_tool_directory(
                        foremost_dir,
                        unpack_root,
                        tool="foremost",
                        input_size=input_size,
                        input_sha256=input_sha256,
                        input_mime=input_mime,
                        png_iend_end=png_iend_end,
                        deep=ctx.deep,
                        budget=budget,
                        audit_by_name=audit_by_name,
                        ignored_self_matches=ignored_self_matches,
                        skip_names=frozenset({"audit.txt"}),
                    )
                )

            if not binwalk_available and not foremost_available:
                return AnalyzerResult(
                    status="error",
                    summary="binwalk and foremost binaries are not installed",
                )

            merged_files = _publish_merged_artifacts(
                staged_artifacts,
                ctx.result_dir,
                self.name,
            )

        files = [item["path"] for item in merged_files]
        output = _format_output(
            filename=ctx.file_path.name,
            signatures=signatures,
            binwalk_raw=binwalk_raw,
            binwalk_available=binwalk_available,
            binwalk_timed_out=binwalk_timed_out,
            binwalk_failed=binwalk_failed,
            foremost_entries=foremost_entries,
            ignored_self_matches=ignored_self_matches,
            foremost_available=foremost_available,
            foremost_timed_out=foremost_timed_out,
            foremost_failed=foremost_failed,
            merged_files=merged_files,
            budget=budget,
        )

        meta: dict[str, Any] = {
            "tools": ["binwalk", "foremost"],
            "binwalk_available": binwalk_available,
            "binwalk_timed_out": binwalk_timed_out,
            "binwalk_failed": binwalk_failed,
            "foremost_available": foremost_available,
            "foremost_timed_out": foremost_timed_out,
            "foremost_failed": foremost_failed,
            "signatures": [sig.to_dict() for sig in signatures],
            "non_cover_signatures": [sig.to_dict() for sig in non_cover_signatures],
            "foremost_audit": [entry.to_dict() for entry in foremost_entries],
            "ignored_self_matches": len(ignored_self_matches),
            "extracted_files": merged_files,
            "extracted_file_count": len(merged_files),
            "total_extracted_bytes": sum(item["size"] for item in merged_files),
            "peak_temp_bytes": budget.peak_temp_bytes,
            "security_warnings": budget.security_warnings,
            "rejected_paths": budget.rejected_paths,
            "limits_hit": budget.limits_hit,
        }

        if merged_files or non_cover_signatures or budget.security_warnings:
            parts: list[str] = []
            if merged_files:
                parts.append(f"carved/extracted {len(merged_files)} file(s)")
            elif non_cover_signatures:
                parts.append(f"detected {len(non_cover_signatures)} embedded signature(s)")
            if budget.limits_hit:
                parts.append(f"blocked {', '.join(budget.limits_hit)}")
            summary = f"Carving: {'; '.join(parts)}"[:500]
            return AnalyzerResult(
                status="found",
                summary=summary,
                output=output,
                files=files,
                meta=meta,
            )

        binwalk_ok = binwalk_available and not binwalk_timed_out and not binwalk_failed
        foremost_ok = foremost_available and not foremost_timed_out and not foremost_failed
        if not binwalk_ok and not foremost_ok:
            if binwalk_timed_out or foremost_timed_out:
                return AnalyzerResult(
                    status="timeout",
                    summary="Carving timed out before completing",
                    output=output,
                    meta=meta,
                )
            return AnalyzerResult(
                status="error",
                summary="binwalk and foremost failed with non-zero exit codes",
                output=output,
                meta=meta,
            )

        return AnalyzerResult(
            status="nothing",
            summary="No embedded files or suspicious signatures found",
            output=output,
            meta=meta,
        )
