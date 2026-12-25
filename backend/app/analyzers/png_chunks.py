"""PNG chunk, CRC-32, and trailing-data inspector using pngcheck and Python parsing."""

from __future__ import annotations

import re
import struct
import zlib
from dataclasses import dataclass
from stat import S_ISREG
from typing import Any

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.registry import register_analyzer
from app.utils.runner import run_tool

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# Critical and registered public chunks from the W3C PNG specification (+ APNG).
STANDARD_PNG_CHUNKS = frozenset(
    {
        "IHDR",
        "PLTE",
        "IDAT",
        "IEND",
        "cHRM",
        "gAMA",
        "iCCP",
        "sBIT",
        "sRGB",
        "cICP",
        "mDCV",
        "cLLI",
        "bKGD",
        "hIST",
        "tRNS",
        "pHYs",
        "sPLT",
        "tIME",
        "iTXt",
        "tEXt",
        "zTXt",
        "eXIf",
        "acTL",
        "fcTL",
        "fdAT",
    }
)

TEXT_CHUNK_TYPES = frozenset({"tEXt", "zTXt", "iTXt"})
_MAX_TEXT_DECOMPRESS_BYTES = 2 * 1024 * 1024
_MAX_TEXT_PREVIEW_CHARS = 500
_MAX_TRAILER_PREVIEW_BYTES = 32

_PNGCHECK_CHUNK_RE = re.compile(
    r"^\s*chunk\s+(?P<type>.{4})\s+at\s+offset\s+(?P<offset>0x[0-9a-fA-F]+),\s+length\s+(?P<length>\d+)",
)
_PNGCHECK_AFTER_IEND_RE = re.compile(
    r"(?:After IEND:\s*(?P<bytes>\d+)\s*bytes|additional data after IEND)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedPng:
    """Structured result of pure-Python PNG chunk inspection."""

    chunks: list[dict[str, Any]]
    text_chunks: list[dict[str, Any]]
    non_standard_chunks: list[str]
    bad_crc_chunks: list[str]
    ihdr_crc_mismatch: bool
    dimensions: dict[str, int] | None
    trailing_bytes: int
    trailing_offset: int | None
    trailing_preview: str | None
    missing_iend: bool
    truncated: bool


def _decompress_bounded(raw: bytes) -> str:
    """Decompress a zlib stream with an upper bound to avoid zip bombs."""
    if len(raw) == 0:
        return ""
    decompressor = zlib.decompressobj()
    out = decompressor.decompress(raw, _MAX_TEXT_DECOMPRESS_BYTES)
    if decompressor.unconsumed_tail:
        text = out.decode("utf-8", errors="replace")
        return f"{text[:_MAX_TEXT_PREVIEW_CHARS]}... [truncated]"
    return out.decode("utf-8", errors="replace")


def _decode_text_chunk(chunk_type: str, chunk_data: bytes, index: int) -> dict[str, Any] | None:
    """Decode a PNG tEXt, zTXt, or iTXt payload into keyword and text fields."""
    if chunk_type == "tEXt":
        keyword_raw, sep, value_raw = chunk_data.partition(b"\x00")
        if not sep:
            return None
        keyword = keyword_raw.decode("latin-1", errors="replace")
        text = value_raw.decode("latin-1", errors="replace")
        return {
            "index": index,
            "type": chunk_type,
            "keyword": keyword,
            "text": text[:_MAX_TEXT_PREVIEW_CHARS],
            "compressed": False,
        }

    if chunk_type == "zTXt":
        keyword_raw, sep, rest = chunk_data.partition(b"\x00")
        if not sep or len(rest) < 1:
            return None
        keyword = keyword_raw.decode("latin-1", errors="replace")
        comp_method = rest[0]
        if comp_method != 0:
            text = f"[unsupported compression method {comp_method}]"
        else:
            try:
                text = _decompress_bounded(rest[1:])
            except zlib.error:
                text = "[corrupt compressed zTXt payload]"
        return {
            "index": index,
            "type": chunk_type,
            "keyword": keyword,
            "text": text[:_MAX_TEXT_PREVIEW_CHARS],
            "compressed": True,
        }

    if chunk_type == "iTXt":
        keyword_raw, sep, rest = chunk_data.partition(b"\x00")
        if not sep or len(rest) < 2:
            return None
        keyword = keyword_raw.decode("utf-8", errors="replace")
        comp_flag = rest[0]
        comp_method = rest[1]
        after_flags = rest[2:]
        _, sep1, after_lang = after_flags.partition(b"\x00")
        if not sep1:
            return None
        _, sep2, text_raw = after_lang.partition(b"\x00")
        if not sep2:
            return None
        if comp_flag == 1:
            if comp_method != 0:
                text = f"[unsupported compression method {comp_method}]"
            else:
                try:
                    text = _decompress_bounded(text_raw)
                except zlib.error:
                    text = "[corrupt compressed iTXt payload]"
        else:
            text = text_raw.decode("utf-8", errors="replace")
        return {
            "index": index,
            "type": chunk_type,
            "keyword": keyword,
            "text": text[:_MAX_TEXT_PREVIEW_CHARS],
            "compressed": comp_flag == 1,
        }

    return None


def _format_trailer_preview(trailing: bytes) -> str:
    """Format a compact hex + ASCII preview of bytes found after IEND."""
    sample = trailing[:_MAX_TRAILER_PREVIEW_BYTES]
    hex_part = sample.hex(" ")
    ascii_part = "".join(chr(b) if 32 <= b < 127 else "." for b in sample)
    return f"{hex_part} | {ascii_part}"


def parse_png_chunks(data: bytes) -> ParsedPng:
    """Parse every PNG chunk in *data*, checking CRC-32 values and trailing bytes."""
    if len(data) < len(PNG_SIGNATURE) or data[: len(PNG_SIGNATURE)] != PNG_SIGNATURE:
        raise ValueError("File does not have a valid PNG signature")

    chunks: list[dict[str, Any]] = []
    text_chunks: list[dict[str, Any]] = []
    non_standard_chunks: list[str] = []
    bad_crc_chunks: list[str] = []
    ihdr_crc_mismatch = False
    dimensions: dict[str, int] | None = None
    trailing_bytes = 0
    trailing_offset: int | None = None
    trailing_preview: str | None = None
    found_iend = False
    truncated = False

    offset = len(PNG_SIGNATURE)
    total_len = len(data)

    while offset < total_len:
        if offset + 12 > total_len:
            truncated = True
            break

        length = struct.unpack(">I", data[offset : offset + 4])[0]
        if offset + 12 + length > total_len:
            truncated = True
            break

        raw_type = data[offset + 4 : offset + 8]
        chunk_type = raw_type.decode("latin-1", errors="replace")
        chunk_data = data[offset + 8 : offset + 8 + length]
        stored_crc = struct.unpack(
            ">I", data[offset + 8 + length : offset + 12 + length]
        )[0]
        expected_crc = zlib.crc32(data[offset + 4 : offset + 8 + length]) & 0xFFFFFFFF
        crc_valid = stored_crc == expected_crc
        standard = chunk_type in STANDARD_PNG_CHUNKS
        index = len(chunks)

        if chunk_type == "IHDR" and length >= 13 and dimensions is None:
            width, height = struct.unpack(">II", chunk_data[:8])
            dimensions = {"width": width, "height": height}
            if not crc_valid:
                ihdr_crc_mismatch = True

        if not crc_valid:
            bad_crc_chunks.append(chunk_type)
        if not standard:
            non_standard_chunks.append(chunk_type)

        chunks.append(
            {
                "index": index,
                "offset": offset,
                "offset_hex": f"0x{offset:08x}",
                "type": chunk_type,
                "length": length,
                "stored_crc": f"0x{stored_crc:08x}",
                "expected_crc": f"0x{expected_crc:08x}",
                "crc_valid": crc_valid,
                "standard": standard,
            }
        )

        if chunk_type in TEXT_CHUNK_TYPES:
            decoded = _decode_text_chunk(chunk_type, chunk_data, index)
            if decoded is not None:
                text_chunks.append(decoded)

        offset += 12 + length
        if chunk_type == "IEND":
            found_iend = True
            trailing_bytes = total_len - offset
            if trailing_bytes > 0:
                trailing_offset = offset
                trailing_preview = _format_trailer_preview(data[offset:])
            break

    return ParsedPng(
        chunks=chunks,
        text_chunks=text_chunks,
        non_standard_chunks=non_standard_chunks,
        bad_crc_chunks=bad_crc_chunks,
        ihdr_crc_mismatch=ihdr_crc_mismatch,
        dimensions=dimensions,
        trailing_bytes=trailing_bytes,
        trailing_offset=trailing_offset,
        trailing_preview=trailing_preview,
        missing_iend=not found_iend,
        truncated=truncated,
    )


def parse_pngcheck_output(
    stdout: str,
    stderr: str,
    returncode: int | None,
    *,
    timed_out: bool = False,
) -> dict[str, Any]:
    """Extract chunks, error notices, and trailing-byte clues from ``pngcheck -v``."""
    combined = "\n".join(part for part in (stdout, stderr) if part).splitlines()
    chunks: list[dict[str, Any]] = []
    errors: list[str] = []
    after_iend_bytes: int | None = None
    summary_line: str | None = None

    for raw_line in combined:
        line = raw_line.strip()
        if not line:
            continue

        chunk_match = _PNGCHECK_CHUNK_RE.match(raw_line)
        if chunk_match:
            chunks.append(
                {
                    "type": chunk_match.group("type"),
                    "offset": chunk_match.group("offset"),
                    "length": int(chunk_match.group("length")),
                }
            )
            continue

        trailer_match = _PNGCHECK_AFTER_IEND_RE.search(line)
        if trailer_match:
            byte_str = trailer_match.group("bytes")
            if byte_str is not None:
                after_iend_bytes = int(byte_str)
            errors.append(line)
            continue

        if line.startswith("File: "):
            continue

        if "No errors detected" in line:
            summary_line = line
            continue

        line_lower = line.lower()
        if (
            "ERROR" in line
            or any(
                token in line_lower
                for token in (
                    "crc error",
                    "errors detected",
                    "error:",
                    "illegal",
                    "invalid",
                    "unrecognized",
                )
            )
        ):
            errors.append(line)
            continue

    return {
        "available": True,
        "returncode": returncode,
        "timed_out": timed_out,
        "chunks": chunks,
        "errors": errors,
        "after_iend_bytes": after_iend_bytes,
        "summary_line": summary_line,
    }


def _build_findings(parsed: ParsedPng, pngcheck_info: dict[str, Any]) -> list[str]:
    """Build concise, human-readable finding labels ordered by severity."""
    findings: list[str] = []
    if parsed.ihdr_crc_mismatch:
        ihdr = next((c for c in parsed.chunks if c["type"] == "IHDR"), None)
        if ihdr is not None:
            findings.append(
                f"IHDR CRC mismatch (stored {ihdr['stored_crc']}, expected {ihdr['expected_crc']})"
            )
        else:
            findings.append("IHDR CRC mismatch")

    other_bad = [c for c in parsed.bad_crc_chunks if c != "IHDR"]
    if other_bad:
        findings.append(f"CRC mismatch in {', '.join(other_bad)}")

    if parsed.non_standard_chunks:
        unique_nonstd = list(dict.fromkeys(parsed.non_standard_chunks))
        findings.append(
            f"{len(parsed.non_standard_chunks)} non-standard chunk(s): {', '.join(unique_nonstd)}"
        )

    if parsed.trailing_bytes > 0:
        findings.append(f"{parsed.trailing_bytes} trailing bytes after IEND")
    elif pngcheck_info.get("after_iend_bytes"):
        findings.append(
            f"{pngcheck_info['after_iend_bytes']} trailing bytes after IEND (pngcheck)"
        )

    if parsed.truncated:
        findings.append("truncated PNG chunk structure")
    elif parsed.missing_iend:
        findings.append("missing IEND chunk")

    if parsed.text_chunks:
        labels = [f"{item['type']}({item['keyword'] or 'empty'})" for item in parsed.text_chunks]
        findings.append(f"{len(parsed.text_chunks)} text chunk(s): {', '.join(labels[:4])}")

    if pngcheck_info.get("errors") and not findings:
        findings.append(f"pngcheck reported: {pngcheck_info['errors'][0]}")

    return findings


def _format_output(
    filename: str,
    parsed: ParsedPng,
    findings: list[str],
    pngcheck_info: dict[str, Any],
) -> str:
    """Format a readable inspection report with chunk table and findings."""
    lines: list[str] = [f"File: {filename}"]
    if parsed.dimensions is not None:
        lines.append(
            f"Dimensions (IHDR): {parsed.dimensions['width']} x {parsed.dimensions['height']}"
        )
    lines.append(f"Chunks parsed: {len(parsed.chunks)}")

    if findings:
        lines.append("")
        lines.append("Findings:")
        for item in findings:
            lines.append(f"  - {item}")
    else:
        lines.append("Findings: None (all chunks standard, CRCs valid, no trailing data)")

    if parsed.text_chunks:
        lines.append("")
        lines.append("Text Chunks:")
        for tc in parsed.text_chunks:
            lines.append(
                f"  - [{tc['index']}] {tc['type']} {tc['keyword']!r}: {tc['text']}"
            )

    if parsed.trailing_bytes > 0 and parsed.trailing_offset is not None:
        lines.append("")
        lines.append(
            f"Trailing Data After IEND: {parsed.trailing_bytes} bytes at offset 0x{parsed.trailing_offset:08x}"
        )
        if parsed.trailing_preview:
            lines.append(f"  Preview: {parsed.trailing_preview}")

    lines.append("")
    lines.append("Chunk Table:")
    lines.append("  #   Offset      Type  Length    Stored CRC   Expected CRC  CRC   Std")
    for c in parsed.chunks:
        crc_flag = "OK" if c["crc_valid"] else "BAD"
        std_flag = "yes" if c["standard"] else "NO"
        lines.append(
            f"  {c['index']:<3d} {c['offset_hex']}  {c['type']:<4s}  {c['length']:>6d}  "
            f"{c['stored_crc']}  {c['expected_crc']}  {crc_flag:<3s}   {std_flag}"
        )

    lines.append("")
    if not pngcheck_info.get("available"):
        lines.append("pngcheck: unavailable on host (Python parser completed inspection)")
    elif pngcheck_info.get("timed_out"):
        lines.append("pngcheck: timed out (Python parser results reported)")
    elif pngcheck_info.get("errors"):
        lines.append("pngcheck diagnostics:")
        for err in pngcheck_info["errors"]:
            lines.append(f"  - {err}")
    else:
        summary_line = pngcheck_info.get("summary_line")
        if summary_line:
            lines.append(f"pngcheck: {summary_line}")
        else:
            lines.append(f"pngcheck: exit code {pngcheck_info.get('returncode')}")

    return "\n".join(lines) + "\n"


@register_analyzer
class PngChunksAnalyzer(BaseAnalyzer):
    """Inspect PNG chunks, CRC-32 checksums, text payloads, and post-IEND data."""

    name = "png_chunks"
    label = "PNG Chunks & CRC"
    supported_mimes = frozenset({"image/png"})
    needs_password = False
    deep_only = False
    timeout = 15.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        try:
            info = ctx.file_path.stat()
        except OSError:
            return AnalyzerResult(
                status="error",
                summary="Unable to inspect uploaded PNG file",
            )

        if not S_ISREG(info.st_mode):
            return AnalyzerResult(
                status="error",
                summary="Uploaded path is not a regular file",
            )

        try:
            data = ctx.file_path.read_bytes()
        except OSError:
            return AnalyzerResult(
                status="error",
                summary="Unable to read uploaded PNG bytes",
            )

        try:
            parsed = parse_png_chunks(data)
        except ValueError as exc:
            return AnalyzerResult(
                status="error",
                summary=str(exc),
            )

        try:
            cli_result = run_tool(
                ["pngcheck", "-v", str(ctx.file_path)],
                timeout=self.timeout,
            )
            pngcheck_info = parse_pngcheck_output(
                cli_result.stdout,
                cli_result.stderr,
                cli_result.returncode,
                timed_out=cli_result.timed_out,
            )
        except OSError as exc:
            pngcheck_info = {
                "available": False,
                "error": type(exc).__name__,
                "returncode": None,
                "timed_out": False,
                "chunks": [],
                "errors": [],
                "after_iend_bytes": None,
                "summary_line": None,
            }

        findings = _build_findings(parsed, pngcheck_info)
        status = "found" if findings else "nothing"

        if findings:
            summary_body = "; ".join(findings)
            summary = f"Detected: {summary_body}"
            if len(summary) > 500:
                summary = summary[:497].rstrip() + "..."
        else:
            summary = (
                f"Valid PNG: {len(parsed.chunks)} standard chunks, all CRCs valid"
            )

        output = _format_output(ctx.file_path.name, parsed, findings, pngcheck_info)
        meta: dict[str, Any] = {
            "chunk_count": len(parsed.chunks),
            "chunks": parsed.chunks,
            "dimensions": parsed.dimensions,
            "ihdr_crc_mismatch": parsed.ihdr_crc_mismatch,
            "bad_crc_chunks": parsed.bad_crc_chunks,
            "non_standard_chunks": parsed.non_standard_chunks,
            "text_chunks": parsed.text_chunks,
            "trailing_bytes": parsed.trailing_bytes,
            "trailing_offset": parsed.trailing_offset,
            "trailing_preview": parsed.trailing_preview,
            "missing_iend": parsed.missing_iend,
            "truncated": parsed.truncated,
            "pngcheck": pngcheck_info,
        }

        return AnalyzerResult(
            status=status,
            summary=summary,
            output=output,
            meta=meta,
        )
