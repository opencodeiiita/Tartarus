"""Base contract and data structures for Tartarus analyzer plugins."""

from __future__ import annotations

import math
import re
import threading
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

AnalyzerStatus = Literal["found", "nothing", "error", "timeout", "skipped"]
VALID_ANALYZER_STATUSES: tuple[str, ...] = (
    "found",
    "nothing",
    "error",
    "timeout",
    "skipped",
)

_ANALYZER_NAME_RE = re.compile(r"^[a-z0-9_.-]+$")


@dataclass(frozen=True)
class AnalyzerContext:
    """Minimal, safe execution context passed to an analyzer plugin.

    Plugins receive only the file path, detected MIME type, sanitized filename,
    optional plaintext password, analysis mode flag, and optional scratch dir—
    never database handles, configuration secrets, or FastAPI internals.
    """

    file_path: Path
    mime: str
    filename: str = ""
    password: str | None = None
    deep: bool = False
    work_dir: Path | None = None
    cancel_event: threading.Event = field(
        default_factory=threading.Event,
        compare=False,
        repr=False,
    )

    @property
    def is_cancelled(self) -> bool:
        """Return ``True`` when execution has been cooperatively cancelled."""
        return self.cancel_event.is_set()

    def __post_init__(self) -> None:
        if not isinstance(self.file_path, Path):
            object.__setattr__(self, "file_path", Path(self.file_path))
        if self.work_dir is not None and not isinstance(self.work_dir, Path):
            object.__setattr__(self, "work_dir", Path(self.work_dir))
        object.__setattr__(self, "mime", self.mime.strip().lower())


class AnalyzerResult(BaseModel):
    """Standardized result returned by every analyzer plugin."""

    model_config = ConfigDict(extra="forbid")

    status: AnalyzerStatus
    summary: str = ""
    output: str = ""
    files: list[str] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)

    @field_validator("files")
    @classmethod
    def files_must_not_be_blank(cls, value: list[str]) -> list[str]:
        if any(not path.strip() for path in value):
            raise ValueError("files must not contain blank paths")
        return value


class BaseAnalyzer(ABC):
    """Abstract base class that all Tartarus analyzer plugins must implement.

    Class attributes (``name``, ``label``, ``supported_mimes``, ``needs_password``,
    ``deep_only``, ``timeout``) are shared immutable configuration. A fresh
    instance is created per execution; plugins should still keep request-specific
    state in ``AnalyzerContext`` or local variables inside ``run()``.
    """

    name: str
    label: str
    supported_mimes: Sequence[str] = ()
    needs_password: bool = False
    deep_only: bool = False
    timeout: float = 30.0

    @abstractmethod
    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        """Execute the analyzer against ``ctx`` and return an ``AnalyzerResult``."""


def validate_analyzer_class(analyzer_cls: type[Any]) -> None:
    """Validate that ``analyzer_cls`` is a concrete, well-formed BaseAnalyzer."""
    if not isinstance(analyzer_cls, type) or not issubclass(analyzer_cls, BaseAnalyzer):
        raise TypeError("Analyzer must be a subclass of BaseAnalyzer")

    if getattr(analyzer_cls, "__abstractmethods__", None):
        raise TypeError(
            f"Analyzer {analyzer_cls.__name__} must implement all abstract methods"
        )

    name = getattr(analyzer_cls, "name", None)
    if not isinstance(name, str) or not name or not _ANALYZER_NAME_RE.match(name):
        raise ValueError(
            f"Analyzer {analyzer_cls.__name__} must define a valid 'name' "
            f"(lowercase alphanumeric, '_', '-', or '.')"
        )

    label = getattr(analyzer_cls, "label", None)
    if not isinstance(label, str) or not label.strip():
        raise ValueError(
            f"Analyzer {analyzer_cls.__name__} must define a non-empty 'label'"
        )

    supported_mimes = getattr(analyzer_cls, "supported_mimes", None)
    if isinstance(supported_mimes, (str, bytes)) or not isinstance(
        supported_mimes, Sequence
    ):
        raise TypeError(
            f"Analyzer {analyzer_cls.__name__} 'supported_mimes' must be a sequence of MIME strings"
        )
    for pattern in supported_mimes:
        if not isinstance(pattern, str):
            raise TypeError(
                f"Analyzer {analyzer_cls.__name__} 'supported_mimes' entries must be strings"
            )
        cleaned = pattern.split(";", 1)[0].strip()
        if (
            not cleaned
            or any(ch.isspace() for ch in cleaned)
            or "/" not in cleaned
        ):
            raise ValueError(
                f"Analyzer {analyzer_cls.__name__} has invalid MIME pattern {pattern!r}"
            )
        main_type, sub_type = cleaned.split("/", 1)
        if not main_type or not sub_type or "/" in sub_type:
            raise ValueError(
                f"Analyzer {analyzer_cls.__name__} has invalid MIME pattern {pattern!r}"
            )

    needs_password = getattr(analyzer_cls, "needs_password", None)
    if not isinstance(needs_password, bool):
        raise TypeError(
            f"Analyzer {analyzer_cls.__name__} 'needs_password' must be a bool"
        )

    deep_only = getattr(analyzer_cls, "deep_only", None)
    if not isinstance(deep_only, bool):
        raise TypeError(
            f"Analyzer {analyzer_cls.__name__} 'deep_only' must be a bool"
        )

    timeout = getattr(analyzer_cls, "timeout", None)
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise ValueError(
            f"Analyzer {analyzer_cls.__name__} 'timeout' must be a finite positive number"
        )
