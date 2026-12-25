"""Compatibility adapter and process-isolated runner for analyzer plugins.

When Issue #159 (PR #177) is merged, this module imports the contract and
registry from ``app.analyzers``. While ``app.analyzers`` is still a placeholder
on ``main``, it provides a compatible contract and a working ``FileSizeAnalyzer``
stub so background jobs execute real analysis without merge conflicts.

All analyzer executions in the worker run in an isolated child process using
``multiprocessing`` (``spawn`` context) so per-tool timeouts terminate the
underlying process rather than leaving hung threads behind.
"""

from __future__ import annotations

import logging
import multiprocessing
import os
import signal
import sys
import time
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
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
    )
except ImportError:
    USING_COMPAT_ADAPTER = True

    AnalyzerStatus = Literal["found", "nothing", "error", "timeout", "skipped"]

    @dataclass(frozen=True)
    class AnalyzerContext:  # type: ignore[no-redef]
        """Minimal execution context passed to an analyzer plugin."""

        file_path: Path
        result_dir: Path
        mime: str
        deep: bool = False
        password: str | None = None
        submission_id: str = ""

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

    _SIZE_UNITS: tuple[str, ...] = ("B", "KiB", "MiB", "GiB", "TiB")

    def _format_file_size(size_bytes: int) -> str:
        if size_bytes < 1024:
            return f"{size_bytes} B"
        value = float(size_bytes)
        for unit in _SIZE_UNITS[1:]:
            value /= 1024.0
            if value < 1024.0 or unit == _SIZE_UNITS[-1]:
                return f"{value:.2f} {unit}"
        return f"{size_bytes} B"

    class FileSizeAnalyzer(BaseAnalyzer):
        """Compatibility file-size analyzer stub until Issue #159 merges."""

        name = "file_size"
        label = "File Size"
        supported_mimes = ("*/*",)
        needs_password = False
        deep_only = False
        timeout = 15.0

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            try:
                stat_result = ctx.file_path.stat()
            except FileNotFoundError:
                return AnalyzerResult(
                    status="error",
                    summary=f"File not found: {ctx.file_path.name}",
                    meta={"error": "file_not_found"},
                )
            except OSError as exc:
                return AnalyzerResult(
                    status="error",
                    summary=f"Unable to read file size: {exc}",
                    meta={"error": type(exc).__name__},
                )

            if not ctx.file_path.is_file():
                return AnalyzerResult(
                    status="error",
                    summary=f"Target is not a regular file: {ctx.file_path.name}",
                    meta={"error": "not_a_file"},
                )

            size_bytes = stat_result.st_size
            human_size = _format_file_size(size_bytes)
            summary = f"File size: {human_size} ({size_bytes} bytes)"
            return AnalyzerResult(
                status="found",
                summary=summary,
                output=summary,
                meta={"size_bytes": size_bytes, "human_size": human_size},
            )

    def discover_analyzers(*_args: Any, **_kwargs: Any) -> tuple[BaseAnalyzer, ...]:  # type: ignore[no-redef]
        """Return compatibility analyzer instances when ``app.analyzers`` is absent."""
        return (FileSizeAnalyzer(),)


def _sanitize_exception_message(exc: BaseException, password: str | None) -> str:
    message = str(exc)
    if password:
        return message.replace(password, "[REDACTED]")
    return message


class _AnalyzerTerminated(BaseException):
    """Raised on SIGTERM in the child so ``run_tool()`` cleanup runs."""


def _handle_sigterm(_signum: int, _frame: Any) -> None:
    raise _AnalyzerTerminated()


def _process_group_alive(pgid: int) -> bool:
    """Return True if any process in the POSIX process group still exists."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_for_group_exit(
    process: multiprocessing.process.BaseProcess, pgid: int, timeout: float
) -> bool:
    """Wait until both the child process and every descendant in its group exit."""
    deadline = time.monotonic() + timeout
    if process.is_alive():
        process.join(timeout=max(0.0, deadline - time.monotonic()))
    while True:
        if not process.is_alive() and not _process_group_alive(pgid):
            return True
        if time.monotonic() >= deadline:
            return False
        step = min(0.05, max(0.0, deadline - time.monotonic()))
        if process.is_alive():
            process.join(timeout=step)
        else:
            time.sleep(step)


def _terminate_process_group(process: multiprocessing.process.BaseProcess) -> None:
    """Terminate and reap the child process and any POSIX process-group descendants."""
    pid = process.pid
    if pid is None:
        return

    if os.name == "posix":
        try:
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            if process.is_alive():
                process.terminate()

        if _wait_for_group_exit(process, pid, 1.0):
            return

        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        if process.is_alive():
            process.kill()
        _wait_for_group_exit(process, pid, 1.0)
        return

    if process.is_alive():
        process.terminate()
        process.join(timeout=1.0)
    if process.is_alive():
        process.kill()
        process.join(timeout=1.0)


def _child_run_analyzer(
    analyzer: BaseAnalyzer | type[BaseAnalyzer],
    ctx_payload: dict[str, Any],
    conn: Any,
) -> None:
    """Top-level picklable entrypoint executed inside an isolated child process."""
    if os.name == "posix":
        os.setsid()
        signal.signal(signal.SIGTERM, _handle_sigterm)

    password: str | None = ctx_payload["password"]
    try:
        child_ctx = AnalyzerContext(
            file_path=Path(ctx_payload["file_path"]),
            result_dir=Path(ctx_payload["result_dir"]),
            mime=ctx_payload["mime"],
            deep=ctx_payload["deep"],
            password=password,
            submission_id=ctx_payload["submission_id"],
        )
        instance = analyzer() if isinstance(analyzer, type) else analyzer
        result = instance.run(child_ctx)
        if not isinstance(result, AnalyzerResult):
            conn.send(("invalid_return", type(result).__name__))
            return
        conn.send(("ok", result.model_dump()))
    except _AnalyzerTerminated:
        sys.exit(128 + signal.SIGTERM)
    except Exception as exc:  # noqa: BLE001 - isolate plugin failures without leaking secrets
        sanitized = _sanitize_exception_message(exc, password)
        conn.send(("error", type(exc).__name__, sanitized))
    finally:
        conn.close()


def execute_analyzer(
    analyzer: BaseAnalyzer | type[BaseAnalyzer],
    ctx: AnalyzerContext,
) -> AnalyzerResult:
    """Execute one analyzer in an isolated child process with hard timeout termination."""
    instance = analyzer() if isinstance(analyzer, type) else analyzer
    try:
        reason = instance.skip_reason(ctx)
    except Exception as exc:  # noqa: BLE001 - isolate broken custom skip_reason rules
        sanitized = _sanitize_exception_message(exc, ctx.password)
        logger.error("Analyzer %r skip_reason raised %s", instance.name, type(exc).__name__)
        return AnalyzerResult(
            status="error",
            summary=f"Analyzer eligibility check failed: {sanitized}",
            meta={"exception_type": type(exc).__name__},
        )
    if reason is not None:
        return AnalyzerResult(status="skipped", summary=reason)

    mp_ctx = multiprocessing.get_context("spawn")
    parent_conn, child_conn = mp_ctx.Pipe(duplex=False)
    ctx_payload = {
        "file_path": str(ctx.file_path),
        "result_dir": str(ctx.result_dir),
        "mime": ctx.mime,
        "deep": ctx.deep,
        "password": ctx.password,
        "submission_id": ctx.submission_id,
    }
    proc = mp_ctx.Process(
        target=_child_run_analyzer,
        args=(instance, ctx_payload, child_conn),
        daemon=True,
    )
    proc.start()
    child_conn.close()

    try:
        # Wait on the pipe rather than proc.join() so large payloads that exceed
        # the OS pipe buffer can be drained immediately without deadlocking.
        if not parent_conn.poll(timeout=instance.timeout):
            _terminate_process_group(proc)
            logger.warning(
                "Analyzer %r timed out after %.2fs; child process terminated",
                instance.name,
                instance.timeout,
            )
            return AnalyzerResult(
                status="timeout",
                summary=f"Analyzer timed out after {instance.timeout:g}s",
                meta={"timeout_seconds": instance.timeout, "terminated": True},
            )

        try:
            outcome = parent_conn.recv()
        except (EOFError, OSError) as exc:
            proc.join(timeout=1.0)
            logger.error(
                "Analyzer %r process exited abruptly without result (%s, exitcode=%s)",
                analyzer.name,
                type(exc).__name__,
                proc.exitcode,
            )
            return AnalyzerResult(
                status="error",
                summary=f"Analyzer process exited unexpectedly (exitcode={proc.exitcode})",
                meta={"exitcode": proc.exitcode, "exception_type": type(exc).__name__},
            )

        proc.join(timeout=1.0)
        if proc.is_alive():
            proc.terminate()
            proc.join(timeout=1.0)
            if proc.is_alive():
                proc.kill()
                proc.join(timeout=1.0)

        kind = outcome[0]
        if kind == "ok":
            return AnalyzerResult.model_validate(outcome[1])
        if kind == "invalid_return":
            return AnalyzerResult(
                status="error",
                summary=(
                    f"Analyzer {analyzer.name!r} returned {outcome[1]} "
                    "instead of AnalyzerResult"
                ),
                meta={"returned_type": outcome[1]},
            )
        if kind == "error":
            exc_type, sanitized_msg = outcome[1], outcome[2]
            logger.error("Analyzer %r raised %s", analyzer.name, exc_type)
            return AnalyzerResult(
                status="error",
                summary=f"Analyzer failed: {sanitized_msg}",
                meta={"exception_type": exc_type},
            )

        return AnalyzerResult(
            status="error",
            summary=f"Unexpected child response from {analyzer.name!r}",
        )
    finally:
        if proc.is_alive():
            proc.kill()
            proc.join(timeout=1.0)
        proc.close()
        parent_conn.close()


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
