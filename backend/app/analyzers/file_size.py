"""A minimal analyzer that reads file size without decoding image bytes."""

from .base import AnalyzerContext, AnalyzerResult, BaseAnalyzer


class FileSizeAnalyzer(BaseAnalyzer):
    name = "file_size"
    label = "File size"
    supported_mimes = frozenset(
        {
            "image/png",
            "image/jpeg",
            "image/bmp",
            "image/gif",
            "image/webp",
            "image/tiff",
        }
    )

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        try:
            size = ctx.image_path.stat().st_size
        except OSError:
            return AnalyzerResult(
                status="error", summary="Could not read the image size."
            )
        return AnalyzerResult(
            status="found",
            summary=f"Image size: {size:,} bytes.",
            meta={"size_bytes": size},
        )
