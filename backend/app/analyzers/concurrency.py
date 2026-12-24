"""Bounded concurrency and resource management around ``run_analyzer``."""

from __future__ import annotations

import json
import logging
import multiprocessing
import tempfile
import threading
import time
from collections.abc import Sequence
from pathlib import Path

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.registry import (
    _bounded_summary,
    _isolated_analyzer_child,
    _terminate_process_group,
    run_analyzer,
)
from app.config import settings

logger = logging.getLogger(__name__)

_POLL_SECONDS = 0.05


def _decode_child_payload(
    analyzer: BaseAnalyzer, payload: dict[str, object]
) -> AnalyzerResult:
    """Convert child JSON payload into an ``AnalyzerResult``."""
    kind = payload.get("kind")
    if kind == "ok":
        return AnalyzerResult.model_validate(payload["result"])
    if kind == "timeout":
        logger.warning(
            "Analyzer %s timed out after %.1fs", analyzer.name, analyzer.timeout
        )
        return AnalyzerResult(
            status="timeout",
            summary=_bounded_summary(
                analyzer.label, f" timed out after {analyzer.timeout:g}s"
            ),
        )
    if kind == "invalid":
        result_type = str(payload.get("result_type", "unknown"))
        logger.error("Analyzer %s returned invalid type %s", analyzer.name, result_type)
        return AnalyzerResult(
            status="error",
            summary=_bounded_summary(
                analyzer.label, " returned an invalid result object"
            ),
        )

    error_type = str(payload.get("error_type", "Exception"))
    logger.error("Analyzer %s failed with %s", analyzer.name, error_type)
    return AnalyzerResult(
        status="error",
        summary=_bounded_summary(
            analyzer.label, f" failed unexpectedly ({error_type})"
        ),
    )


def _run_cancellable_process(
    analyzer: BaseAnalyzer,
    ctx: AnalyzerContext,
    cancel_event: threading.Event,
) -> AnalyzerResult:
    """Run one analyzer in an isolated process, terminating it on timeout or cancel."""
    with tempfile.TemporaryDirectory(prefix="tartarus-analyzer-") as tmp_dir:
        destination = Path(tmp_dir) / "result.json"
        mp_ctx = multiprocessing.get_context("spawn")
        process = mp_ctx.Process(
            target=_isolated_analyzer_child,
            args=(analyzer, ctx, str(destination)),
        )
        try:
            process.start()
            deadline = time.monotonic() + analyzer.timeout
            while process.is_alive():
                if cancel_event.is_set():
                    _terminate_process_group(process)
                    logger.info("Analyzer %s cancelled during execution", analyzer.name)
                    return AnalyzerResult(
                        status="skipped",
                        summary=_bounded_summary(
                            analyzer.label, " cancelled during execution"
                        ),
                    )
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _terminate_process_group(process)
                    logger.warning(
                        "Analyzer %s timed out after %.1fs",
                        analyzer.name,
                        analyzer.timeout,
                    )
                    return AnalyzerResult(
                        status="timeout",
                        summary=_bounded_summary(
                            analyzer.label, f" timed out after {analyzer.timeout:g}s"
                        ),
                    )
                process.join(timeout=min(_POLL_SECONDS, remaining))

            if process.exitcode != 0 or not destination.is_file():
                logger.error(
                    "Analyzer %s crashed with exit code %s",
                    analyzer.name,
                    process.exitcode,
                )
                return AnalyzerResult(
                    status="error",
                    summary=_bounded_summary(
                        analyzer.label,
                        f" crashed unexpectedly (exit code {process.exitcode})",
                    ),
                )

            payload = json.loads(destination.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - process boundary guard
            if process.pid is not None and process.is_alive():
                _terminate_process_group(process)
            logger.error("Analyzer %s failed with %s", analyzer.name, type(exc).__name__)
            return AnalyzerResult(
                status="error",
                summary=_bounded_summary(
                    analyzer.label, f" failed unexpectedly ({type(exc).__name__})"
                ),
            )
        finally:
            if process.pid is not None and not process.is_alive():
                process.close()

    return _decode_child_payload(analyzer, payload)


class BoundedAnalyzerRunner:
    """Enforce a global concurrency limit around process-isolated ``run_analyzer``.

    A slot is acquired before spawning the analyzer subprocess and is released
    only after the child process has finished or been terminated and reaped.
    """

    def __init__(self, max_concurrent: int | None = None) -> None:
        limit = (
            settings.analyzer_max_workers
            if max_concurrent is None
            else max_concurrent
        )
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("max_concurrent must be a positive integer")
        self._max_concurrent = limit
        self._semaphore = threading.BoundedSemaphore(limit)
        self._lock = threading.Lock()
        self._active_count = 0
        self._peak_active = 0

    @property
    def max_concurrent(self) -> int:
        """Maximum number of simultaneously executing analyzer processes."""
        return self._max_concurrent

    @property
    def active_count(self) -> int:
        """Number of analyzer runs currently holding a concurrency slot."""
        with self._lock:
            return self._active_count

    @property
    def peak_active(self) -> int:
        """Highest observed ``active_count`` during this runner's lifetime."""
        with self._lock:
            return self._peak_active

    def _acquire_slot(self, cancel_event: threading.Event | None) -> bool:
        """Acquire a concurrency permit, aborting early if ``cancel_event`` is set."""
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return False
            if self._semaphore.acquire(timeout=_POLL_SECONDS):
                if cancel_event is not None and cancel_event.is_set():
                    self._semaphore.release()
                    return False
                return True

    def run(
        self,
        analyzer: BaseAnalyzer,
        ctx: AnalyzerContext,
        *,
        cancel_event: threading.Event | None = None,
    ) -> AnalyzerResult:
        """Execute ``analyzer`` within the bounded concurrency limit."""
        reason = analyzer.skip_reason(ctx)
        if reason is not None:
            return AnalyzerResult(status="skipped", summary=reason)

        if not self._acquire_slot(cancel_event):
            return AnalyzerResult(
                status="skipped",
                summary="Cancelled before execution",
            )

        with self._lock:
            self._active_count += 1
            self._peak_active = max(self._peak_active, self._active_count)

        try:
            if cancel_event is None:
                return run_analyzer(analyzer, ctx)
            return _run_cancellable_process(analyzer, ctx, cancel_event)
        finally:
            with self._lock:
                self._active_count -= 1
            self._semaphore.release()

    def run_all(
        self,
        analyzers: Sequence[BaseAnalyzer],
        ctx: AnalyzerContext,
        *,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, AnalyzerResult]:
        """Run ``analyzers`` for ``ctx`` and return results keyed by analyzer name."""
        results: dict[str, AnalyzerResult] = {}
        for analyzer in analyzers:
            results[analyzer.name] = self.run(
                analyzer, ctx, cancel_event=cancel_event
            )
        return results


_runner_lock = threading.Lock()
_default_runner: BoundedAnalyzerRunner | None = None


def get_default_runner() -> BoundedAnalyzerRunner:
    """Return the shared process-wide ``BoundedAnalyzerRunner``."""
    global _default_runner
    with _runner_lock:
        if _default_runner is None:
            _default_runner = BoundedAnalyzerRunner(
                max_concurrent=settings.analyzer_max_workers
            )
        return _default_runner


def configure_max_concurrent_analyzers(
    max_concurrent: int | None = None,
) -> BoundedAnalyzerRunner:
    """Configure or reset the shared ``BoundedAnalyzerRunner``."""
    global _default_runner
    with _runner_lock:
        _default_runner = BoundedAnalyzerRunner(max_concurrent=max_concurrent)
        return _default_runner


def run_analyzer_bounded(
    analyzer: BaseAnalyzer,
    ctx: AnalyzerContext,
    *,
    runner: BoundedAnalyzerRunner | None = None,
    cancel_event: threading.Event | None = None,
) -> AnalyzerResult:
    """Execute one analyzer using the shared or supplied ``BoundedAnalyzerRunner``."""
    target = runner if runner is not None else get_default_runner()
    return target.run(analyzer, ctx, cancel_event=cancel_event)


def run_analyzers_bounded(
    analyzers: Sequence[BaseAnalyzer],
    ctx: AnalyzerContext,
    *,
    runner: BoundedAnalyzerRunner | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, AnalyzerResult]:
    """Execute a sequence of analyzers using the shared or supplied runner."""
    target = runner if runner is not None else get_default_runner()
    return target.run_all(analyzers, ctx, cancel_event=cancel_event)
