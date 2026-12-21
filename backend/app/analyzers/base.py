"""Shared contracts for Tartarus analyzer plugins."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Literal

AnalyzerStatus = Literal["found", "nothing", "error", "timeout", "skipped"]


@dataclass(frozen=True)
class AnalyzerContext:
    """Input and options provided to an analyzer."""

    file_path: Path
    mime: str
    output_dir: Path
    deep: bool = False
    password: str | None = field(default=None, repr=False)


@dataclass
class AnalyzerResult:
    """Result returned by an analyzer plugin."""

    status: AnalyzerStatus
    summary: str
    output: str = ""
    files: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


class BaseAnalyzer(ABC):
    """Common interface implemented by every analyzer."""

    name: ClassVar[str]
    label: ClassVar[str]
    supported_mimes: ClassVar[tuple[str, ...]]
    needs_password: ClassVar[bool] = False
    deep_only: ClassVar[bool] = False
    timeout: ClassVar[int] = 30

    @abstractmethod
    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        """Analyze a file and return a structured result."""
        raise NotImplementedError
