"""Filtering, eligibility checks, and bounded isolated execution for analyzers."""

from __future__ import annotations

import atexit
import logging
import threading
from collections.abc import Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, replace

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.registry import list_analyzer_classes
from app.config import settings

logger = logging.getLogger(__name__)

type AnalyzerLike = BaseAnalyzer | type[BaseAnalyzer]


@dataclass(frozen=True)
class EligibilityDecision:
    """Outcome of checking whether an analyzer should run."""

    eligible: bool
    reason: str | None = None


@dataclass(frozen=True)
class SkippedAnalyzer:
    """Record of an analyzer that was skipped before execution."""

    analyzer: AnalyzerLike
    reason: str


@dataclass(frozen=True)
class FilterResult:
    """Partitioned analyzers after applying mode and MIME eligibility rules."""

    eligible: list[AnalyzerLike]
    skipped: list[SkippedAnalyzer]


def _normalize_mime(mime: str) -> str:
    """Strip parameters and normalize case/whitespace for a MIME string."""
    return mime.split(";", 1)[0].strip().lower()


def _parse_mime(mime: str) -> tuple[str, str] | None:
    """Parse ``type/subtype`` from a normalized MIME string, or return ``None``."""
    cleaned = _normalize_mime(mime)
    if not cleaned or any(ch.isspace() for ch in cleaned) or "/" not in cleaned:
        return None
    main_type, sub_type = cleaned.split("/", 1)
    if not main_type or not sub_type or "/" in sub_type:
        return None
    return main_type, sub_type


def mime_matches(supported_mimes: Sequence[str], file_mime: str) -> bool:
    """Return ``True`` if ``file_mime`` matches any pattern in ``supported_mimes``.

    Supports exact matches (``image/png``), subtype wildcards (``image/*``),
    and full wildcards (``*/*``). Empty ``supported_mimes`` or malformed MIME
    strings safely return ``False``.
    """
    parsed_file = _parse_mime(file_mime)
    if parsed_file is None or parsed_file[0] == "*" or parsed_file[1] == "*":
        return False

    file_type, file_subtype = parsed_file

    for pattern in supported_mimes:
        parsed_pattern = _parse_mime(pattern)
        if parsed_pattern is None:
            continue
        pat_type, pat_subtype = parsed_pattern
        if pat_type == "*" and pat_subtype == "*":
            return True
        if pat_type == file_type and (pat_subtype == "*" or pat_subtype == file_subtype):
            return True

    return False


def check_eligibility(
    analyzer: AnalyzerLike,
    mime: str,
    deep: bool = False,
    has_password: bool = False,
) -> EligibilityDecision:
    """Determine whether ``analyzer`` is eligible for the given MIME, mode, and password."""
    if analyzer.deep_only and not deep:
        return EligibilityDecision(
            eligible=False,
            reason="Skipped: deep-only analyzer requires deep=True",
        )

    if analyzer.needs_password and not has_password:
        return EligibilityDecision(
            eligible=False,
            reason="Skipped: analyzer requires a password",
        )

    if not mime_matches(analyzer.supported_mimes, mime):
        normalized = _normalize_mime(mime) or "<empty>"
        return EligibilityDecision(
            eligible=False,
            reason=f"Skipped: MIME type {normalized!r} is not supported",
        )

    return EligibilityDecision(eligible=True)


def select_analyzers(
    analyzers: Sequence[AnalyzerLike],
    mime: str,
    deep: bool = False,
    has_password: bool = False,
) -> FilterResult:
    """Partition ``analyzers`` into eligible and skipped lists."""
    eligible: list[AnalyzerLike] = []
    skipped: list[SkippedAnalyzer] = []

    for analyzer in analyzers:
        decision = check_eligibility(
            analyzer, mime=mime, deep=deep, has_password=has_password
        )
        if decision.eligible:
            eligible.append(analyzer)
        else:
            skipped.append(
                SkippedAnalyzer(
                    analyzer=analyzer,
                    reason=decision.reason or "Skipped: ineligible",
                )
            )

    return FilterResult(eligible=eligible, skipped=skipped)


def _sanitize_exception_message(exc: BaseException, password: str | None) -> str:
    """Return ``str(exc)`` with any exact ``password`` occurrences redacted."""
    message = str(exc)
    if password:
        return message.replace(password, "[REDACTED]")
    return message


def _run_analyzer_instance(
    analyzer: AnalyzerLike, ctx: AnalyzerContext
) -> AnalyzerResult:
    """Instantiate ``analyzer`` if it is a class, then execute ``run(ctx)``."""
    instance = analyzer() if isinstance(analyzer, type) else analyzer
    return instance.run(ctx)


class AnalyzerExecutor:
    """Globally bounded thread-pool executor for running analyzer plugins.

    Uses a ``BoundedSemaphore`` so the total number of in-flight analyzer tasks
    (including timed-out tasks that are still running) never exceeds
    ``max_workers``. Capacity permits are released once and only when the
    underlying future completes, is cancelled before execution, or fails to
    submit.
    """

    def __init__(self, max_workers: int = settings.analyzer_max_workers) -> None:
        if isinstance(max_workers, bool) or not isinstance(max_workers, int) or max_workers <= 0:
            raise ValueError("max_workers must be a positive integer")
        self.max_workers = max_workers
        self._semaphore = threading.BoundedSemaphore(max_workers)
        self._pool = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="tartarus-analyzer",
        )
        self._state_lock = threading.Lock()
        self._in_flight = 0
        self._shutdown = False

    @property
    def in_flight(self) -> int:
        """Number of capacity slots currently occupied (running or pending)."""
        with self._state_lock:
            return self._in_flight

    @property
    def is_shutdown(self) -> bool:
        """Return ``True`` if ``shutdown()`` has been called."""
        with self._state_lock:
            return self._shutdown

    def execute(self, analyzer: AnalyzerLike, ctx: AnalyzerContext) -> AnalyzerResult:
        """Execute ``analyzer`` within bounded capacity and configured timeout."""
        decision = check_eligibility(
            analyzer,
            mime=ctx.mime,
            deep=ctx.deep,
            has_password=bool(ctx.password),
        )
        if not decision.eligible:
            return AnalyzerResult(
                status="skipped",
                summary=decision.reason or "Skipped: ineligible",
            )

        with self._state_lock:
            if self._shutdown:
                return AnalyzerResult(
                    status="error",
                    summary="Analyzer executor has been shut down",
                    meta={"error": "executor_shutdown"},
                )

        if not self._semaphore.acquire(blocking=False):
            logger.warning(
                "Analyzer %r rejected: concurrency limit (%d) reached",
                analyzer.name,
                self.max_workers,
            )
            return AnalyzerResult(
                status="error",
                summary=(
                    f"Analyzer execution capacity exhausted "
                    f"(max_workers={self.max_workers}); try again later"
                ),
                meta={
                    "error": "capacity_exhausted",
                    "max_workers": self.max_workers,
                },
            )

        with self._state_lock:
            self._in_flight += 1

        release_lock = threading.Lock()
        released = False

        def release_permit_once(_fut: Future[AnalyzerResult] | None = None) -> None:
            nonlocal released
            with release_lock:
                if released:
                    return
                released = True
            with self._state_lock:
                self._in_flight -= 1
            self._semaphore.release()

        exec_ctx = replace(ctx, cancel_event=threading.Event())

        try:
            future = self._pool.submit(_run_analyzer_instance, analyzer, exec_ctx)
        except Exception as exc:  # noqa: BLE001 - handle shutdown/submission errors safely
            release_permit_once()
            logger.error(
                "Failed to submit analyzer %r (%s)",
                analyzer.name,
                type(exc).__name__,
            )
            return AnalyzerResult(
                status="error",
                summary="Analyzer executor is unavailable",
                meta={"error": "submission_failed", "exception_type": type(exc).__name__},
            )

        future.add_done_callback(release_permit_once)

        done, _not_done = wait((future,), timeout=analyzer.timeout)
        if not done:
            # Signal cooperative cancellation; if the task has not started yet,
            # future.cancel() prevents execution and releases the permit via
            # done_callback. If already running, the thread retains its slot
            # until it actually finishes.
            exec_ctx.cancel_event.set()
            future.cancel()
            logger.warning(
                "Analyzer %r timed out after %.2fs", analyzer.name, analyzer.timeout
            )
            return AnalyzerResult(
                status="timeout",
                summary=f"Analyzer timed out after {analyzer.timeout:g}s",
                meta={"timeout_seconds": analyzer.timeout},
            )

        try:
            result = future.result()
        except Exception as exc:  # noqa: BLE001 - isolate plugin failures without logging traceback/secrets
            sanitized_message = _sanitize_exception_message(exc, exec_ctx.password)
            logger.error(
                "Analyzer %r raised %s",
                analyzer.name,
                type(exc).__name__,
            )
            return AnalyzerResult(
                status="error",
                summary=f"Analyzer failed: {sanitized_message}",
                meta={"exception_type": type(exc).__name__},
            )

        if not isinstance(result, AnalyzerResult):
            return AnalyzerResult(
                status="error",
                summary=(
                    f"Analyzer {analyzer.name!r} returned {type(result).__name__} "
                    "instead of AnalyzerResult"
                ),
                meta={"returned_type": type(result).__name__},
            )

        return result

    def shutdown(self, wait: bool = True, cancel_futures: bool = False) -> None:
        """Shut down the underlying thread pool."""
        with self._state_lock:
            self._shutdown = True
        self._pool.shutdown(wait=wait, cancel_futures=cancel_futures)


_executor_lock = threading.Lock()
_default_executor: AnalyzerExecutor | None = None


def get_default_executor() -> AnalyzerExecutor:
    """Return the shared globally bounded ``AnalyzerExecutor``."""
    global _default_executor
    with _executor_lock:
        if _default_executor is None or _default_executor.is_shutdown:
            _default_executor = AnalyzerExecutor(
                max_workers=settings.analyzer_max_workers
            )
        return _default_executor


def configure_analyzer_executor(max_workers: int | None = None) -> AnalyzerExecutor:
    """Replace the shared ``AnalyzerExecutor`` (e.g., for configuration or tests)."""
    global _default_executor
    workers = settings.analyzer_max_workers if max_workers is None else max_workers
    with _executor_lock:
        old = _default_executor
        _default_executor = AnalyzerExecutor(max_workers=workers)
    if old is not None:
        old.shutdown(wait=False, cancel_futures=True)
    return _default_executor


def _shutdown_default_executor() -> None:
    global _default_executor
    with _executor_lock:
        old = _default_executor
        _default_executor = None
    if old is not None:
        old.shutdown(wait=False, cancel_futures=True)


atexit.register(_shutdown_default_executor)


def execute_analyzer(
    analyzer: AnalyzerLike,
    ctx: AnalyzerContext,
    *,
    executor: AnalyzerExecutor | None = None,
) -> AnalyzerResult:
    """Run one analyzer if eligible, creating a fresh instance when given a class.

    Uses the shared globally bounded ``AnalyzerExecutor`` by default (or the
    supplied ``executor``) and ``concurrent.futures.wait()`` to distinguish
    executor timeouts from plugin-raised ``TimeoutError`` exceptions.

    Note:
        Because Python cannot forcibly kill an arbitrary running thread, timed-out
        pure-Python tasks are signalled via ``ctx.cancel_event`` /
        ``ctx.is_cancelled`` and retain their capacity slot until they return.
        External CLI tools requiring hard termination should use
        ``app.utils.runner.run_tool``.
    """
    target_executor = executor if executor is not None else get_default_executor()
    return target_executor.execute(analyzer, ctx)


def run_analyzers(
    ctx: AnalyzerContext,
    analyzers: Sequence[AnalyzerLike] | None = None,
    *,
    executor: AnalyzerExecutor | None = None,
) -> dict[str, AnalyzerResult]:
    """Execute ``analyzers`` (or all registered analyzer classes) for ``ctx``.

    Ineligible analyzers are recorded with ``status='skipped'`` without being
    executed. Each analyzer class is instantiated per execution and isolated so
    one failure or concurrent upload never corrupts another.
    """
    targets: Sequence[AnalyzerLike] = (
        list_analyzer_classes() if analyzers is None else analyzers
    )
    results: dict[str, AnalyzerResult] = {}
    for analyzer in targets:
        results[analyzer.name] = execute_analyzer(analyzer, ctx, executor=executor)
    return results
