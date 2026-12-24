"""Lightweight picklable analyzers for process-isolated concurrency tests."""

from __future__ import annotations

import os
import time
from typing import ClassVar

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.file_size import FileSizeAnalyzer


class MarkerSleepAnalyzer(BaseAnalyzer):
    """Writes a started marker and sleeps briefly to overlap concurrent runs."""

    name: ClassVar[str] = "marker_sleep"
    label: ClassVar[str] = "Marker Sleep"
    supported_mimes: ClassVar[frozenset[str]] = frozenset({"image/png"})
    timeout: ClassVar[float] = 10.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        marker = ctx.result_dir / f"started_{ctx.submission_id}.txt"
        marker.write_text(str(os.getpid()), encoding="utf-8")
        time.sleep(0.35)
        return AnalyzerResult(
            status="found",
            summary=f"finished {ctx.submission_id}",
            meta={"submission_id": ctx.submission_id},
        )


class DelayedWriteAnalyzer(BaseAnalyzer):
    """Records PID immediately, then attempts a delayed file write after timeout."""

    name: ClassVar[str] = "delayed_write"
    label: ClassVar[str] = "Delayed Write"
    supported_mimes: ClassVar[frozenset[str]] = frozenset({"image/png"})
    timeout: ClassVar[float] = 12.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        (ctx.result_dir / f"pid_{ctx.submission_id}.txt").write_text(
            str(os.getpid()), encoding="utf-8"
        )
        time.sleep(25.0)
        (ctx.result_dir / f"delayed_{ctx.submission_id}.txt").write_text(
            "written-after-timeout", encoding="utf-8"
        )
        return AnalyzerResult(status="found", summary="delayed write completed")


class CrashingAnalyzer(BaseAnalyzer):
    """Always raises RuntimeError inside the isolated child process."""

    name: ClassVar[str] = "crashing_concurrency"
    label: ClassVar[str] = "Crashing Concurrency"
    supported_mimes: ClassVar[frozenset[str]] = frozenset({"image/png"})
    timeout: ClassVar[float] = 10.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        raise RuntimeError("boom inside child")


class IsoFileSizeAnalyzer(FileSizeAnalyzer):
    """FileSizeAnalyzer with a Windows-spawn-safe timeout for concurrent tests."""

    timeout: ClassVar[float] = 15.0
