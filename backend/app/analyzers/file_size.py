"""Example analyzer plugin that reports the uploaded file's size."""

from __future__ import annotations

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.registry import register_analyzer

_SIZE_UNITS: tuple[str, ...] = ("B", "KiB", "MiB", "GiB", "TiB")


def format_file_size(size_bytes: int) -> str:
    """Return a human-readable size string using binary (1024-based) units."""
    if size_bytes < 1024:
        return f"{size_bytes} B"

    value = float(size_bytes)
    for unit in _SIZE_UNITS[1:]:
        value /= 1024.0
        if value < 1024.0 or unit == _SIZE_UNITS[-1]:
            return f"{value:.2f} {unit}"

    return f"{size_bytes} B"


@register_analyzer
class FileSizeAnalyzer(BaseAnalyzer):
    """Report raw and human-readable file size for any file."""

    name = "file_size"
    label = "File Size"
    supported_mimes = ("*/*",)
    needs_password = False
    deep_only = False
    timeout = 5.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        try:
            stat_result = ctx.file_path.stat()
        except FileNotFoundError:
            return AnalyzerResult(
                status="error",
                summary=f"File not found: {ctx.file_path.name}",
                meta={"error": "file_not_found"},
            )
        except OSError as exc:
            return AnalyzerResult(
                status="error",
                summary=f"Unable to read file size: {exc}",
                meta={"error": type(exc).__name__},
            )

        if not ctx.file_path.is_file():
            return AnalyzerResult(
                status="error",
                summary=f"Target is not a regular file: {ctx.file_path.name}",
                meta={"error": "not_a_file"},
            )

        size_bytes = stat_result.st_size
        human_size = format_file_size(size_bytes)
        summary = f"File size: {human_size} ({size_bytes} bytes)"

        return AnalyzerResult(
            status="found",
            summary=summary,
            output=summary,
            meta={
                "size_bytes": size_bytes,
                "human_size": human_size,
            },
        )
