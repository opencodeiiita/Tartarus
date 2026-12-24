"""Bounded concurrency and resource management around ``run_analyzer``."""

from __future__ import annotations

import threading
from collections.abc import Sequence

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.registry import run_analyzer
from app.config import settings

_ACQUIRE_POLL_SECONDS = 0.05


class BoundedAnalyzerRunner:
    """Enforce a global concurrency limit around process-isolated ``run_analyzer``.

    A slot is acquired before spawning the analyzer subprocess and is released
    only after ``run_analyzer`` returns—which guarantees any timed-out child
    process has already been terminated and reaped before capacity is freed.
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
            if self._semaphore.acquire(timeout=_ACQUIRE_POLL_SECONDS):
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
            # run_analyzer() runs in an isolated subprocess and terminates/reaps
            # timed-out children before returning, so finally never frees a slot
            # while underlying work is still alive.
            return run_analyzer(analyzer, ctx)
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
