"""The contract every analyzer follows."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

AnalyzerStatus = Literal["found", "nothing", "error", "timeout", "skipped"]


@dataclass(frozen=True)
class AnalyzerContext:
    """Everything an analyzer is given about one upload."""

    path: Path
    mime: str
    result_dir: Path
    deep: bool = False
    password: str | None = field(default=None, repr=False)


class AnalyzerResult(BaseModel):
    """What every analyzer returns."""

    model_config = ConfigDict(extra="forbid")

    status: AnalyzerStatus
    summary: str = Field(min_length=1, max_length=500)
    output: str = ""
    files: list[str] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class BaseAnalyzer(ABC):
    """Subclass this to add a tool."""

    name: ClassVar[str]
    label: ClassVar[str]
    supported_mimes: ClassVar[frozenset[str]]
    needs_password: ClassVar[bool] = False
    deep_only: ClassVar[bool] = False
    timeout: ClassVar[float] = 30.0  # seconds, enforced by the worker

    def skip_reason(self, ctx: AnalyzerContext) -> str | None:
        """Return why this analyzer should not run, or None if it should."""
        mime_group = ctx.mime.split("/", 1)[0] + "/*"
        if not {ctx.mime, mime_group} & self.supported_mimes:
            return "Unsupported file type."
        if self.deep_only and not ctx.deep:
            return "Only runs in deep analysis."
        if self.needs_password and not ctx.password:
            return "Needs a password."
        return None

    @abstractmethod
    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        """Analyze the file."""
