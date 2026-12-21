"""Example analyzer that reports the uploaded file size."""

from app.analyzers.base import (
    AnalyzerContext,
    AnalyzerResult,
    BaseAnalyzer,
)


class FileSizeAnalyzer(BaseAnalyzer):
    """Report the size of a supported image in bytes."""

    name = "file_size"
    label = "File Size"
    supported_mimes = (
        "image/png",
        "image/jpeg",
        "image/bmp",
        "image/gif",
        "image/webp",
        "image/tiff",
    )

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        try:
            size = ctx.file_path.stat().st_size
        except OSError:
            return AnalyzerResult(
                status="error",
                summary="Unable to read file size",
            )

        return AnalyzerResult(
            status="found",
            summary=f"File size: {size} bytes",
            output=f"{size} bytes",
            meta={"size_bytes": size},
        )
