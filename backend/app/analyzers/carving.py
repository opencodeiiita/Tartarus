"""Binwalk and Foremost carving analyzer with zip-slip and zip-bomb protections.

Security model and resource-limit rationale
-------------------------------------------
1. **Path containment (zip-slip protection)**:
   - Every candidate file from ``binwalk``, ``foremost``, or nested ZIP
     inspection is checked with :func:`_is_safe_member_path` and
     :func:`_is_contained_regular_file`.
   - Symlinks (including symlinked parent directories), device nodes, FIFOs,
     absolute paths, Windows drive paths, and ``..`` traversal segments are
     rejected before any read or copy occurs.
   - Containment is verified via ``Path.resolve().relative_to(root.resolve())``
     after confirming no path component is a symlink via ``lstat``.

2. **Resource exhaustion (zip-bomb protection)**:
   - ``CarvingLimits`` enforces conservative defaults:
     * ``max_total_bytes = 50 MiB``: prevents disk exhaustion across all tools
       and nested archives.
     * ``max_file_count = 100``: prevents inode/file-count exhaustion from
       thousands of tiny files.
     * ``max_recursion_depth = 3``: bounds recursive archive/matryoshka depth.
     * ``max_individual_file_size = 20 MiB``: caps any single carved artifact.
   - :func:`safe_extract_zip` streams decompressed ZIP members in 64 KiB chunks
     and counts *actual* bytes read rather than trusting archive header sizes,
     aborting and unlinking immediately if a limit is exceeded.
   - External CLI tools (``binwalk`` and ``foremost``) do not natively enforce
     a global byte budget during their own subprocess execution. They are
     bounded by ``run_tool(..., timeout=...)`` inside an isolated staging
     directory beneath ``ctx.result_dir``, and their outputs are incrementally
     budget-checked and stream-copied into ``ctx.result_dir / "carving"``.
"""

from __future__ import annotations

import errno
import hashlib
import inspect
import os
import re
import stat
import tempfile
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.registry import register_analyzer
from app.utils.runner import RunResult, run_tool

_STREAM_CHUNK_BYTES = 65_536
_MAX_SIGNATURES_IN_OUTPUT = 200
_MAX_SIGNATURES_IN_META = 200
_MAX_AUDIT_READ_BYTES = 1_048_576
_MAX_REJECTED_PATHS_IN_META = 50
_STAGING_POLL_INTERVAL_SECONDS = 0.02
_CONTAINER_SIGNATURE_PREFIXES = (
    "png image",
    "jpeg image",
    "jpg image",
    "gif image",
    "tiff image",
    "pc bitmap",
    "bmp",
    "webp",
    "riff (little-endian) data",
    "microsoft icon",
)

_BINWALK_ROW_RE = re.compile(
    r"^\s*(?P<decimal>\d+)\s+(?P<hex>0x[0-9a-fA-F]+)\s+(?P<description>.+?)\s*$"
)
_FOREMOST_AUDIT_ROW_RE = re.compile(
    r"^\s*(?P<num>\d+):\s+(?P<filename>\S+)\s+(?P<size>\d+)\s*(?:[bB])?\s+(?P<offset>\d+)(?:\s+(?P<comment>.*))?$"
)


@dataclass(frozen=True, slots=True)
class CarvingLimits:
    """Configurable resource limits for safe carving and extraction."""

    max_total_bytes: int = 50 * 1024 * 1024  # 50 MiB
    max_file_count: int = 100
    max_recursion_depth: int = 3
    max_individual_file_size: int = 20 * 1024 * 1024  # 20 MiB
    max_traversal_entries: int = 1000

    def __post_init__(self) -> None:
        if (
            self.max_total_bytes < 1
            or self.max_file_count < 1
            or self.max_recursion_depth < 0
            or self.max_individual_file_size < 1
            or self.max_traversal_entries < 1
        ):
            raise ValueError("CarvingLimits values must be positive (depth >= 0)")

    def to_dict(self) -> dict[str, int]:
        return {
            "max_total_bytes": self.max_total_bytes,
            "max_file_count": self.max_file_count,
            "max_recursion_depth": self.max_recursion_depth,
            "max_individual_file_size": self.max_individual_file_size,
            "max_traversal_entries": self.max_traversal_entries,
        }


@dataclass
class _ExtractionBudget:
    """Shared mutable budget enforced across tools and recursive archives."""

    limits: CarvingLimits
    total_bytes: int = 0
    file_count: int = 0
    limit_exceeded: str | None = None
    rejected_paths: list[str] = field(default_factory=list)

    def can_start_file(self) -> bool:
        if self.limit_exceeded is not None:
            return False
        if self.file_count >= self.limits.max_file_count:
            self.limit_exceeded = (
                f"Maximum extracted file count ({self.limits.max_file_count}) exceeded"
            )
            return False
        return True

    def reserve_bytes(self, count: int, file_bytes: int) -> bool:
        if file_bytes > self.limits.max_individual_file_size:
            self.limit_exceeded = (
                f"Individual file size limit ({self.limits.max_individual_file_size} bytes) exceeded"
            )
            return False
        if self.total_bytes + count > self.limits.max_total_bytes:
            self.limit_exceeded = (
                f"Maximum total extracted bytes ({self.limits.max_total_bytes}) exceeded"
            )
            return False
        self.total_bytes += count
        return True


def parse_binwalk_output(stdout: str) -> list[dict[str, Any]]:
    """Parse Binwalk's signature table into structured rows."""
    signatures: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        match = _BINWALK_ROW_RE.match(line)
        if not match:
            continue
        desc = match.group("description").strip()
        sig_type = desc.split(",", 1)[0].strip() if desc else ""
        signatures.append(
            {
                "offset": int(match.group("decimal")),
                "offset_hex": match.group("hex"),
                "signature": sig_type,
                "description": desc,
            }
        )
    return signatures


def format_binwalk_table(signatures: list[dict[str, Any]]) -> str:
    """Format parsed Binwalk signatures as a readable text table."""
    if not signatures:
        return "No Binwalk signatures detected."
    lines = ["DECIMAL       HEXADECIMAL     DESCRIPTION", "-" * 72]
    for sig in signatures[:_MAX_SIGNATURES_IN_OUTPUT]:
        lines.append(
            f"{sig['offset']:<14}{sig['offset_hex']:<16}{sig['description']}"
        )
    if len(signatures) > _MAX_SIGNATURES_IN_OUTPUT:
        lines.append(
            f"... ({len(signatures) - _MAX_SIGNATURES_IN_OUTPUT} more signatures truncated)"
        )
    return "\n".join(lines)


def parse_foremost_audit(audit_text: str) -> list[dict[str, Any]]:
    """Parse Foremost's ``audit.txt`` file table into structured entries."""
    entries: list[dict[str, Any]] = []
    for line in audit_text.splitlines():
        match = _FOREMOST_AUDIT_ROW_RE.match(line)
        if not match:
            continue
        comment = (match.group("comment") or "").strip()
        entries.append(
            {
                "num": int(match.group("num")),
                "filename": match.group("filename"),
                "size": int(match.group("size")),
                "offset": int(match.group("offset")),
                "comment": comment,
            }
        )
    return entries


def _stream_sha256_and_size(path: Path) -> tuple[str, int]:
    """Compute SHA-256 and byte size by streaming in 64 KiB chunks."""
    digest = hashlib.sha256()
    total = 0
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as fh:
        while True:
            chunk = fh.read(_STREAM_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest(), total


def _has_symlink_ancestor(path: Path, root: Path) -> bool:
    """Return True if *path* or any ancestor up to (excluding) *root* is a symlink."""
    cur = path
    root_resolved = root.resolve()
    while True:
        try:
            st = cur.lstat()
        except OSError:
            return True
        if stat.S_ISLNK(st.st_mode):
            return True
        if cur == root or cur.resolve() == root_resolved:
            return False
        parent = cur.parent
        if parent == cur:
            return True
        cur = parent


def _is_safe_member_path(raw_name: str, dest_root: Path) -> Path | None:
    """Validate an archive member path against zip-slip and return its target Path."""
    if not raw_name or "\x00" in raw_name:
        return None
    normalized_slashes = raw_name.replace("\\", "/")
    if normalized_slashes.startswith("/"):
        return None
    if PureWindowsPath(raw_name).drive or PureWindowsPath(normalized_slashes).drive:
        return None

    posix = PurePosixPath(normalized_slashes)
    if posix.is_absolute() or not posix.parts or ".." in posix.parts:
        return None
    clean_parts = [part for part in posix.parts if part not in ("", ".")]
    if not clean_parts:
        return None

    dest_resolved = dest_root.resolve()
    candidate = dest_root.joinpath(*clean_parts)

    # Check existing ancestor directories for symlinks before resolving.
    probe = dest_root
    for part in clean_parts[:-1]:
        probe = probe / part
        if probe.is_symlink():
            return None

    try:
        candidate_resolved = candidate.resolve()
        candidate_resolved.relative_to(dest_resolved)
    except (OSError, ValueError):
        return None
    return candidate


def _is_contained_regular_file(path: Path, root: Path) -> bool:
    """Verify *path* is a non-symlink, non-hardlinked regular file strictly inside *root*."""
    try:
        st = path.lstat()
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    # Reject hard links (nlink > 1) inside staging so tools cannot link to external files.
    if st.st_nlink > 1:
        return False
    if _has_symlink_ancestor(path, root):
        return False
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def _open_safe_write_fd(dst: Path) -> int:
    """Open *dst* for writing without following symlinks."""
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_TRUNC
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    return os.open(dst, flags, 0o600)


def _stream_copy_with_budget(
    src: Path,
    dst: Path,
    budget: _ExtractionBudget,
) -> tuple[str, int] | None:
    """Stream-copy *src* to *dst* while enforcing individual and total byte budgets."""
    if not budget.can_start_file():
        return None

    dst.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    file_bytes = 0
    in_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    in_fd = os.open(src, in_flags)
    try:
        out_fd = _open_safe_write_fd(dst)
    except Exception:
        os.close(in_fd)
        raise
    try:
        with os.fdopen(in_fd, "rb") as src_fh, os.fdopen(out_fd, "wb") as dst_fh:
            while True:
                chunk = src_fh.read(_STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                file_bytes += len(chunk)
                if not budget.reserve_bytes(len(chunk), file_bytes):
                    dst_fh.close()
                    dst.unlink(missing_ok=True)
                    return None
                dst_fh.write(chunk)
                digest.update(chunk)
    except OSError:
        dst.unlink(missing_ok=True)
        raise

    budget.file_count += 1
    return digest.hexdigest(), file_bytes


def safe_extract_zip(
    zip_path: Path,
    dest_dir: Path,
    limits: CarvingLimits,
    budget: _ExtractionBudget,
    *,
    depth: int = 0,
) -> list[dict[str, Any]]:
    """Safely extract a ZIP archive with streaming zip-bomb and zip-slip checks.

    Returns metadata entries for every safely extracted regular file.
    """
    if depth > limits.max_recursion_depth:
        budget.limit_exceeded = (
            f"Maximum recursion depth ({limits.max_recursion_depth}) exceeded"
        )
        return []

    extracted: list[dict[str, Any]] = []
    nested_zips: list[Path] = []
    dest_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue

            # Reject symlink entries encoded in Unix external attributes.
            unix_mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(unix_mode):
                budget.rejected_paths.append(info.filename)
                continue

            target = _is_safe_member_path(info.filename, dest_dir)
            if target is None:
                budget.rejected_paths.append(info.filename)
                continue

            if not budget.can_start_file():
                break

            target.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            file_bytes = 0
            aborted = False

            out_fd = _open_safe_write_fd(target)
            with zf.open(info, "r") as member_fh, os.fdopen(out_fd, "wb") as out_fh:
                while True:
                    chunk = member_fh.read(_STREAM_CHUNK_BYTES)
                    if not chunk:
                        break
                    file_bytes += len(chunk)
                    if not budget.reserve_bytes(len(chunk), file_bytes):
                        aborted = True
                        break
                    out_fh.write(chunk)
                    digest.update(chunk)

            if aborted:
                target.unlink(missing_ok=True)
                break

            budget.file_count += 1
            extracted.append(
                {
                    "abs_path": target,
                    "size": file_bytes,
                    "sha256": digest.hexdigest(),
                }
            )
            if target.suffix.lower() == ".zip":
                nested_zips.append(target)

    for nested in nested_zips:
        if budget.limit_exceeded is not None:
            break
        nested_dir = nested.parent / f"{nested.stem}_extracted"
        extracted.extend(
            safe_extract_zip(nested, nested_dir, limits, budget, depth=depth + 1)
        )

    return extracted


def _read_bounded_text(path: Path, max_bytes: int) -> str:
    """Read at most *max_bytes* of UTF-8 text without following symlinks."""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as fh:
        data = fh.read(max_bytes)
    return data.decode("utf-8", errors="replace")


def _is_container_signature_at_zero(sig: dict[str, Any]) -> bool:
    """Return True if *sig* is the uploaded image's own container header at offset 0."""
    if sig.get("offset") != 0:
        return False
    sig_lower = str(sig.get("signature", "")).strip().lower()
    return any(sig_lower.startswith(prefix) for prefix in _CONTAINER_SIGNATURE_PREFIXES)


def _purge_staging_files(stage_dir: Path) -> None:
    """Best-effort unlink of regular files in *stage_dir* when a live limit trips."""
    for dirpath, dirnames, filenames in os.walk(stage_dir, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [d for d in dirnames if not (current / d).is_symlink()]
        for fname in filenames:
            fpath = current / fname
            try:
                if not fpath.is_symlink():
                    fpath.unlink(missing_ok=True)
            except OSError:
                pass


def _watch_staging_budget(
    stage_dir: Path,
    budget: _ExtractionBudget,
    stop_event: threading.Event,
    cancel_event: threading.Event,
    *,
    max_staging_bytes: int,
    max_staging_files: int,
) -> None:
    """Monitor *stage_dir* via ``os.scandir`` and terminate the writer on limit breach."""
    max_entries = budget.limits.max_traversal_entries
    while not stop_event.is_set():
        staged_bytes = 0
        staged_files = 0
        entries = 0
        breach_reason: str | None = None
        stack: list[Path] = [stage_dir]

        while stack and breach_reason is None:
            current = stack.pop()
            try:
                it = os.scandir(current)
            except OSError:
                continue
            with it:
                for entry in it:
                    entries += 1
                    if entries > max_entries:
                        breach_reason = (
                            f"Maximum staging traversal entries ({max_entries}) exceeded"
                        )
                        break
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                            continue
                        if entry.is_file(follow_symlinks=False):
                            st = entry.stat(follow_symlinks=False)
                            staged_files += 1
                            staged_bytes += st.st_size
                            if st.st_size > budget.limits.max_individual_file_size:
                                breach_reason = (
                                    f"Individual file size limit ({budget.limits.max_individual_file_size} bytes) exceeded during tool write"
                                )
                                break
                            if staged_files > max_staging_files:
                                breach_reason = (
                                    f"Maximum extracted file count ({budget.limits.max_file_count}) exceeded during tool write"
                                )
                                break
                            if staged_bytes > max_staging_bytes:
                                breach_reason = (
                                    f"Maximum total extracted bytes ({budget.limits.max_total_bytes}) exceeded during tool write"
                                )
                                break
                    except OSError:
                        continue

        if breach_reason is not None:
            if budget.limit_exceeded is None:
                budget.limit_exceeded = breach_reason
            # Only request process-group termination here; staging files are purged
            # in _run_safe_tool() strictly AFTER run_tool() returns and confirms exit.
            cancel_event.set()
            return

        stop_event.wait(_STAGING_POLL_INTERVAL_SECONDS)


def _ingest_staged_files(
    stage_root: Path,
    dest_dir: Path,
    *,
    tool_name: str,
    result_dir: Path,
    limits: CarvingLimits,
    budget: _ExtractionBudget,
    seen_hashes: dict[str, dict[str, Any]],
    orig_sha256: str,
    orig_size: int,
    skip_filenames: frozenset[str] = frozenset(),
    audit_offsets: dict[str, int] | None = None,
) -> tuple[int, int]:
    """Incrementally walk *stage_root*, validate, deduplicate, and enforce budgets."""
    accepted_count = 0
    ignored_self_matches = 0
    traversed_entries = 0
    dest_dir.mkdir(parents=True, exist_ok=True)

    for dirpath, dirnames, filenames in os.walk(stage_root, followlinks=False):
        if budget.limit_exceeded is not None:
            break
        current = Path(dirpath)
        # Prune symlinked directories without descending into them.
        safe_dirs: list[str] = []
        for dname in sorted(dirnames):
            traversed_entries += 1
            if traversed_entries > limits.max_traversal_entries:
                budget.limit_exceeded = (
                    f"Maximum staging traversal entries ({limits.max_traversal_entries}) exceeded"
                )
                break
            dpath = current / dname
            if dpath.is_symlink():
                budget.rejected_paths.append(str(dpath))
            else:
                safe_dirs.append(dname)
        dirnames[:] = safe_dirs
        if budget.limit_exceeded is not None:
            break

        for fname in sorted(filenames):
            if budget.limit_exceeded is not None:
                break
            traversed_entries += 1
            if traversed_entries > limits.max_traversal_entries:
                budget.limit_exceeded = (
                    f"Maximum staging traversal entries ({limits.max_traversal_entries}) exceeded"
                )
                break
            if fname in skip_filenames:
                continue

            src_path = current / fname
            if not _is_contained_regular_file(src_path, stage_root):
                budget.rejected_paths.append(str(src_path))
                continue

            rel_from_stage = src_path.relative_to(stage_root)
            target = _is_safe_member_path(rel_from_stage.as_posix(), dest_dir)
            if target is None:
                budget.rejected_paths.append(str(src_path))
                continue

            try:
                src_sha256, src_size = _stream_sha256_and_size(src_path)
            except OSError:
                budget.rejected_paths.append(str(src_path))
                continue

            # Ignore Foremost/Binwalk trivial self-match of the original uploaded file.
            if src_sha256 == orig_sha256 and src_size == orig_size:
                ignored_self_matches += 1
                continue
            if (
                audit_offsets is not None
                and audit_offsets.get(src_path.name) == 0
                and src_size == orig_size
                and src_sha256 == orig_sha256
            ):
                ignored_self_matches += 1
                continue

            # Deduplicate before copying to avoid redundant disk writes and double-counting budget.
            if src_sha256 in seen_hashes:
                existing = seen_hashes[src_sha256]
                if tool_name not in existing["tools"]:
                    existing["tools"].append(tool_name)
                continue

            # Move atomically on the same filesystem after single-pass hashing and budget check
            # to avoid a redundant second read/write pass; fall back to streaming copy on EXDEV.
            if not budget.can_start_file():
                break
            if not budget.reserve_bytes(src_size, src_size):
                break
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.replace(src_path, target)
                budget.file_count += 1
                copied_sha256, copied_size = src_sha256, src_size
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    budget.total_bytes -= src_size
                    budget.rejected_paths.append(str(src_path))
                    continue
                budget.total_bytes -= src_size
                copied = _stream_copy_with_budget(src_path, target, budget)
                if copied is None:
                    break
                copied_sha256, copied_size = copied
            rel_result_path = target.relative_to(result_dir).as_posix()
            seen_hashes[copied_sha256] = {
                "tool": tool_name,
                "tools": [tool_name],
                "path": rel_result_path,
                "size": copied_size,
                "sha256": copied_sha256,
            }
            accepted_count += 1

            # If a carved file is a ZIP archive, inspect/extract its contents safely too.
            if target.suffix.lower() == ".zip" and budget.limit_exceeded is None:
                zip_out_dir = target.parent / f"{target.stem}_contents"
                try:
                    nested = safe_extract_zip(target, zip_out_dir, limits, budget, depth=1)
                except (zipfile.BadZipFile, OSError):
                    nested = []
                for item in nested:
                    item_path = Path(item["abs_path"])
                    item_sha = item["sha256"]
                    if item_sha in seen_hashes:
                        existing = seen_hashes[item_sha]
                        if tool_name not in existing["tools"]:
                            existing["tools"].append(tool_name)
                        item_path.unlink(missing_ok=True)
                        continue
                    item_rel = item_path.relative_to(result_dir).as_posix()
                    seen_hashes[item_sha] = {
                        "tool": tool_name,
                        "tools": [tool_name],
                        "path": item_rel,
                        "size": item["size"],
                        "sha256": item_sha,
                    }
                    accepted_count += 1

    return accepted_count, ignored_self_matches


@register_analyzer
class CarvingAnalyzer(BaseAnalyzer):
    """Carve hidden files and embedded archives using Binwalk and Foremost."""

    name = "carving"
    label = "Binwalk + Foremost Carving"
    supported_mimes = frozenset({"image/*"})
    timeout = 60.0

    def __init__(self, limits: CarvingLimits | None = None) -> None:
        self.limits = limits or CarvingLimits()

    def _run_safe_tool(
        self,
        argv: list[str],
        *,
        cwd: Path,
        timeout: float,
        stage_dir: Path | None = None,
        budget: _ExtractionBudget | None = None,
        orig_size: int = 0,
    ) -> tuple[RunResult | None, str | None]:
        stop_event = threading.Event()
        cancel_event = threading.Event()
        watcher: threading.Thread | None = None
        if stage_dir is not None and budget is not None:
            remaining_bytes = max(
                0,
                (budget.limits.max_total_bytes - budget.total_bytes) + orig_size,
            )
            remaining_files = max(
                1,
                (budget.limits.max_file_count - budget.file_count) + 1,
            )
            watcher = threading.Thread(
                target=_watch_staging_budget,
                args=(stage_dir, budget, stop_event, cancel_event),
                kwargs={
                    "max_staging_bytes": remaining_bytes,
                    "max_staging_files": remaining_files,
                },
                daemon=True,
            )
            watcher.start()
        try:
            kwargs: dict[str, Any] = {"cwd": cwd, "timeout": timeout}
            sig_params = inspect.signature(run_tool).parameters
            if "cancel_event" in sig_params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values()
            ):
                kwargs["cancel_event"] = cancel_event
            proc = run_tool(argv, **kwargs)
            return proc, None
        except FileNotFoundError:
            return None, f"{argv[0]} binary is not installed"
        except OSError as exc:
            return None, f"{argv[0]} failed to start: {type(exc).__name__}"
        finally:
            stop_event.set()
            if watcher is not None:
                watcher.join(timeout=1.0)
            if (
                stage_dir is not None
                and budget is not None
                and budget.limit_exceeded is not None
            ):
                # Purge strictly after run_tool() returns (process-group exit confirmed).
                _purge_staging_files(stage_dir)

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        try:
            orig_st = ctx.file_path.lstat()
        except OSError:
            return AnalyzerResult(status="error", summary="Unable to inspect uploaded file")
        if not stat.S_ISREG(orig_st.st_mode):
            return AnalyzerResult(status="error", summary="Uploaded path is not a regular file")

        try:
            orig_sha256, orig_size = _stream_sha256_and_size(ctx.file_path)
        except OSError:
            return AnalyzerResult(status="error", summary="Unable to read uploaded file")

        ctx.result_dir.mkdir(parents=True, exist_ok=True)
        out_root = ctx.result_dir / self.name
        budget = _ExtractionBudget(limits=self.limits)

        per_step_timeout = max(1.0, self.timeout / 3.0)
        signatures: list[dict[str, Any]] = []
        binwalk_meta: dict[str, Any] = {
            "status": "error",
            "signature_count": 0,
            "signatures": [],
            "returncode": None,
            "timed_out": False,
            "truncated": False,
            "error": None,
        }
        foremost_meta: dict[str, Any] = {
            "status": "error",
            "audit_entries": [],
            "carved_count": 0,
            "ignored_self_matches": 0,
            "returncode": None,
            "timed_out": False,
            "truncated": False,
            "error": None,
        }
        seen_hashes: dict[str, dict[str, Any]] = {}

        with tempfile.TemporaryDirectory(
            prefix="carving-stage-", dir=ctx.result_dir
        ) as stage_tmp:
            stage_root = Path(stage_tmp)
            bw_stage = stage_root / "binwalk"
            fm_stage = stage_root / "foremost"
            bw_stage.mkdir(parents=True, exist_ok=True)
            fm_stage.mkdir(parents=True, exist_ok=True)

            # 1. Binwalk signature scan + bounded extraction
            bw_scan, bw_scan_err = self._run_safe_tool(
                ["binwalk", str(ctx.file_path)],
                cwd=bw_stage,
                timeout=per_step_timeout,
            )
            if bw_scan_err is not None:
                binwalk_meta["error"] = bw_scan_err
            elif bw_scan is not None:
                binwalk_meta["returncode"] = bw_scan.returncode
                binwalk_meta["timed_out"] = bw_scan.timed_out
                binwalk_meta["truncated"] = bw_scan.truncated
                if bw_scan.timed_out:
                    binwalk_meta["status"] = "timeout"
                    binwalk_meta["error"] = "Binwalk signature scan timed out"
                elif bw_scan.returncode != 0:
                    binwalk_meta["status"] = "error"
                    binwalk_meta["error"] = f"Binwalk exited with code {bw_scan.returncode}"
                else:
                    signatures = parse_binwalk_output(bw_scan.stdout)
                    binwalk_meta["status"] = "ok"
                    binwalk_meta["signature_count"] = len(signatures)
                    binwalk_meta["signatures"] = signatures[:_MAX_SIGNATURES_IN_META]

                    if signatures:
                        bw_ext_argv = [
                            "binwalk",
                            "-e",
                            "-M",
                            f"--depth={self.limits.max_recursion_depth}",
                        ]
                        if getattr(os, "geteuid", lambda: -1)() == 0:
                            import pwd

                            pw_entry = pwd.getpwnam("nobody")
                            # Restrict stage_root to traverse-only and bw_stage to 0700
                            # owned by the unprivileged account so extractors never run as root.
                            os.chmod(stage_root, 0o711)
                            os.chown(bw_stage, pw_entry.pw_uid, pw_entry.pw_gid)
                            os.chmod(bw_stage, 0o700)
                            bw_ext_argv.append(f"--run-as={pw_entry.pw_name}")
                        bw_ext_argv.extend(["-C", str(bw_stage), str(ctx.file_path)])
                        bw_ext, bw_ext_err = self._run_safe_tool(
                            bw_ext_argv,
                            cwd=bw_stage,
                            timeout=per_step_timeout,
                            stage_dir=bw_stage,
                            budget=budget,
                            orig_size=orig_size,
                        )
                        if bw_ext_err is not None:
                            binwalk_meta["status"] = "error"
                            binwalk_meta["error"] = bw_ext_err
                        elif bw_ext is not None and bw_ext.timed_out:
                            binwalk_meta["status"] = "timeout"
                            binwalk_meta["timed_out"] = True
                            binwalk_meta["error"] = "Binwalk extraction timed out"
                        elif bw_ext is not None and bw_ext.returncode != 0:
                            binwalk_meta["status"] = "error"
                            binwalk_meta["returncode"] = bw_ext.returncode
                            binwalk_meta["error"] = f"Binwalk extraction exited with code {bw_ext.returncode}"

                        _, bw_ignored = _ingest_staged_files(
                            bw_stage,
                            out_root / "binwalk",
                            tool_name="binwalk",
                            result_dir=ctx.result_dir,
                            limits=self.limits,
                            budget=budget,
                            seen_hashes=seen_hashes,
                            orig_sha256=orig_sha256,
                            orig_size=orig_size,
                        )
                        binwalk_meta["ignored_self_matches"] = bw_ignored

            # 2. Foremost carving (skip if live staging budget already tripped)
            # Pass a non-existent child directory (fm_out) because Foremost 1.5.7
            # exits with code 1 if the -o target directory already exists.
            fm_out = fm_stage / "out"
            fm_proc: RunResult | None = None
            fm_err: str | None = None
            if budget.limit_exceeded is None:
                fm_proc, fm_err = self._run_safe_tool(
                    ["foremost", "-i", str(ctx.file_path), "-o", str(fm_out), "-q"],
                    cwd=fm_stage,
                    timeout=per_step_timeout,
                    stage_dir=fm_stage,
                    budget=budget,
                    orig_size=orig_size,
                )
            if fm_err is not None:
                foremost_meta["error"] = fm_err
            elif fm_proc is not None:
                foremost_meta["returncode"] = fm_proc.returncode
                foremost_meta["timed_out"] = fm_proc.timed_out
                foremost_meta["truncated"] = fm_proc.truncated
                if fm_proc.timed_out:
                    foremost_meta["status"] = "timeout"
                    foremost_meta["error"] = "Foremost timed out"
                elif fm_proc.returncode != 0:
                    foremost_meta["status"] = "error"
                    foremost_meta["error"] = f"Foremost exited with code {fm_proc.returncode}"
                else:
                    fm_ingest_root = fm_out if fm_out.is_dir() else fm_stage
                    audit_path = fm_ingest_root / "audit.txt"
                    audit_entries: list[dict[str, Any]] = []
                    if _is_contained_regular_file(audit_path, fm_ingest_root):
                        try:
                            audit_entries = parse_foremost_audit(
                                _read_bounded_text(audit_path, _MAX_AUDIT_READ_BYTES)
                            )
                        except OSError:
                            audit_entries = []
                    foremost_meta["audit_entries"] = audit_entries
                    audit_offsets = {e["filename"]: e["offset"] for e in audit_entries}

                    fm_count, fm_ignored = _ingest_staged_files(
                        fm_ingest_root,
                        out_root / "foremost",
                        tool_name="foremost",
                        result_dir=ctx.result_dir,
                        limits=self.limits,
                        budget=budget,
                        seen_hashes=seen_hashes,
                        orig_sha256=orig_sha256,
                        orig_size=orig_size,
                        skip_filenames=frozenset({"audit.txt"}),
                        audit_offsets=audit_offsets,
                    )
                    foremost_meta["status"] = "ok"
                    foremost_meta["carved_count"] = fm_count
                    foremost_meta["ignored_self_matches"] = fm_ignored

        merged_files = sorted(
            seen_hashes.values(), key=lambda item: (item["tool"], item["path"])
        )
        rel_files = [item["path"] for item in merged_files]
        output_text = format_binwalk_table(signatures)

        meta: dict[str, Any] = {
            "binwalk": binwalk_meta,
            "foremost": foremost_meta,
            "extracted_files": merged_files,
            "limits": self.limits.to_dict(),
            "resource_usage": {
                "total_extracted_bytes": budget.total_bytes,
                "extracted_file_count": budget.file_count,
                "limit_exceeded": budget.limit_exceeded,
                "rejected_paths_count": len(budget.rejected_paths),
                "rejected_paths": [
                    Path(p).name for p in budget.rejected_paths[:_MAX_REJECTED_PATHS_IN_META]
                ],
            },
        }

        if budget.limit_exceeded is not None:
            return AnalyzerResult(
                status="error",
                summary=f"Carving aborted: {budget.limit_exceeded}"[:500],
                output=output_text,
                files=rel_files,
                meta=meta,
            )

        if (
            binwalk_meta["status"] == "timeout"
            and foremost_meta["status"] in ("timeout", "error")
        ) or (
            foremost_meta["status"] == "timeout"
            and binwalk_meta["status"] in ("timeout", "error")
        ):
            return AnalyzerResult(
                status="timeout",
                summary="Binwalk/Foremost carving timed out",
                output=output_text,
                files=rel_files,
                meta=meta,
            )

        if binwalk_meta["status"] == "error" and foremost_meta["status"] == "error":
            return AnalyzerResult(
                status="error",
                summary="Both Binwalk and Foremost failed to execute",
                output=output_text,
                files=rel_files,
                meta=meta,
            )

        finding_signatures = [
            sig for sig in signatures if not _is_container_signature_at_zero(sig)
        ]

        if merged_files or finding_signatures:
            return AnalyzerResult(
                status="found",
                summary=(
                    f"Detected {len(finding_signatures)} embedded signature(s) and carved "
                    f"{len(merged_files)} unique file(s)"
                ),
                output=output_text,
                files=rel_files,
                meta=meta,
            )

        if binwalk_meta["status"] == "timeout" or foremost_meta["status"] == "timeout":
            return AnalyzerResult(
                status="timeout",
                summary="Carving tool timed out with no findings",
                output=output_text,
                files=rel_files,
                meta=meta,
            )

        return AnalyzerResult(
            status="nothing",
            summary="No embedded signatures or carved files detected",
            output=output_text,
            files=[],
            meta=meta,
        )
