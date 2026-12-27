"""Scan signatures and safely recover carved files without executing their contents.

Binwalk is used in scan-only mode. Foremost is first run in audit-only mode to
bound the number of raw slices it may write, then with a per-file OS limit.
ZIP members are never extracted by either external tool or by extractall().
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import stat
import struct
import tempfile
import zipfile
import zlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.registry import register_analyzer
from app.utils.runner import run_tool

_MAX_INPUT = 20 * 1024 * 1024
_MAX_TOTAL = 32 * 1024 * 1024
_MAX_FILE = 16 * 1024 * 1024
_MAX_FILES = 100
_MAX_DEPTH = 3
_MAX_CANDIDATES = 100
_AUDIT_LIMIT = 256 * 1024
_MAX_CENTRAL_DIRECTORY = 256 * 1024
_CHUNK = 64 * 1024
_SIGNATURE = re.compile(r"^\s*(\d+)\s+0x([0-9a-fA-F]+)\s+(.+?)\s*$")
_AUDIT_ROW = re.compile(
    r"^\s*\d+:\s+(\S+)\s+\d+(?:\.\d+)?\s*(?:B|KB|MB|GB|TB)\s+(\d+)\b",
    re.IGNORECASE,
)
_AUDIT_PREFIX = re.compile(r"^\s*\d+:")
_AUDIT_TOTAL = re.compile(r"^\s*(\d+) FILES? EXTRACTED\s*$", re.IGNORECASE)
_SUFFIX = re.compile(r"\.[a-zA-Z0-9]{1,10}$")
_ZIP_END = b"PK\x05\x06"
_ZIP_START = b"PK\x03\x04"
_ZIP_CENTRAL = b"PK\x01\x02"


class UnsafeCarving(ValueError):
    """An input or tool output violated an extraction safety limit."""


@dataclass
class Budget:
    """Cumulative work budget includes duplicate data and directory entries."""

    byte_limit: int = _MAX_TOTAL
    file_limit: int = _MAX_FILES
    consumed: int = 0
    entries: int = 0

    def entry(self) -> None:
        self.entries += 1
        if self.entries > self.file_limit:
            raise UnsafeCarving("File count limit exceeded")

    def reserve(self, amount: int, written: int) -> None:
        if written + amount > _MAX_FILE or self.consumed + amount > self.byte_limit:
            raise UnsafeCarving("Extraction byte limit exceeded")
        self.consumed += amount


@dataclass
class Artifacts:
    stage: Path
    budget: Budget = field(default_factory=Budget)
    items: list[dict] = field(default_factory=list)
    by_hash: dict[str, dict] = field(default_factory=dict)

    def add(self, stream, name: str, tool: str, *, count: bool = True) -> Path:
        """Write a bounded stream under an internally generated filename."""
        if count:
            self.budget.entry()
        suffix = _SUFFIX.search(name)
        path = self.stage / f"{len(self.items):03d}{suffix.group().lower() if suffix else '.bin'}"
        digest = hashlib.sha256()
        written = 0
        try:
            with path.open("xb") as output:
                while chunk := stream.read(_CHUNK):
                    self.budget.reserve(len(chunk), written)
                    output.write(chunk)
                    digest.update(chunk)
                    written += len(chunk)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        sha = digest.hexdigest()
        if sha in self.by_hash:
            path.unlink()
            old = self.by_hash[sha]
            if tool not in old["tools"]:
                old["tools"].append(tool)
            return self.stage / Path(old["path"]).name
        item = {
            "path": f"carving/{path.name}",
            "name": name[:200],
            "tool": tool,
            "tools": [tool],
            "size": written,
            "sha256": sha,
        }
        self.items.append(item)
        self.by_hash[sha] = item
        return path


def parse_signatures(output: str, input_size: int) -> list[dict]:
    """Recognize actual Binwalk table rows, not banners or diagnostics."""
    rows = []
    for line in output.splitlines():
        match = _SIGNATURE.fullmatch(line)
        if match:
            offset, hexadecimal, description = match.groups()
            number = int(offset)
            if number == int(hexadecimal, 16) and 0 <= number < input_size:
                rows.append({"offset": number, "description": description[:500]})
    return rows


def parse_audit(path: Path, *, preflight: bool = False) -> list[tuple[str, int]]:
    """Read the bounded Foremost audit and fail closed on ambiguous entries."""
    if not path.is_file() or path.is_symlink() or path.stat().st_size > _AUDIT_LIMIT:
        raise UnsafeCarving("Missing or oversized Foremost audit")
    rows = []
    names = set()
    total = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        count_match = _AUDIT_TOTAL.match(line)
        if count_match:
            total = int(count_match.group(1))
        if not _AUDIT_PREFIX.match(line):
            continue
        match = _AUDIT_ROW.match(line)
        if not match:
            raise UnsafeCarving("Unrecognized Foremost audit row")
        name, offset = match.groups()
        if not safe_member(name) or "/" in name or "\\" in name:
            raise UnsafeCarving("Unsafe Foremost audit name")
        if not preflight and name in names:
            raise UnsafeCarving("Duplicate Foremost audit name")
        names.add(name)
        rows.append((name, int(offset)))
        if len(rows) > _MAX_FILES:
            raise UnsafeCarving("Foremost audit file count limit exceeded")
    if total is None or total != len(rows):
        raise UnsafeCarving("Incomplete or inconsistent Foremost audit")
    return rows


def safe_member(name: str) -> bool:
    """Deny absolute, drive-relative, traversal and ambiguous archive paths."""
    if not name or "\x00" in name or "\\" in name or len(name) > 1024:
        return False
    path = PurePosixPath(name)
    return (
        not path.is_absolute()
        and not PureWindowsPath(name).drive
        and bool(path.parts)
        and all(
            part not in ("", ".", "..") and ":" not in part
            for part in name.rstrip("/").split("/")
        )
    )


def zip_ranges(data: bytes):
    """Locate complete ordinary ZIP archives, even with an image prefix.

    The EOCD central-directory fields identify exact slices, avoiding duplicate
    local-header signatures and unrelated data after the archive. ZIP64 and
    multi-volume archives are outside the bounded local extraction contract.
    """
    cursor = 0
    seen = set()
    attempts = 0
    while (end := data.find(_ZIP_END, cursor)) != -1:
        cursor = end + len(_ZIP_END)
        attempts += 1
        if attempts > _MAX_CANDIDATES:
            raise UnsafeCarving("Too many possible ZIP end records")
        if end + 22 > len(data):
            continue
        disk, central_disk, disk_entries, entries, size, offset, comment = struct.unpack_from(
            "<4H2IH", data, end + 4
        )
        finish = end + 22 + comment
        start = end - size - offset
        if disk or central_disk or disk_entries != entries or finish > len(data) or start < 0:
            continue
        if entries == 0:
            continue
        if data[start:start + 4] != _ZIP_START:
            continue
        if data[end - size:end - size + 4] != _ZIP_CENTRAL:
            continue
        if (start, finish) not in seen:
            seen.add((start, finish))
            yield start, finish


def check_zip_directory(source: Path, budget: Budget) -> None:
    """Reject excessive central directories before ZipFile allocates member objects."""
    with source.open("rb") as stream:
        stream.seek(max(0, source.stat().st_size - 65_557))
        tail = stream.read(65_557)
    end = tail.rfind(_ZIP_END)
    if end < 0 or end + 22 > len(tail):
        raise UnsafeCarving("Missing ZIP end record")
    disk, central_disk, disk_entries, entries, size, offset, _ = struct.unpack_from(
        "<4H2IH", tail, end + 4
    )
    if disk or central_disk or disk_entries != entries or offset == 0xFFFFFFFF:
        raise UnsafeCarving("Multi-volume or ZIP64 archives are unsupported")
    if entries + budget.entries > budget.file_limit or size > _MAX_CENTRAL_DIRECTORY:
        raise UnsafeCarving("ZIP central directory exceeds metadata limits")


def validate_members(archive: zipfile.ZipFile, budget: Budget) -> list[zipfile.ZipInfo]:
    """Validate every member before writing anything, including symlinks."""
    infos = archive.infolist()
    if len(infos) + budget.entries > budget.file_limit:
        raise UnsafeCarving("Archive file count limit exceeded")
    seen = set()
    stated_bytes = 0
    for info in infos:
        name = info.orig_filename
        normalized = name.rstrip("/")
        mode = stat.S_IFMT(info.external_attr >> 16)
        if not safe_member(name) or normalized in seen:
            raise UnsafeCarving("Unsafe or duplicate ZIP member path")
        if mode not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise UnsafeCarving("ZIP links and special files are not allowed")
        if (mode == stat.S_IFDIR and not info.is_dir()) or (
            mode == stat.S_IFREG and info.is_dir()
        ):
            raise UnsafeCarving("ZIP member type mismatch")
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise UnsafeCarving("Unsupported ZIP compression method")
        if info.flag_bits & 1:
            raise UnsafeCarving("Encrypted ZIP members are unsupported")
        if info.file_size > _MAX_FILE:
            raise UnsafeCarving("ZIP member exceeds byte limit")
        stated_bytes += info.file_size
        if stated_bytes + budget.consumed > budget.byte_limit:
            raise UnsafeCarving("ZIP expanded size exceeds byte limit")
        seen.add(normalized)
    return infos


def extract_zip(source: Path, artifacts: Artifacts, depth: int = 1) -> None:
    """Stream ZIP contents with a shared byte, count and recursion budget."""
    if depth > _MAX_DEPTH:
        raise UnsafeCarving("ZIP nesting depth limit exceeded")
    check_zip_directory(source, artifacts.budget)
    with zipfile.ZipFile(source) as archive:
        members = validate_members(archive, artifacts.budget)
        for info in members:
            artifacts.budget.entry()
            if info.is_dir():
                continue
            with archive.open(info) as stream:
                path = artifacts.add(stream, info.filename, "zipfile", count=False)
            # ZIPs nested in ZIPs are analyzed, never blindly expanded.
            if zipfile.is_zipfile(path):
                extract_zip(path, artifacts, depth + 1)


def inspect_foremost(directory: Path, expected: dict[str, int]) -> list[tuple[Path, int]]:
    """Only collect regular, single-link files matching the audit manifest."""
    if directory.is_symlink():
        raise UnsafeCarving("Foremost output directory is a link")
    found = []
    names = set()
    directory_count = 0
    total = 0
    for root, dirs, files in os.walk(directory, followlinks=False):
        for dirname in dirs:
            directory_count += 1
            candidate = Path(root) / dirname
            if directory_count > _MAX_FILES or not stat.S_ISDIR(candidate.lstat().st_mode):
                raise UnsafeCarving("Unsafe Foremost output directory")
        for filename in files:
            path = Path(root) / filename
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise UnsafeCarving("Unsafe Foremost output file")
            if not path.resolve().is_relative_to(directory.resolve()):
                raise UnsafeCarving("Foremost output escaped staging directory")
            if path == directory / "audit.txt":
                continue
            if filename not in expected or filename in names:
                raise UnsafeCarving("Unexpected Foremost output file")
            total += info.st_size
            if total > _MAX_TOTAL or info.st_size > _MAX_FILE:
                raise UnsafeCarving("Foremost output byte limit exceeded")
            names.add(filename)
            found.append((path, expected[filename]))
    if names != set(expected):
        raise UnsafeCarving("Foremost output did not match audit")
    return sorted(found, key=lambda item: (item[1], item[0].name))


def foremost_scan(source: Path, work: Path, timeout: float) -> list[tuple[Path, int]]:
    """Audit first, then carve with OS file-size limits derived from file count.

    Foremost writes raw slices (does not expand ZIP members). Its deterministic
    audit-only pass uses the same input and options as the carving pass.
    """
    audit = work / "foremost-audit"
    carved = work / "foremost"
    args = ["foremost", "-i", str(source), "-q"]
    preflight = run_tool(
        ["prlimit", f"--fsize={_AUDIT_LIMIT}:{_AUDIT_LIMIT}", "--", *args,
         "-o", str(audit), "-w"],
        cwd=work, timeout=timeout,
    )
    check_tool(preflight, "Foremost audit")
    expected = parse_audit(audit / "audit.txt", preflight=True)
    if not expected:
        return []
    # Every predicted slice gets at most its share of the aggregate allowance.
    per_file = min(_MAX_FILE, _MAX_TOTAL // len(expected))
    result = run_tool(
        ["prlimit", f"--fsize={per_file}:{per_file}", "--", *args, "-o", str(carved)],
        cwd=work, timeout=timeout,
    )
    check_tool(result, "Foremost carving")
    actual = parse_audit(carved / "audit.txt")
    # Audit-only names omit zero padding and collision suffixes. Compare
    # source offsets and types, then use the actual names for collection.
    def identity(rows):
        return Counter((offset, Path(name).suffix.lower()) for name, offset in rows)

    if identity(actual) != identity(expected):
        raise UnsafeCarving("Foremost audit changed between passes")
    return inspect_foremost(carved, dict(actual))


def check_tool(result, label: str) -> None:
    if result.timed_out:
        raise TimeoutError(f"{label} timed out")
    if result.returncode != 0 or result.truncated:
        raise UnsafeCarving(f"{label} failed or returned truncated output")


def is_image_self_match(path: Path, offset: int, data: bytes) -> bool:
    """A carved copy of the original image or its image-only prefix is noise."""
    size = path.stat().st_size
    if offset == 0 and 0 < size <= len(data):
        with path.open("rb") as stream:
            for pos in range(0, size, _CHUNK):
                if stream.read(min(_CHUNK, size - pos)) != data[pos:min(pos + _CHUNK, size)]:
                    return False
        return True
    return False


@register_analyzer
class CarvingAnalyzer(BaseAnalyzer):
    name = "carving"
    label = "Binwalk + Foremost"
    supported_mimes = frozenset({"image/*"})
    timeout = 60.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        stage_output = ""
        try:
            info = ctx.file_path.lstat()
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX_INPUT:
                raise UnsafeCarving("Input must be a regular image within the size limit")
            with ctx.file_path.open("rb") as stream:
                data = stream.read(_MAX_INPUT + 1)
            if len(data) > _MAX_INPUT:
                raise UnsafeCarving("Input size limit exceeded")

            ctx.result_dir.mkdir(parents=True, exist_ok=True)
            target = ctx.result_dir / self.name
            if target.exists() or target.is_symlink():
                raise UnsafeCarving("Carving output already exists")
            with tempfile.TemporaryDirectory(prefix=".carving-", dir=ctx.result_dir) as tmp:
                work = Path(tmp).resolve()
                stage = work / "artifacts"
                stage.mkdir()
                # Use an immutable private copy and absolute arguments.
                source = work / "image.bin"
                source.write_bytes(data)
                source.chmod(0o400)
                scan = run_tool(["binwalk", str(source)], cwd=work, timeout=12.0)
                check_tool(scan, "Binwalk")
                signatures = parse_signatures(scan.stdout, len(data))
                stage_output = "DECIMAL      HEXADECIMAL      DESCRIPTION\n"
                stage_output += "\n".join(
                    f"{row['offset']:<12} 0x{row['offset']:08X}       {row['description']}"
                    for row in signatures
                )
                artifacts = Artifacts(stage)
                expanded = set()
                zip_offsets = {
                    row["offset"] for row in signatures if "zip archive" in row["description"].lower()
                }
                for start, end in zip_ranges(data):
                    tool = "binwalk" if start in zip_offsets else "zip-range"
                    path = artifacts.add(io.BytesIO(data[start:end]), f"zip-{start}.zip", tool)
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                    if digest not in expanded:
                        extract_zip(path, artifacts)
                        expanded.add(digest)

                for path, offset in foremost_scan(source, work, 15.0):
                    if is_image_self_match(path, offset, data):
                        continue
                    with path.open("rb") as stream:
                        saved = artifacts.add(stream, path.name, "foremost")
                    if zipfile.is_zipfile(saved):
                        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
                        if digest not in expanded:
                            extract_zip(saved, artifacts)
                            expanded.add(digest)

                # No partial results are visible if anything is rejected.
                if artifacts.items:
                    stage.rename(target)
                return AnalyzerResult(
                    status="found" if artifacts.items else "nothing",
                    summary=f"Recovered {len(artifacts.items)} unique file(s)"
                    if artifacts.items else "No embedded files recovered",
                    output=stage_output,
                    files=[item["path"] for item in artifacts.items],
                    meta={"signatures": signatures, "files": artifacts.items,
                          "processed_bytes": artifacts.budget.consumed},
                )
        except TimeoutError as exc:
            return AnalyzerResult(status="timeout", summary=str(exc), output=stage_output)
        except UnsafeCarving as exc:
            return AnalyzerResult(status="error", summary=str(exc), output=stage_output)
        except (OSError, RuntimeError, ValueError, zipfile.BadZipFile, EOFError, zlib.error):
            return AnalyzerResult(
                status="error", summary="Unable to safely complete file carving",
                output=stage_output,
            )
