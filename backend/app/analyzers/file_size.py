"""Example analyzer that reports the uploaded file size."""

from stat import S_ISREG

from app.analyzers.base import (
    AnalyzerContext,
    AnalyzerResult,
    BaseAnalyzer,
)


class FileSizeAnalyzer(BaseAnalyzer):
    """Report file size without reading the file contents."""

    name = "file_size"
    label = "File Size"

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        try:
            info = ctx.file_path.stat()

            if not S_ISREG(info.st_mode):
                return AnalyzerResult(
                    status="error",
                    summary="Expected a regular file",
                )

            size = info.st_size

        except OSError:
            return AnalyzerResult(
                status="error",
                summary="Unable to inspect the file",
            )

        return AnalyzerResult(
            status="nothing",
            summary=f"File size: {size} bytes",
            output=f"Size: {size} bytes",
            meta={"size_bytes": size},
        )
