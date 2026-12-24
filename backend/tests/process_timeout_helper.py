"""Lightweight picklable analyzer helper for process-timeout termination tests."""

from __future__ import annotations

import os
import time

from app.workers.analyzer_adapter import AnalyzerContext, AnalyzerResult, BaseAnalyzer


class PidRecordingSlowTool(BaseAnalyzer):
    """Writes child PID to ``ctx.work_dir / 'child.pid'`` then sleeps past timeout."""

    name = "slow_pid"
    label = "Slow PID"
    supported_mimes = ("image/png",)
    timeout = 5.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        if ctx.work_dir is not None:
            (ctx.work_dir / "child.pid").write_text(
                str(os.getpid()), encoding="utf-8"
            )
        time.sleep(30)
        if ctx.work_dir is not None:
            (ctx.work_dir / "finished.marker").write_text("late", encoding="utf-8")
        return AnalyzerResult(status="found", summary="late")
