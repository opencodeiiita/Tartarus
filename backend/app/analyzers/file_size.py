"""Example analyzer: report the size of the uploaded file."""

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer


class FileSizeAnalyzer(BaseAnalyzer):
    name = "file_size"
    label = "File size"
    supported_mimes = frozenset({"image/*"})

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        size = ctx.path.stat().st_size
        return AnalyzerResult(
            status="found",
            summary=f"File size: {size} bytes.",
            meta={"size_bytes": size},
        )
