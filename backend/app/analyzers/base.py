"""Shared contracts for Tartarus analyzer plugins."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Literal

from pydantic import BaseModel, Field

AnalyzerStatus = Literal[
    "found",
    "nothing",
    "error",
    "timeout",
    "skipped",
]


@dataclass(frozen=True)
class AnalyzerContext:
    """Information supplied to an analyzer."""

    file_path: Path
    result_dir: Path
    mime: str
    deep: bool = False
    password: str | None = field(default=None, repr=False)


class AnalyzerResult(BaseModel):
    """Standard result returned by every analyzer."""

    status: AnalyzerStatus
    summary: str
    output: str = ""
    files: list[str] = Field(default_factory=list)
    meta: dict[str, object] = Field(default_factory=dict)


class BaseAnalyzer(ABC):
    """Abstract interface implemented by analyzer plugins."""

    name: ClassVar[str]
    label: ClassVar[str]
    supported_mimes: ClassVar[tuple[str, ...]] = ()
    needs_password: ClassVar[bool] = False
    deep_only: ClassVar[bool] = False
    timeout: ClassVar[float] = 30.0

    @abstractmethod
    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        """Analyze a file and return a standardized result."""
        raise NotImplementedError
