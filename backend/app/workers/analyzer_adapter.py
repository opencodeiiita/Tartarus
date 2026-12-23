"""Compatibility adapter for the Issue #159 analyzer plugin architecture.

When Issue #159 (PR #177) is merged, this module imports directly from
``app.analyzers``. While ``app.analyzers`` is still a placeholder on ``main``,
it provides a minimal, interface-compatible fallback so the background worker
can execute without duplicating or conflicting with ``app.analyzers``.
"""

from __future__ import annotations

import logging
import threading
from abc import ABC, abstractmethod
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.tool_result import ToolResult, ToolStatus

logger = logging.getLogger(__name__)

USING_COMPAT_ADAPTER = False

try:
    from app.analyzers import (
        AnalyzerContext,
        AnalyzerResult,
        BaseAnalyzer,
        discover_analyzers,
        execute_analyzer,
        list_analyzer_classes,
    )
except ImportError:
    USING_COMPAT_ADAPTER = True

    AnalyzerStatus = Literal["found", "nothing", "error", "timeout", "skipped"]

    @dataclass(frozen=True)
    class AnalyzerContext:  # type: ignore[no-redef]
        """Minimal execution context passed to an analyzer plugin."""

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
            return self.cancel_event.is_set()

    class AnalyzerResult(BaseModel):  # type: ignore[no-redef]
        """Standardized result returned by an analyzer plugin."""

        model_config = ConfigDict(extra="forbid")

        status: AnalyzerStatus
        summary: str = ""
        output: str = ""
        files: list[str] = Field(default_factory=list)
        meta: dict[str, Any] = Field(default_factory=dict)

    class BaseAnalyzer(ABC):  # type: ignore[no-redef]
        """Abstract base class for analyzer plugins."""

        name: str
        label: str
        supported_mimes: Sequence[str] = ()
        needs_password: bool = False
        deep_only: bool = False
        timeout: float = 30.0

        @abstractmethod
        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            """Execute the analyzer against ``ctx``."""

    _compat_classes: list[type[BaseAnalyzer]] = []

    def discover_analyzers(*_args: Any, **_kwargs: Any) -> list[str]:  # type: ignore[no-redef]
        """Fallback discovery when ``app.analyzers`` is not yet merged."""
        return []

    def list_analyzer_classes() -> list[type[BaseAnalyzer]]:  # type: ignore[no-redef]
        """Return registered analyzer classes in deterministic order."""
        return sorted(_compat_classes, key=lambda cls: cls.name)

    def _mime_matches(supported_mimes: Sequence[str], file_mime: str) -> bool:
        cleaned = file_mime.split(";", 1)[0].strip().lower()
        if "/" not in cleaned:
            return False
        file_type, file_sub = cleaned.split("/", 1)
        for pat in supported_mimes:
            p = pat.split(";", 1)[0].strip().lower()
            if "/" not in p:
                continue
            pt, ps = p.split("/", 1)
            if (pt == "*" and ps == "*") or (
                pt == file_type and (ps == "*" or ps == file_sub)
            ):
                return True
        return False

    def execute_analyzer(  # type: ignore[no-redef]
        analyzer: BaseAnalyzer | type[BaseAnalyzer],
        ctx: AnalyzerContext,
    ) -> AnalyzerResult:
        """Execute one analyzer with eligibility checks, fresh instantiation, and timeout."""
        if analyzer.deep_only and not ctx.deep:
            return AnalyzerResult(
                status="skipped",
                summary="Skipped: deep-only analyzer requires deep=True",
            )
        if analyzer.needs_password and not ctx.password:
            return AnalyzerResult(
                status="skipped",
                summary="Skipped: analyzer requires a password",
            )
        if not _mime_matches(analyzer.supported_mimes, ctx.mime):
            return AnalyzerResult(
                status="skipped",
                summary=f"Skipped: MIME type {ctx.mime!r} is not supported",
            )

        exec_ctx = replace(ctx, cancel_event=threading.Event())

        def _run() -> AnalyzerResult:
            instance = analyzer() if isinstance(analyzer, type) else analyzer
            return instance.run(exec_ctx)

        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(_run)
        done, _ = wait((future,), timeout=analyzer.timeout)
        if not done:
            exec_ctx.cancel_event.set()
            future.cancel()
            pool.shutdown(wait=False, cancel_futures=True)
            return AnalyzerResult(
                status="timeout",
                summary=f"Analyzer timed out after {analyzer.timeout:g}s",
                meta={"timeout_seconds": analyzer.timeout},
            )
        try:
            return future.result()
        except Exception as exc:  # noqa: BLE001 - isolate plugin failures without leaking secrets
            msg = str(exc)
            if exec_ctx.password:
                msg = msg.replace(exec_ctx.password, "[REDACTED]")
            logger.error("Analyzer %r raised %s", analyzer.name, type(exc).__name__)
            return AnalyzerResult(
                status="error",
                summary=f"Analyzer failed: {msg}",
                meta={"exception_type": type(exc).__name__},
            )
        finally:
            pool.shutdown(wait=False)


_STATUS_MAP: dict[str, ToolStatus] = {
    "found": "ok",
    "nothing": "ok",
    "error": "error",
    "timeout": "error",
    "skipped": "skipped",
}


def map_analyzer_result_to_tool_result(
    *,
    submission_id: str,
    analyzer: BaseAnalyzer | type[BaseAnalyzer],
    result: AnalyzerResult,
    duration_ms: int,
) -> ToolResult:
    """Convert an ``AnalyzerResult`` into the persisted ``ToolResult`` schema."""
    mapped_status: ToolStatus = _STATUS_MAP.get(result.status, "error")
    raw_summary = (result.summary or "").strip()
    if not raw_summary:
        raw_summary = f"{analyzer.label}: {result.status}"
    summary = raw_summary[:500]

    return ToolResult(
        submission_id=submission_id,
        tool=analyzer.name,
        status=mapped_status,
        summary=summary,
        output={
            "text": result.output,
            "analyzer_status": result.status,
            "meta": dict(result.meta),
        },
        files=list(result.files),
        duration_ms=max(0, duration_ms),
    )
