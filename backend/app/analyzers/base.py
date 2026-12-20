"""The input, output and execution contract shared by analyzers."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Literal

AnalyzerStatus = Literal["found", "nothing", "error", "timeout", "skipped"]


@dataclass(frozen=True, slots=True)
class AnalyzerContext:
    image_path: Path
    mime: str
    result_dir: Path
    deep: bool = False
    password: str | None = field(default=None, repr=False)


@dataclass(slots=True)
class AnalyzerResult:
    status: AnalyzerStatus
    summary: str
    output: str = ""
    files: list[str] = field(default_factory=list)
    meta: dict[str, object] = field(default_factory=dict)


class BaseAnalyzer(ABC):
    name: ClassVar[str]
    label: ClassVar[str]
    supported_mimes: ClassVar[frozenset[str]]
    needs_password: ClassVar[bool] = False
    deep_only: ClassVar[bool] = False
    timeout: ClassVar[float] = 5.0

    def skip_reason(self, ctx: AnalyzerContext) -> str | None:
        """Return a safe explanation if the worker should skip this analyzer."""
        if ctx.mime not in self.supported_mimes:
            return "Unsupported image type."
        if self.deep_only and not ctx.deep:
            return "Requires deep analysis."
        if self.needs_password and not ctx.password:
            return "Requires a passphrase."
        return None

    @abstractmethod
    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        """Analyze an eligible image. The worker owns timeouts and persistence."""
