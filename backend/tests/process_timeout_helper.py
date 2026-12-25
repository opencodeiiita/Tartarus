"""Lightweight picklable analyzer helper for process-timeout termination tests."""

from __future__ import annotations

import os
import sys
import time

from app.utils.runner import run_tool
from app.workers.analyzer_adapter import AnalyzerContext, AnalyzerResult, BaseAnalyzer


class PidRecordingSlowTool(BaseAnalyzer):
    """Writes child PID to ``ctx.result_dir / 'child.pid'`` then sleeps past timeout."""

    name = "slow_pid"
    label = "Slow PID"
    supported_mimes = ("image/png",)
    timeout = 5.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        (ctx.result_dir / "child.pid").write_text(
            str(os.getpid()), encoding="utf-8"
        )
        time.sleep(30)
        (ctx.result_dir / "finished.marker").write_text("late", encoding="utf-8")
        return AnalyzerResult(status="found", summary="late")


class LargeOutputTool(BaseAnalyzer):
    """Returns a 1 MiB output string (exceeding typical OS pipe buffers)."""

    name = "large_output"
    label = "Large Output"
    supported_mimes = ("image/png",)
    timeout = 15.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        payload = "X" * (1024 * 1024)
        return AnalyzerResult(
            status="found",
            summary="1 MiB output",
            output=payload,
            meta={"bytes": len(payload)},
        )


class AbruptExitTool(BaseAnalyzer):
    """Exits abruptly via os._exit(1) without writing to the result pipe."""

    name = "abrupt_exit"
    label = "Abrupt Exit"
    supported_mimes = ("image/png",)
    timeout = 15.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        os._exit(1)


class ContextCheckTool(BaseAnalyzer):
    """Writes a file into ``ctx.result_dir`` and returns context metadata."""

    name = "context_check"
    label = "Context Check"
    supported_mimes = ("image/png",)
    timeout = 10.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        ctx.result_dir.mkdir(parents=True, exist_ok=True)
        out_file = ctx.result_dir / "context_ok.txt"
        out_file.write_text(f"{ctx.submission_id}:{ctx.deep}", encoding="utf-8")
        return AnalyzerResult(
            status="found",
            summary="context verified",
            files=["context_ok.txt"],
            meta={
                "result_dir": str(ctx.result_dir),
                "submission_id": ctx.submission_id,
                "deep": ctx.deep,
                "mime": ctx.mime,
            },
        )


class SlowCliRunToolAnalyzer(BaseAnalyzer):
    """Spawns an actual ``run_tool()`` CLI child process that sleeps past timeout."""

    name = "slow_cli_run_tool"
    label = "Slow CLI Run Tool"
    supported_mimes = frozenset({"image/png"})
    timeout = 1.5

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        ctx.result_dir.mkdir(parents=True, exist_ok=True)
        (ctx.result_dir / "analyzer.pid").write_text(str(os.getpid()), encoding="utf-8")
        cli_pid_file = ctx.result_dir / "cli.pid"
        cli_script = (
            "import os, pathlib, time; "
            f"pathlib.Path({str(cli_pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8'); "
            "time.sleep(30.0)"
        )
        run_tool([sys.executable, "-c", cli_script], timeout=30.0)
        return AnalyzerResult(status="nothing", summary="unreachable")
