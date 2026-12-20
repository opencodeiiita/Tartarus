"""Temporary contract for running the queue before issue #159 is merged."""

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class AnalyzerContext:
    image_path: Path
    mime: str
    result_dir: Path
    deep: bool = False
    password: str | None = field(default=None, repr=False)


@dataclass
class AnalyzerResult:
    status: str
    summary: str
    output: str = ""
    files: list[str] = field(default_factory=list)
    meta: dict[str, object] = field(default_factory=dict)


class FileSizeAnalyzer:
    name = "file_size"
    timeout = 5.0

    def skip_reason(self, context: AnalyzerContext) -> str | None:
        return None

    def run(self, context: AnalyzerContext) -> AnalyzerResult:
        size = context.image_path.stat().st_size
        return AnalyzerResult(
            "found", f"Image size: {size:,} bytes.", meta={"size_bytes": size}
        )


def load_stub() -> tuple[type[AnalyzerContext], tuple[FileSizeAnalyzer, ...]]:
    return AnalyzerContext, (FileSizeAnalyzer(),)
