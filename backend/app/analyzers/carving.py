"""Embedded file carving and safe archive extraction using binwalk and foremost."""

from __future__ import annotations

import bz2
import errno
import gzip
import hashlib
import io
import lzma
import os
import re
import shutil
import signal
import socket
import stat
import struct
import subprocess
import tarfile
import tempfile
import threading
import uuid
import zipfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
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
DEFAULT_MAX_AUDIT_BYTES = 1024 * 1024  # 1 MiB read cap for Foremost audit.txt
_STREAM_CHUNK_BYTES = 64 * 1024
_WATCH_POLL_SECONDS = 0.001
_FUSE_KERNEL_VERSION = 7
_FUSE_KERNEL_MINOR_VERSION = 23
_FUSE_LOOKUP = 1
_FUSE_FORGET = 2
_FUSE_GETATTR = 3
_FUSE_SETATTR = 4
_FUSE_SYMLINK = 6
_FUSE_MKNOD = 8
_FUSE_MKDIR = 9
_FUSE_UNLINK = 10
_FUSE_RMDIR = 11
_FUSE_RENAME = 12
_FUSE_LINK = 13
_FUSE_OPEN = 14
_FUSE_READ = 15
_FUSE_WRITE = 16
_FUSE_STATFS = 17
_FUSE_RELEASE = 18
_FUSE_FSYNC = 20
_FUSE_SETXATTR = 21
_FUSE_GETXATTR = 22
_FUSE_LISTXATTR = 23
_FUSE_REMOVEXATTR = 24
_FUSE_FLUSH = 25
_FUSE_INIT = 26
_FUSE_OPENDIR = 27
_FUSE_READDIR = 28
_FUSE_RELEASEDIR = 29
_FUSE_FSYNCDIR = 30
_FUSE_ACCESS = 34
_FUSE_CREATE = 35
_FUSE_DESTROY = 38
_FUSE_BATCH_FORGET = 42
_FUSE_FALLOCATE = 43
_FUSE_RENAME2 = 45
_FATTR_MODE = 1 << 0
_FATTR_SIZE = 1 << 3
_FUSE_IN_HDR_FMT = "<IIQQIIIHH"
_FUSE_IN_HDR_SIZE = struct.calcsize(_FUSE_IN_HDR_FMT)
_FUSE_OUT_HDR_FMT = "<IiQ"
_FUSE_OUT_HDR_SIZE = struct.calcsize(_FUSE_OUT_HDR_FMT)
_FUSE_ATTR_FMT = "<QQQQQQIIIIIIIIII"
_FUSE_ATTR_OUT_FMT = "<QII" + _FUSE_ATTR_FMT[1:]
_FUSE_ENTRY_OUT_FMT = "<QQQQII" + _FUSE_ATTR_FMT[1:]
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
    max_audit_bytes: int = DEFAULT_MAX_AUDIT_BYTES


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


def _detect_archive_kind_from_bytes(head: bytes) -> str | None:
    """Detect archive/compressed container type from header magic bytes."""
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


def _detect_archive_kind(path: Path) -> str | None:
    """Detect archive/compressed container type from magic bytes."""
    try:
        with path.open("rb") as fh:
            head = fh.read(265)
    except OSError:
        return None
    return _detect_archive_kind_from_bytes(head)


class _OffsetSliceIO(io.RawIOBase):
    """Read-only seekable binary view over ``[start_offset, start_offset + length)``."""

    def __init__(self, base: BinaryIO, start_offset: int, length: int) -> None:
        self._base = base
        self._start = max(0, start_offset)
        self._length = max(0, length)
        self._pos = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            target = offset
        elif whence == io.SEEK_CUR:
            target = self._pos + offset
        elif whence == io.SEEK_END:
            target = self._length + offset
        else:
            raise ValueError(f"Invalid whence: {whence}")
        if target < 0:
            raise ValueError("Negative seek position")
        self._pos = min(target, self._length)
        return self._pos

    def readinto(self, buffer: bytearray | memoryview) -> int:
        remaining = self._length - self._pos
        if remaining <= 0:
            return 0
        to_read = min(len(buffer), remaining)
        self._base.seek(self._start + self._pos)
        chunk = self._base.read(to_read)
        n = len(chunk)
        buffer[:n] = chunk
        self._pos += n
        return n

    def read(self, size: int | None = -1) -> bytes:
        remaining = self._length - self._pos
        if remaining <= 0:
            return b""
        to_read = remaining if size is None or size < 0 else min(size, remaining)
        self._base.seek(self._start + self._pos)
        chunk = self._base.read(to_read)
        self._pos += len(chunk)
        return chunk

    def read1(self, size: int = -1) -> bytes:
        return self.read(size)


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


@contextmanager
def _open_compressed_stream(source: Path | BinaryIO, kind: str) -> Iterator[Any]:
    """Open a gzip, bzip2, or xz file path or seekable stream with ``with`` management."""
    if isinstance(source, Path):
        if kind == "gzip":
            with gzip.open(source, "rb") as fh:
                yield fh
        elif kind == "bzip2":
            with bz2.open(source, "rb") as fh:
                yield fh
        else:
            with lzma.open(source, "rb") as fh:
                yield fh
    elif kind == "gzip":
        with gzip.GzipFile(fileobj=source, mode="rb") as fh:
            yield fh
    elif kind == "bzip2":
        with bz2.BZ2File(source, mode="rb") as fh:
            yield fh
    else:
        with lzma.LZMAFile(source, mode="rb") as fh:
            yield fh


def _safe_extract_stream(
    stream_source: Path | BinaryIO,
    unpack_root: Path,
    *,
    kind: str,
    budget: ExtractionBudget,
    tool: str,
    depth: int,
    archive_label: str,
    compressed_size: int | None = None,
    record_corrupt_warning: bool = True,
    consumed_spans_out: list[tuple[int, int]] | None = None,
) -> list[StagedArtifact]:
    """Safely unpack ZIP/TAR/GZ/BZ2/XZ streams with zip-slip and zip-bomb guards."""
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
            with zipfile.ZipFile(stream_source, "r") as zf:
                start_dir = getattr(zf, "start_dir", 0)
                if consumed_spans_out is not None and isinstance(start_dir, int) and start_dir > 0:
                    consumed_spans_out.append((0, start_dir))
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
                        if record_corrupt_warning:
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
        except (zipfile.BadZipFile, OSError, ValueError) as exc:
            if record_corrupt_warning:
                budget.record_warning(
                    "corrupt_archive",
                    f"Could not read ZIP archive {archive_label}: {type(exc).__name__}",
                )
        return results

    if kind == "tar":
        try:
            with (
                tarfile.open(stream_source, "r:*")
                if isinstance(stream_source, Path)
                else tarfile.open(fileobj=stream_source, mode="r:*")
            ) as tf:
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
                        if record_corrupt_warning:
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
            if record_corrupt_warning:
                budget.record_warning(
                    "corrupt_archive",
                    f"Could not read TAR archive {archive_label}: {type(exc).__name__}",
                )
        return results

    raw_name = stream_source.stem if isinstance(stream_source, Path) else archive_label
    inner_name = raw_name or "decompressed.bin"
    if isinstance(stream_source, Path) and inner_name == stream_source.name:
        inner_name = f"{stream_source.name}.out"
    try:
        rel = _sanitize_member_path(inner_name)
        target = _next_target(rel)
        if isinstance(stream_source, Path):
            compressed_size = stream_source.stat().st_size
        with _open_compressed_stream(stream_source, kind) as stream:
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
        if record_corrupt_warning:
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
    return _safe_extract_stream(
        archive_path,
        unpack_root,
        kind=kind,
        budget=budget,
        tool=tool,
        depth=depth,
        archive_label=archive_label,
    )


def _extract_embedded_archives_bounded(
    input_path: Path,
    unpack_root: Path,
    *,
    signatures: list[BinwalkSignature],
    input_mime: str,
    png_iend_end: int | None,
    budget: ExtractionBudget,
) -> list[StagedArtifact]:
    """Fallback bounded streaming extractor for embedded archives when FUSE is unavailable."""
    input_size = input_path.stat().st_size
    if input_size <= 0:
        return []

    candidates: list[tuple[int, str, bool]] = []
    seen_offsets: set[int] = set()

    with input_path.open("rb") as raw_fh:
        for sig in signatures:
            if sig.offset in seen_offsets or sig.offset < 0 or sig.offset >= input_size:
                continue
            raw_fh.seek(sig.offset)
            head = raw_fh.read(265)
            kind = _detect_archive_kind_from_bytes(head)
            if kind is not None:
                seen_offsets.add(sig.offset)
                candidates.append((sig.offset, kind, True))

        scan_start = png_iend_end if (input_mime == "image/png" and png_iend_end is not None) else 0
        magic_table: tuple[tuple[bytes, int, str], ...] = (
            (b"PK\x03\x04", 0, "zip"),
            (b"\xfd7zXZ\x00", 0, "xz"),
            (b"\x1f\x8b\x08", 0, "gzip"),
            (b"ustar", 257, "tar"),
        )
        raw_fh.seek(scan_start)
        pos = scan_start
        overlap = 264
        tail = b""
        while True:
            block = raw_fh.read(_STREAM_CHUNK_BYTES)
            if not block:
                break
            window = tail + block
            base_offset = pos - len(tail)
            for magic, magic_shift, kind in magic_table:
                idx = window.find(magic)
                while idx != -1:
                    abs_offset = base_offset + idx - magic_shift
                    if (
                        abs_offset >= scan_start
                        and abs_offset not in seen_offsets
                        and (abs_offset > 0 or kind == "zip")
                    ):
                        seen_offsets.add(abs_offset)
                        candidates.append((abs_offset, kind, False))
                    idx = window.find(magic, idx + 1)
            pos += len(block)
            tail = window[-overlap:]

        artifacts: list[StagedArtifact] = []
        processed_spans: list[tuple[int, int]] = []
        for offset, kind, from_sig in candidates:
            if budget.remaining_files <= 0 or budget.remaining_bytes <= 0:
                break
            if any(span_start <= offset < span_end for span_start, span_end in processed_spans):
                continue
            slice_len = input_size - offset
            slice_stream = _OffsetSliceIO(raw_fh, offset, slice_len)
            label = f"offset_{offset}.{kind}"
            rel_spans: list[tuple[int, int]] = []
            artifacts.extend(
                _safe_extract_stream(
                    slice_stream,
                    unpack_root,
                    kind=kind,
                    budget=budget,
                    tool="streaming",
                    depth=1,
                    archive_label=label,
                    compressed_size=slice_len,
                    record_corrupt_warning=from_sig,
                    consumed_spans_out=rel_spans,
                )
            )
            for rel_start, rel_end in rel_spans:
                processed_spans.append((offset + rel_start, offset + rel_end))
    return artifacts


def _matches_input_image_type(suffix: str, input_mime: str) -> bool:
    ext = suffix.lower()
    expected = _MIME_EXTENSIONS.get(input_mime, frozenset())
    return ext in expected


def _is_cover_foremost_entry(entry: ForemostEntry, *, input_mime: str) -> bool:
    """Return True if a Foremost audit entry matches the original cover image at offset 0."""
    return entry.offset == 0 and _matches_input_image_type(Path(entry.name).suffix, input_mime)


def _pgid_for_pid(pid: int) -> tuple[int, int] | None:
    """Return ``(ppid, pgid)`` for *pid* from ``/proc/<pid>/stat``, or ``None``."""
    if os.name != "posix" or pid <= 0:
        return None
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    rparen = raw.rfind(")")
    if rparen == -1:
        return None
    fields = raw[rparen + 2 :].split()
    if len(fields) < 3:
        return None
    try:
        return int(fields[1]), int(fields[2])
    except ValueError:
        return None


def _list_direct_child_pids() -> set[int]:
    """Snapshot current direct child PIDs of this process."""
    if os.name != "posix":
        return set()
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return set()
    my_pid = os.getpid()
    pids: set[int] = set()
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == my_pid:
            continue
        info = _pgid_for_pid(pid)
        if info is not None and info[0] == my_pid:
            pids.add(pid)
    return pids


def _pid_belongs_to_tool(
    pid: int,
    *,
    tool_cwd: Path,
    watch_dir: Path,
    backing_dir: Path | None,
) -> bool:
    """Return True only if *pid* belongs to the active tool invocation (no FUSE VFS calls)."""
    proc_entry = Path(f"/proc/{pid}")
    with suppress(OSError):
        proc_cwd = Path(os.path.normpath(os.readlink(proc_entry / "cwd")))
        if proc_cwd.is_relative_to(tool_cwd):
            return True
    fd_dir = proc_entry / "fd"
    with suppress(OSError):
        for fd_link in fd_dir.iterdir():
            with suppress(OSError):
                target = Path(os.path.normpath(os.readlink(fd_link)))
                if target.is_relative_to(watch_dir):
                    return True
                if backing_dir is not None and target.is_relative_to(backing_dir):
                    return True
    with suppress(OSError):
        cmdline = (proc_entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode(
            "utf-8", errors="ignore"
        )
        if str(watch_dir) in cmdline:
            return True
    return False


def _discover_tool_pgids(
    pre_existing_pids: set[int],
    *,
    tool_cwd: Path,
    watch_dir: Path,
    backing_dir: Path | None,
) -> set[int]:
    """Identify process groups spawned for the active tool invocation only."""
    if os.name != "posix":
        return set()
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return set()

    my_pid = os.getpid()
    my_pgrp = -1
    with suppress(OSError):
        my_pgrp = os.getpgid(0)

    pgids: set[int] = set()
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == my_pid or pid in pre_existing_pids:
            continue
        info = _pgid_for_pid(pid)
        if info is None:
            continue
        ppid, pgrp = info
        if ppid != my_pid or pgrp <= 0 or pgrp == my_pgrp:
            continue
        if _pid_belongs_to_tool(
            pid,
            tool_cwd=tool_cwd,
            watch_dir=watch_dir,
            backing_dir=backing_dir,
        ):
            pgids.add(pgrp)
    return pgids


def _kill_tracked_process_groups(tracked_pgids: set[int]) -> None:
    """Terminate only tracked offending tool process groups via ``SIGKILL``."""
    if os.name != "posix" or not tracked_pgids:
        return
    my_pgrp = -1
    with suppress(OSError):
        my_pgrp = os.getpgid(0)
    for pgid in list(tracked_pgids):
        if pgid > 0 and pgid != my_pgrp:
            with suppress(ProcessLookupError, PermissionError, OSError):
                os.killpg(pgid, signal.SIGKILL)


def _pack_fuse_attr(st: os.stat_result, nodeid: int) -> bytes:
    atime_ns = st.st_atime_ns
    mtime_ns = st.st_mtime_ns
    ctime_ns = st.st_ctime_ns
    return struct.pack(
        _FUSE_ATTR_FMT,
        nodeid,
        st.st_size,
        st.st_blocks,
        atime_ns // 1_000_000_000,
        mtime_ns // 1_000_000_000,
        ctime_ns // 1_000_000_000,
        atime_ns % 1_000_000_000,
        mtime_ns % 1_000_000_000,
        ctime_ns % 1_000_000_000,
        st.st_mode,
        st.st_nlink,
        st.st_uid,
        st.st_gid,
        st.st_rdev,
        4096,
        0,
    )


class _QuotaFuseMount:
    """Userspace FUSE passthrough enforcing hard storage and file-count caps live."""

    def __init__(
        self,
        *,
        mountpoint: Path,
        backing: Path,
        max_bytes: int,
        max_files: int,
        skip_names: frozenset[str],
        budget: ExtractionBudget,
        tool: str,
        on_violation: Callable[[int], None],
    ) -> None:
        self.mountpoint = mountpoint
        self.backing = backing
        self.max_bytes = max(0, max_bytes)
        self.max_files = max(0, max_files)
        self.skip_names = skip_names
        self.budget = budget
        self.tool = tool
        self.on_violation = on_violation

        self.lock = threading.Lock()
        self.node_to_rel: dict[int, str] = {1: ""}
        self.rel_to_node: dict[str, int] = {"": 1}
        self.next_nodeid = 2
        self.fds: dict[int, tuple[int, str, bool]] = {}
        self.dir_handles: dict[int, list[tuple[int, str, int]]] = {}
        self.next_fh = 1
        self.file_sizes: dict[str, int] = {}
        self.skipped_files: set[str] = set()
        self.stored_bytes = 0
        self.peak_bytes = 0
        self.tripped = False
        self.observed_pgids: set[int] = set()
        self.my_pgrp = -1
        with suppress(OSError):
            self.my_pgrp = os.getpgid(0)

        self.fuse_fd = -1
        self.fm_bin = shutil.which("fusermount3") or shutil.which("fusermount")
        self.thread: threading.Thread | None = None
        self.ready = threading.Event()
        self.stop = False

    def start(self) -> bool:
        """Mount the hard-quota FUSE layer at ``self.mountpoint`` if supported."""
        if os.name != "posix" or self.fm_bin is None or not Path("/dev/fuse").exists():
            return False

        s1, s2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            env = dict(os.environ, _FUSE_COMMFD=str(s2.fileno()))
            proc = subprocess.Popen(
                [self.fm_bin, "--", str(self.mountpoint)],
                pass_fds=(s2.fileno(),),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            s2.close()
            _msg, ancdata, _flags, _addr = s1.recvmsg(1, socket.CMSG_SPACE(4))
            rc = proc.wait(timeout=5.0)
            if rc != 0 or not ancdata:
                return False
            _lvl, _tp, cmsg_data = ancdata[0]
            self.fuse_fd = struct.unpack("i", cmsg_data[:4])[0]
        except (OSError, subprocess.SubprocessError):
            with suppress(OSError):
                s2.close()
            return False
        finally:
            with suppress(OSError):
                s1.close()

        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()
        if not self.ready.wait(timeout=5.0):
            self.close()
            return False
        return True

    def close(self) -> None:
        """Unmount ``self.mountpoint`` and join the FUSE server thread."""
        self.stop = True
        if self.fm_bin is not None:
            res = subprocess.run(
                [self.fm_bin, "-u", str(self.mountpoint)],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if res.returncode != 0:
                subprocess.run(
                    [self.fm_bin, "-u", "-z", str(self.mountpoint)],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        if self.thread is not None:
            self.thread.join(timeout=2.0)
        for fd, _, _ in list(self.fds.values()):
            with suppress(OSError):
                os.close(fd)
        self.fds.clear()
        if self.fuse_fd >= 0:
            with suppress(OSError):
                os.close(self.fuse_fd)
            self.fuse_fd = -1

    def _get_node(self, rel: str) -> int:
        nid = self.rel_to_node.get(rel)
        if nid is None:
            nid = self.next_nodeid
            self.next_nodeid += 1
            self.rel_to_node[rel] = nid
            self.node_to_rel[nid] = rel
        return nid

    def _path_for_node(self, nodeid: int) -> tuple[str, Path]:
        rel = self.node_to_rel[nodeid]
        return rel, (self.backing / rel if rel else self.backing)

    def _record_caller_pid(self, pid: int) -> None:
        if pid <= 0:
            return
        info = _pgid_for_pid(pid)
        if info is not None and info[1] > 0 and info[1] != self.my_pgrp:
            self.observed_pgids.add(info[1])

    def _is_external_caller(self, pid: int) -> bool:
        if pid <= 0 or pid == os.getpid():
            return False
        info = _pgid_for_pid(pid)
        return info is not None and info[1] != self.my_pgrp

    def _trip_violation(self, kind: str, message: str, pid: int, path: str = "") -> None:
        self.tripped = True
        self.budget.record_warning(kind, message, path=path)
        self.on_violation(pid)

    def _reply(self, unique: int, err: int = 0, payload: bytes = b"") -> None:
        hdr = struct.pack(
            _FUSE_OUT_HDR_FMT,
            _FUSE_OUT_HDR_SIZE + len(payload),
            -err if err > 0 else err,
            unique,
        )
        os.write(self.fuse_fd, hdr + payload)

    def _serve(self) -> None:
        buf_size = 1024 * 1024 + 4096
        while not self.stop:
            try:
                data = os.read(self.fuse_fd, buf_size)
            except OSError as exc:
                if exc.errno == errno.EINTR:
                    continue
                break
            if not data or len(data) < _FUSE_IN_HDR_SIZE:
                break
            length, opcode, unique, nodeid, _uid, _gid, pid, _ext, _pad = struct.unpack_from(
                _FUSE_IN_HDR_FMT, data, 0
            )
            body = data[_FUSE_IN_HDR_SIZE:length]
            try:
                self._dispatch(opcode, unique, nodeid, pid, body)
            except (OSError, KeyError, ValueError, struct.error, UnicodeError) as exc:
                err_code = exc.errno if isinstance(exc, OSError) and exc.errno else errno.EIO
                with suppress(OSError):
                    self._reply(unique, err_code)

    def _dispatch(
        self, opcode: int, unique: int, nodeid: int, pid: int, body: bytes
    ) -> None:
        if opcode == _FUSE_INIT:
            _major, minor, max_ra, _flags = struct.unpack_from("<IIII", body, 0)
            payload = struct.pack(
                "<IIIIHHIIHHII",
                _FUSE_KERNEL_VERSION,
                min(minor, _FUSE_KERNEL_MINOR_VERSION),
                max_ra,
                0,
                12,
                9,
                131072,
                1,
                32,
                0,
                0,
                0,
            ) + (b"\x00" * 24)
            self._reply(unique, 0, payload)
            self.ready.set()
            return
        if opcode in (_FUSE_FORGET, _FUSE_BATCH_FORGET):
            return
        if opcode == _FUSE_DESTROY:
            self._reply(unique, 0)
            self.stop = True
            return

        self._record_caller_pid(pid)

        if opcode == _FUSE_GETATTR:
            _rel, path = self._path_for_node(nodeid)
            st = path.lstat()
            self._reply(
                unique,
                0,
                struct.pack(_FUSE_ATTR_OUT_FMT, 0, 0, 0, *struct.unpack(_FUSE_ATTR_FMT, _pack_fuse_attr(st, nodeid))),
            )
            return

        if opcode == _FUSE_LOOKUP:
            name = body.split(b"\x00", 1)[0].decode("utf-8", "surrogateescape")
            parent_rel, parent_path = self._path_for_node(nodeid)
            if name in ("", ".", "..") or "/" in name:
                self._reply(unique, errno.ENOENT)
                return
            child_path = parent_path / name
            st = child_path.lstat()
            rel = f"{parent_rel}/{name}" if parent_rel else name
            nid = self._get_node(rel)
            self._reply(
                unique,
                0,
                struct.pack(_FUSE_ENTRY_OUT_FMT, nid, 1, 0, 0, 0, 0, *struct.unpack(_FUSE_ATTR_FMT, _pack_fuse_attr(st, nid))),
            )
            return

        if opcode == _FUSE_MKDIR:
            mode, _umask = struct.unpack_from("<II", body, 0)
            name = body[8:].split(b"\x00", 1)[0].decode("utf-8", "surrogateescape")
            parent_rel, parent_path = self._path_for_node(nodeid)
            child_path = parent_path / name
            os.mkdir(child_path, (mode & 0o777) or 0o755)
            st = child_path.lstat()
            rel = f"{parent_rel}/{name}" if parent_rel else name
            nid = self._get_node(rel)
            self._reply(
                unique,
                0,
                struct.pack(_FUSE_ENTRY_OUT_FMT, nid, 1, 0, 0, 0, 0, *struct.unpack(_FUSE_ATTR_FMT, _pack_fuse_attr(st, nid))),
            )
            return

        if opcode in (_FUSE_SYMLINK, _FUSE_LINK):
            raw_name = body if opcode == _FUSE_SYMLINK else body[8:]
            link_name = raw_name.split(b"\x00", 1)[0].decode("utf-8", "surrogateescape")
            parent_rel, _parent_path = self._path_for_node(nodeid)
            rel = f"{parent_rel}/{link_name}" if parent_rel else link_name
            self._reply(unique, errno.EPERM)
            self._trip_violation(
                "zip_slip",
                f"Blocked symlink/hardlink creation by {self.tool}: {rel}",
                pid,
                path=rel,
            )
            return

        if opcode == _FUSE_MKNOD:
            mode, _rdev, _umask, _pad = struct.unpack_from("<IIII", body, 0)
            name = body[16:].split(b"\x00", 1)[0].decode("utf-8", "surrogateescape")
            parent_rel, parent_path = self._path_for_node(nodeid)
            rel = f"{parent_rel}/{name}" if parent_rel else name
            if not stat.S_ISREG(mode):
                self._reply(unique, errno.EPERM)
                self._trip_violation(
                    "zip_slip",
                    f"Blocked non-regular mknod by {self.tool}: {rel}",
                    pid,
                    path=rel,
                )
                return
            skipped = name in self.skip_names
            with self.lock:
                non_skipped_count = len(self.file_sizes) - len(self.skipped_files)
                if (
                    not skipped
                    and rel not in self.file_sizes
                    and non_skipped_count >= self.max_files
                    and self._is_external_caller(pid)
                ):
                    self._trip_violation(
                        "file_count_limit",
                        f"Aborted {self.tool}: extracted file count exceeded cap ({self.max_files})",
                        pid,
                        path=rel,
                    )
                    self._reply(unique, errno.ENOSPC)
                    return
                child_path = parent_path / name
                fd = os.open(child_path, os.O_RDWR | os.O_CREAT | os.O_EXCL, (mode & 0o777) or 0o644)
                st = os.fstat(fd)
                os.close(fd)
                self.file_sizes.setdefault(rel, 0)
                if skipped:
                    self.skipped_files.add(rel)
                nid = self._get_node(rel)
            self._reply(
                unique,
                0,
                struct.pack(_FUSE_ENTRY_OUT_FMT, nid, 1, 0, 0, 0, 0, *struct.unpack(_FUSE_ATTR_FMT, _pack_fuse_attr(st, nid))),
            )
            return

        if opcode == _FUSE_CREATE:
            flags, mode, _umask, _of = struct.unpack_from("<IIII", body, 0)
            name = body[16:].split(b"\x00", 1)[0].decode("utf-8", "surrogateescape")
            parent_rel, parent_path = self._path_for_node(nodeid)
            rel = f"{parent_rel}/{name}" if parent_rel else name
            skipped = name in self.skip_names
            with self.lock:
                non_skipped_count = len(self.file_sizes) - len(self.skipped_files)
                if (
                    not skipped
                    and rel not in self.file_sizes
                    and non_skipped_count >= self.max_files
                    and self._is_external_caller(pid)
                ):
                    self._trip_violation(
                        "file_count_limit",
                        f"Aborted {self.tool}: extracted file count exceeded cap ({self.max_files})",
                        pid,
                        path=rel,
                    )
                    self._reply(unique, errno.ENOSPC)
                    return
                child_path = parent_path / name
                open_flags = os.O_RDWR | os.O_CREAT
                if flags & os.O_EXCL:
                    open_flags |= os.O_EXCL
                if flags & os.O_TRUNC:
                    open_flags |= os.O_TRUNC
                fd = os.open(child_path, open_flags, (mode & 0o777) or 0o644)
                st = os.fstat(fd)
                old = self.file_sizes.get(rel, 0)
                self.file_sizes[rel] = st.st_size
                if skipped:
                    self.skipped_files.add(rel)
                self.stored_bytes += st.st_size - old
                self.peak_bytes = max(self.peak_bytes, self.stored_bytes)
                nid = self._get_node(rel)
                fh = self.next_fh
                self.next_fh += 1
                self.fds[fh] = (fd, rel, skipped)
            entry = struct.pack(
                _FUSE_ENTRY_OUT_FMT,
                nid,
                1,
                0,
                0,
                0,
                0,
                *struct.unpack(_FUSE_ATTR_FMT, _pack_fuse_attr(st, nid)),
            )
            self._reply(unique, 0, entry + struct.pack("<QII", fh, 0, 0))
            return

        if opcode == _FUSE_OPEN:
            flags, _of = struct.unpack_from("<II", body, 0)
            rel, path = self._path_for_node(nodeid)
            skipped = path.name in self.skip_names
            acc = os.O_RDWR if (flags & (os.O_WRONLY | os.O_RDWR | os.O_TRUNC | os.O_APPEND)) else os.O_RDONLY
            fd = os.open(path, acc | (os.O_TRUNC if (flags & os.O_TRUNC) else 0))
            if flags & os.O_TRUNC:
                with self.lock:
                    old = self.file_sizes.get(rel, 0)
                    self.file_sizes[rel] = 0
                    if skipped:
                        self.skipped_files.add(rel)
                    self.stored_bytes = max(0, self.stored_bytes - old)
            fh = self.next_fh
            self.next_fh += 1
            self.fds[fh] = (fd, rel, skipped)
            self._reply(unique, 0, struct.pack("<QII", fh, 0, 0))
            return

        if opcode == _FUSE_WRITE:
            fh, offset, size, _wflags, _lo, _flags, _pad = struct.unpack_from("<QQIIQII", body, 0)
            payload = body[40 : 40 + size]
            fd, rel, _skipped = self.fds[fh]
            with self.lock:
                old_sz = self.file_sizes.get(rel, os.fstat(fd).st_size)
                end_pos = offset + len(payload)
                delta = max(0, end_pos - old_sz)
                if self.stored_bytes + delta > self.max_bytes:
                    self._trip_violation(
                        "zip_bomb",
                        f"Aborted {self.tool}: total extracted bytes exceeded cap ({self.max_bytes} B)",
                        pid,
                        path=rel,
                    )
                    allowed = max(0, self.max_bytes - self.stored_bytes)
                    cap_end = old_sz + allowed
                    can_write = max(0, cap_end - offset)
                    if can_write <= 0:
                        self._reply(unique, errno.ENOSPC)
                        return
                    payload = payload[:can_write]
                written = os.pwrite(fd, payload, offset)
                new_sz = max(old_sz, offset + written)
                self.file_sizes[rel] = new_sz
                self.stored_bytes += new_sz - old_sz
                self.peak_bytes = max(self.peak_bytes, self.stored_bytes)
            self._reply(unique, 0, struct.pack("<II", written, 0))
            return

        if opcode == _FUSE_READ:
            fh, offset, size, _rf, _lo, _fl, _pad = struct.unpack_from("<QQIIQII", body, 0)
            fd, _rel, _skipped = self.fds[fh]
            self._reply(unique, 0, os.pread(fd, size, offset))
            return

        if opcode == _FUSE_SETATTR:
            valid, _pad, _fh, new_size, _lo, _a, _m, _c, _an, _mn, _cn, mode = struct.unpack_from(
                "<IIQQQQQQIIII", body, 0
            )
            rel, path = self._path_for_node(nodeid)
            if valid & _FATTR_SIZE:
                with self.lock:
                    old_sz = self.file_sizes.get(rel, path.lstat().st_size)
                    if new_size > old_sz:
                        delta = new_size - old_sz
                        if self.stored_bytes + delta > self.max_bytes:
                            self._trip_violation(
                                "zip_bomb",
                                f"Aborted {self.tool}: total extracted bytes exceeded cap ({self.max_bytes} B)",
                                pid,
                                path=rel,
                            )
                            self._reply(unique, errno.ENOSPC)
                            return
                    os.truncate(path, new_size)
                    self.file_sizes[rel] = new_size
                    self.stored_bytes += new_size - old_sz
                    self.peak_bytes = max(self.peak_bytes, self.stored_bytes)
            if valid & _FATTR_MODE:
                os.chmod(path, mode & 0o777)
            st = path.lstat()
            self._reply(
                unique,
                0,
                struct.pack(_FUSE_ATTR_OUT_FMT, 0, 0, 0, *struct.unpack(_FUSE_ATTR_FMT, _pack_fuse_attr(st, nodeid))),
            )
            return

        if opcode == _FUSE_FALLOCATE:
            fh, offset, length, _mode, _pad = struct.unpack_from("<QQQII", body, 0)
            fd, rel, _skipped = self.fds[fh]
            with self.lock:
                old_sz = self.file_sizes.get(rel, os.fstat(fd).st_size)
                new_sz = max(old_sz, offset + length)
                delta = max(0, new_sz - old_sz)
                if self.stored_bytes + delta > self.max_bytes:
                    self._trip_violation(
                        "zip_bomb",
                        f"Aborted {self.tool}: total extracted bytes exceeded cap ({self.max_bytes} B)",
                        pid,
                        path=rel,
                    )
                    self._reply(unique, errno.ENOSPC)
                    return
            self._reply(unique, errno.EOPNOTSUPP)
            return

        if opcode in (_FUSE_FLUSH, _FUSE_FSYNC, _FUSE_FSYNCDIR, _FUSE_ACCESS):
            self._reply(unique, 0)
            return

        if opcode in (_FUSE_GETXATTR, _FUSE_LISTXATTR, _FUSE_SETXATTR, _FUSE_REMOVEXATTR):
            self._reply(unique, errno.ENODATA)
            return

        if opcode == _FUSE_RELEASE:
            fh = struct.unpack_from("<Q", body, 0)[0]
            info = self.fds.pop(fh, None)
            if info is not None:
                with suppress(OSError):
                    os.close(info[0])
            self._reply(unique, 0)
            return

        if opcode == _FUSE_OPENDIR:
            rel, path = self._path_for_node(nodeid)
            items = []
            for entry in os.scandir(path):
                erel = f"{rel}/{entry.name}" if rel else entry.name
                nid = self._get_node(erel)
                dtype = stat.S_IFMT(entry.stat(follow_symlinks=False).st_mode) >> 12
                items.append((nid, entry.name, dtype))
            fh = self.next_fh
            self.next_fh += 1
            self.dir_handles[fh] = items
            self._reply(unique, 0, struct.pack("<QII", fh, 0, 0))
            return

        if opcode == _FUSE_READDIR:
            fh, offset, size, _rf, _lo, _fl, _pad = struct.unpack_from("<QQIIQII", body, 0)
            items = self.dir_handles.get(fh, [])
            out = bytearray()
            for idx in range(offset, len(items)):
                nid, name, dtype = items[idx]
                name_b = name.encode("utf-8", "surrogateescape")
                rec_len = (24 + len(name_b) + 7) & ~7
                if len(out) + rec_len > size:
                    break
                pad_len = rec_len - (24 + len(name_b))
                out.extend(struct.pack("<QQII", nid, idx + 1, len(name_b), dtype))
                out.extend(name_b)
                out.extend(b"\x00" * pad_len)
            self._reply(unique, 0, bytes(out))
            return

        if opcode == _FUSE_RELEASEDIR:
            fh = struct.unpack_from("<Q", body, 0)[0]
            self.dir_handles.pop(fh, None)
            self._reply(unique, 0)
            return

        if opcode == _FUSE_UNLINK:
            name = body.split(b"\x00", 1)[0].decode("utf-8", "surrogateescape")
            parent_rel, parent_path = self._path_for_node(nodeid)
            rel = f"{parent_rel}/{name}" if parent_rel else name
            with self.lock:
                os.unlink(parent_path / name)
                old = self.file_sizes.pop(rel, 0)
                self.skipped_files.discard(rel)
                self.stored_bytes = max(0, self.stored_bytes - old)
            self._reply(unique, 0)
            return

        if opcode == _FUSE_RMDIR:
            name = body.split(b"\x00", 1)[0].decode("utf-8", "surrogateescape")
            _parent_rel, parent_path = self._path_for_node(nodeid)
            os.rmdir(parent_path / name)
            self._reply(unique, 0)
            return

        if opcode in (_FUSE_RENAME, _FUSE_RENAME2):
            hdr_len = 8 if opcode == _FUSE_RENAME else 16
            newdir = struct.unpack_from("<Q", body, 0)[0]
            parts = body[hdr_len:].split(b"\x00")
            old_name = parts[0].decode("utf-8", "surrogateescape")
            new_name = parts[1].decode("utf-8", "surrogateescape")
            old_parent_rel, old_parent_path = self._path_for_node(nodeid)
            new_parent_rel, new_parent_path = self._path_for_node(newdir)
            old_rel = f"{old_parent_rel}/{old_name}" if old_parent_rel else old_name
            new_rel = f"{new_parent_rel}/{new_name}" if new_parent_rel else new_name
            with self.lock:
                os.replace(old_parent_path / old_name, new_parent_path / new_name)
                if old_rel in self.file_sizes:
                    sz = self.file_sizes.pop(old_rel)
                    self.skipped_files.discard(old_rel)
                    self.file_sizes[new_rel] = sz
                    if new_name in self.skip_names:
                        self.skipped_files.add(new_rel)
                old_nid = self.rel_to_node.pop(old_rel, None)
                if old_nid is not None:
                    self.rel_to_node[new_rel] = old_nid
                    self.node_to_rel[old_nid] = new_rel
            self._reply(unique, 0)
            return

        if opcode == _FUSE_STATFS:
            bsize = 4096
            blocks = max(1, (self.max_bytes + bsize - 1) // bsize)
            free_b = max(0, (self.max_bytes - self.stored_bytes) // bsize)
            non_skipped_count = len(self.file_sizes) - len(self.skipped_files)
            free_f = max(0, self.max_files - non_skipped_count)
            self._reply(
                unique,
                0,
                struct.pack(
                    "<QQQQQIIIIIIIIII",
                    blocks,
                    free_b,
                    free_b,
                    self.max_files,
                    free_f,
                    bsize,
                    255,
                    bsize,
                    0,
                    0,
                    0,
                    0,
                    0,
                    0,
                    0,
                ),
            )
            return

        self._reply(unique, errno.ENOSYS)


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
    """Scan *watch_dir* live; measure pre-prune bytes and kill/prune violations."""
    entries: list[tuple[Path, int, str]] = []
    observed_before_prune = 0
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

            observed_before_prune += st.st_size
            if fname in skip_names:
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
    require_hard_quota: bool = True,
) -> tuple[RunResult | None, bool, bool, bool, bool]:
    """Run ``run_tool`` under hard FUSE quota; abort external carving if unmountable."""
    watch_dir.mkdir(parents=True, exist_ok=True)
    tool_cwd = cwd / f".work-{tool}-{uuid.uuid4().hex[:8]}"
    tool_cwd.mkdir(parents=True, exist_ok=True)
    backing_dir = cwd / f".backing-{tool}-{uuid.uuid4().hex[:8]}"
    backing_dir.mkdir(parents=True, exist_ok=True)
    resolved_tool_cwd = tool_cwd.resolve()
    resolved_watch_dir = watch_dir.resolve()
    resolved_backing_dir = backing_dir.resolve()

    stop_event = threading.Event()
    guard_lock = threading.Lock()
    guard_state = {"tripped": False, "peak_bytes": 0}
    tracked_pgids: set[int] = set()
    pre_existing_pids = _list_direct_child_pids()

    remaining_bytes = budget.remaining_bytes
    remaining_files = budget.remaining_files
    max_single = budget.limits.max_single_file_bytes

    def _refresh_and_kill(caller_pid: int = 0) -> None:
        with guard_lock:
            if caller_pid > 0:
                info = _pgid_for_pid(caller_pid)
                my_pgrp = -1
                with suppress(OSError):
                    my_pgrp = os.getpgid(0)
                if info is not None and info[1] > 0 and info[1] != my_pgrp:
                    tracked_pgids.add(info[1])
            tracked_pgids.update(
                _discover_tool_pgids(
                    pre_existing_pids,
                    tool_cwd=resolved_tool_cwd,
                    watch_dir=resolved_watch_dir,
                    backing_dir=resolved_backing_dir,
                )
            )
            _kill_tracked_process_groups(tracked_pgids)

    fuse_mount: _QuotaFuseMount | None = _QuotaFuseMount(
        mountpoint=watch_dir,
        backing=backing_dir,
        max_bytes=remaining_bytes,
        max_files=remaining_files,
        skip_names=skip_names,
        budget=budget,
        tool=tool,
        on_violation=_refresh_and_kill,
    )
    if not fuse_mount.start():
        fuse_mount = None

    if fuse_mount is None and require_hard_quota:
        with suppress(OSError):
            backing_dir.rmdir()
        with suppress(OSError):
            tool_cwd.rmdir()
        return None, True, False, False, False

    scan_dir = backing_dir if fuse_mount is not None else watch_dir

    def _monitor() -> None:
        while not stop_event.is_set():
            with guard_lock:
                if fuse_mount is not None:
                    tracked_pgids.update(fuse_mount.observed_pgids)
                tracked_pgids.update(
                    _discover_tool_pgids(
                        pre_existing_pids,
                        tool_cwd=resolved_tool_cwd,
                        watch_dir=resolved_watch_dir,
                        backing_dir=resolved_backing_dir if fuse_mount is not None else None,
                    )
                )
                observed, tripped = _prune_watch_dir(
                    scan_dir,
                    max_total_bytes=remaining_bytes,
                    max_single_file_bytes=max_single,
                    max_files=remaining_files,
                    skip_names=skip_names,
                    budget=budget,
                    tool=tool,
                )
                if fuse_mount is not None:
                    observed = max(observed, fuse_mount.peak_bytes)
                    tripped = tripped or fuse_mount.tripped
                guard_state["peak_bytes"] = max(guard_state["peak_bytes"], observed)
                if tripped:
                    guard_state["tripped"] = True
                    _kill_tracked_process_groups(tracked_pgids)
            stop_event.wait(_WATCH_POLL_SECONDS)

    monitor_thread = threading.Thread(target=_monitor, daemon=True)
    monitor_thread.start()

    proc: RunResult | None = None
    available = True
    launch_failed = False
    try:
        proc = run_tool(argv, cwd=tool_cwd, timeout=timeout)
    except FileNotFoundError:
        available = False
    except OSError:
        launch_failed = True
    finally:
        stop_event.set()
        monitor_thread.join(timeout=1.0)
        fuse_peak = 0
        fuse_tripped = False
        if fuse_mount is not None:
            fuse_peak = fuse_mount.peak_bytes
            fuse_tripped = fuse_mount.tripped
            fuse_mount.close()
        with guard_lock:
            final_observed, final_tripped = _prune_watch_dir(
                scan_dir,
                max_total_bytes=remaining_bytes,
                max_single_file_bytes=max_single,
                max_files=remaining_files,
                skip_names=skip_names,
                budget=budget,
                tool=tool,
            )
            final_peak = max(final_observed, fuse_peak)
            guard_state["peak_bytes"] = max(guard_state["peak_bytes"], final_peak)
            if final_tripped or fuse_tripped:
                guard_state["tripped"] = True
        if fuse_mount is not None and not watch_dir.is_mount():
            with suppress(OSError):
                watch_dir.rmdir()
                backing_dir.rename(watch_dir)

    budget.peak_temp_bytes = max(
        budget.peak_temp_bytes,
        budget.total_bytes + int(guard_state["peak_bytes"]),
    )
    return proc, available, bool(guard_state["tripped"]), launch_failed, fuse_mount is not None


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
    hard_quota_backend: str,
    extraction_diagnostic: str | None,
    audit_bytes: int = 0,
    audit_bytes_read: int = 0,
    audit_max_bytes: int = DEFAULT_MAX_AUDIT_BYTES,
    audit_truncated: bool = False,
) -> str:
    """Format the binwalk signature table, foremost audit summary, and carved files."""
    lines: list[str] = [f"File: {filename}"]
    lines.append(f"Hard Quota Guard: {hard_quota_backend}")
    if extraction_diagnostic:
        lines.append(f"Diagnostic: {extraction_diagnostic}")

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
    if audit_truncated:
        lines.append(
            f"  [TRUNCATED: read {audit_bytes_read} B of {audit_bytes} B (cap {audit_max_bytes} B)]"
        )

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


def _read_foremost_audit_bounded(
    audit_path: Path,
    *,
    budget: ExtractionBudget,
    unlink_if_oversized: bool = True,
) -> tuple[list[ForemostEntry], int, int, int, bool, str | None]:
    """Read Foremost ``audit.txt`` up to a strict byte cap, counting size in *budget*.

    Returns ``(entries, audit_size, bytes_read, effective_cap, truncated, diagnostic)``.
    """
    read_cap = max(
        0,
        min(
            budget.limits.max_audit_bytes,
            budget.limits.max_single_file_bytes,
            budget.remaining_bytes,
        ),
    )
    try:
        st = audit_path.lstat()
    except OSError:
        return [], 0, 0, read_cap, False, None

    if stat.S_ISLNK(st.st_mode) or not S_ISREG(st.st_mode):
        budget.record_warning(
            "zip_slip",
            "Rejected non-regular/symlink Foremost audit.txt",
            path="audit.txt",
        )
        return [], 0, 0, read_cap, False, None

    audit_size = st.st_size
    budget.peak_temp_bytes = max(budget.peak_temp_bytes, budget.total_bytes + audit_size)

    try:
        with audit_path.open("rb") as fh:
            raw = fh.read(read_cap + 1)
    except OSError:
        return [], audit_size, 0, read_cap, False, None

    truncated = len(raw) > read_cap or audit_size > read_cap
    audit_diagnostic: str | None = None
    if truncated:
        raw = raw[:read_cap]
        text = raw.decode("utf-8", errors="replace")
        if "\n" in text:
            text = text.rsplit("\n", 1)[0]
        audit_diagnostic = (
            f"Foremost audit.txt truncated to {len(raw)} B of {audit_size} B (cap {read_cap} B)"
        )
        if unlink_if_oversized:
            with suppress(OSError):
                audit_path.unlink()
    else:
        text = raw.decode("utf-8", errors="replace")

    charged = min(audit_size, budget.remaining_bytes)
    budget.total_bytes += charged
    budget.peak_temp_bytes = max(budget.peak_temp_bytes, budget.total_bytes)

    return parse_foremost_audit(text), audit_size, len(raw), read_cap, truncated, audit_diagnostic


def _run_optional_tool(
    argv: list[str],
    *,
    cwd: Path,
    timeout: float,
) -> tuple[RunResult | None, bool, bool]:
    """Run a CLI tool via ``run_tool``, returning ``(result, available, launch_failed)``."""
    try:
        return run_tool(argv, cwd=cwd, timeout=timeout), True, False
    except FileNotFoundError:
        return None, False, False
    except OSError:
        return None, True, True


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
        audit_bytes = 0
        audit_bytes_read = 0
        audit_max_bytes = min(self.limits.max_audit_bytes, self.limits.max_single_file_bytes, self.limits.max_total_bytes)
        audit_truncated = False
        audit_diagnostic: str | None = None

        staged_artifacts: list[StagedArtifact] = []
        step_timeout = max(5.0, self.timeout / 3.0)
        hard_quota_backend = "fuse"
        external_extraction_enabled = True
        extraction_diagnostic: str | None = None

        with tempfile.TemporaryDirectory(prefix="carving-", dir=ctx.result_dir) as tmp_str:
            tmp_root = Path(tmp_str)
            binwalk_dir = tmp_root / "binwalk"
            foremost_dir = tmp_root / "foremost"
            unpack_root = tmp_root / "unpacked"
            binwalk_dir.mkdir(parents=True, exist_ok=True)
            unpack_root.mkdir(parents=True, exist_ok=True)

            # 1. Binwalk signature scan (and bounded carving when non-cover signatures appear)
            scan_proc, binwalk_available, binwalk_launch_failed = _run_optional_tool(
                ["binwalk", input_path],
                cwd=tmp_root,
                timeout=step_timeout,
            )
            if binwalk_launch_failed:
                binwalk_failed = True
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
                    (
                        extract_proc,
                        _,
                        extract_tripped,
                        extract_launch_failed,
                        binwalk_hard_quota,
                    ) = _run_tool_with_disk_guard(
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
                        require_hard_quota=True,
                    )
                    if not binwalk_hard_quota:
                        hard_quota_backend = "unavailable"
                        external_extraction_enabled = False
                    if extract_launch_failed and not extract_tripped:
                        binwalk_failed = True
                    if extract_proc is not None:
                        if extract_proc.timed_out:
                            binwalk_timed_out = True
                            budget.record_warning(
                                "binwalk_timeout",
                                "binwalk extraction timed out; partial files checked safely",
                            )
                        elif not extract_tripped and extract_proc.returncode not in (0, None):
                            binwalk_failed = True

                    if binwalk_hard_quota:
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

            # 2. Foremost carving under FUSE quota, or audit-only (-w) when FUSE is unavailable
            (
                foremost_proc,
                foremost_available,
                foremost_tripped,
                foremost_launch_failed,
                foremost_hard_quota,
            ) = _run_tool_with_disk_guard(
                ["foremost", "-i", input_path, "-o", str(foremost_dir), "-q"],
                cwd=tmp_root,
                watch_dir=foremost_dir,
                budget=budget,
                tool="foremost",
                timeout=step_timeout,
                skip_names=frozenset({"audit.txt"}),
                require_hard_quota=True,
            )
            if not foremost_hard_quota:
                hard_quota_backend = "unavailable"
                external_extraction_enabled = False
                foremost_dir.mkdir(parents=True, exist_ok=True)
                foremost_proc, foremost_available, foremost_launch_failed = _run_optional_tool(
                    ["foremost", "-w", "-i", input_path, "-o", str(foremost_dir), "-q"],
                    cwd=tmp_root,
                    timeout=step_timeout,
                )

            if foremost_launch_failed and not foremost_tripped:
                foremost_failed = True
            if foremost_proc is not None:
                if foremost_proc.timed_out:
                    foremost_timed_out = True
                elif not foremost_tripped and foremost_proc.returncode not in (0, None):
                    foremost_failed = True

                audit_path = foremost_dir / "audit.txt"
                if audit_path.exists() or audit_path.is_symlink():
                    (
                        foremost_entries,
                        audit_bytes,
                        audit_bytes_read,
                        audit_max_bytes,
                        audit_truncated,
                        audit_diagnostic,
                    ) = _read_foremost_audit_bounded(
                        audit_path,
                        budget=budget,
                        unlink_if_oversized=True,
                    )

                if not foremost_hard_quota:
                    _prune_watch_dir(
                        foremost_dir,
                        max_total_bytes=0,
                        max_single_file_bytes=0,
                        max_files=0,
                        skip_names=frozenset({"audit.txt"}),
                        budget=budget,
                        tool="foremost",
                    )

                non_cover_foremost_entries = [
                    entry
                    for entry in foremost_entries
                    if not _is_cover_foremost_entry(entry, input_mime=input_mime)
                ]
                if foremost_hard_quota:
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
                else:
                    ignored_self_matches.extend(
                        entry.name
                        for entry in foremost_entries
                        if _is_cover_foremost_entry(entry, input_mime=input_mime)
                    )
            else:
                non_cover_foremost_entries = []

            if not external_extraction_enabled:
                extraction_diagnostic = (
                    "Hard storage quota mount unavailable (/dev/fuse inaccessible); "
                    "external binwalk -e and foremost disk carving disabled; using read-only scan "
                    "plus bounded in-Python streaming archive extraction."
                )
                if audit_diagnostic:
                    extraction_diagnostic = f"{extraction_diagnostic} {audit_diagnostic}"
                staged_artifacts.extend(
                    _extract_embedded_archives_bounded(
                        ctx.file_path,
                        unpack_root,
                        signatures=non_cover_signatures,
                        input_mime=input_mime,
                        png_iend_end=png_iend_end,
                        budget=budget,
                    )
                )
            elif audit_diagnostic:
                extraction_diagnostic = audit_diagnostic

            if not binwalk_available and not foremost_available and not staged_artifacts:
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
            hard_quota_backend=hard_quota_backend,
            extraction_diagnostic=extraction_diagnostic,
            audit_bytes=audit_bytes,
            audit_bytes_read=audit_bytes_read,
            audit_max_bytes=audit_max_bytes,
            audit_truncated=audit_truncated,
        )

        meta: dict[str, Any] = {
            "tools": ["binwalk", "foremost"],
            "hard_quota_backend": hard_quota_backend,
            "external_extraction_enabled": external_extraction_enabled,
            "extraction_diagnostic": extraction_diagnostic,
            "audit_bytes": audit_bytes,
            "audit_bytes_read": audit_bytes_read,
            "audit_max_bytes": audit_max_bytes,
            "audit_truncated": audit_truncated,
            "audit_diagnostic": audit_diagnostic,
            "binwalk_available": binwalk_available,
            "binwalk_timed_out": binwalk_timed_out,
            "binwalk_failed": binwalk_failed,
            "foremost_available": foremost_available,
            "foremost_timed_out": foremost_timed_out,
            "foremost_failed": foremost_failed,
            "signatures": [sig.to_dict() for sig in signatures],
            "non_cover_signatures": [sig.to_dict() for sig in non_cover_signatures],
            "foremost_audit": [entry.to_dict() for entry in foremost_entries],
            "non_cover_foremost_audit": [entry.to_dict() for entry in non_cover_foremost_entries],
            "ignored_self_matches": len(ignored_self_matches),
            "extracted_files": merged_files,
            "extracted_file_count": len(merged_files),
            "total_extracted_bytes": sum(item["size"] for item in merged_files),
            "peak_temp_bytes": budget.peak_temp_bytes,
            "security_warnings": budget.security_warnings,
            "rejected_paths": budget.rejected_paths,
            "limits_hit": budget.limits_hit,
        }

        if (
            merged_files
            or non_cover_signatures
            or non_cover_foremost_entries
            or budget.security_warnings
        ):
            parts: list[str] = []
            if merged_files:
                parts.append(f"carved/extracted {len(merged_files)} file(s)")
            elif non_cover_signatures:
                parts.append(f"detected {len(non_cover_signatures)} embedded signature(s)")
            elif non_cover_foremost_entries:
                parts.append(
                    f"detected {len(non_cover_foremost_entries)} embedded file(s) in foremost audit"
                )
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
