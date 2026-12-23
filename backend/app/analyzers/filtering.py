"""Filtering, eligibility checks, and isolated execution for analyzers."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.registry import list_analyzer_classes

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


def execute_analyzer(analyzer: AnalyzerLike, ctx: AnalyzerContext) -> AnalyzerResult:
    """Run one analyzer if eligible, creating a fresh instance when given a class.

    Note:
        Uses ``ThreadPoolExecutor`` so the caller receives ``status='timeout'``
        promptly when ``analyzer.timeout`` elapses. Because Python cannot
        forcibly kill an arbitrary running thread, pure-Python analyzers should
        still respect timeouts cooperatively, and external CLI tools should use
        ``app.utils.runner.run_tool`` for OS-level process-group termination.
    """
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

    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(_run_analyzer_instance, analyzer, ctx)
    try:
        result = future.result(timeout=analyzer.timeout)
    except FuturesTimeoutError:
        future.cancel()
        pool.shutdown(wait=False, cancel_futures=True)
        logger.warning(
            "Analyzer %r timed out after %.2fs", analyzer.name, analyzer.timeout
        )
        return AnalyzerResult(
            status="timeout",
            summary=f"Analyzer timed out after {analyzer.timeout:g}s",
            meta={"timeout_seconds": analyzer.timeout},
        )
    except Exception as exc:  # noqa: BLE001 - isolate plugin failures without logging traceback/secrets
        pool.shutdown(wait=False)
        sanitized_message = _sanitize_exception_message(exc, ctx.password)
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
    else:
        pool.shutdown(wait=True)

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


def run_analyzers(
    ctx: AnalyzerContext,
    analyzers: Sequence[AnalyzerLike] | None = None,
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
        results[analyzer.name] = execute_analyzer(analyzer, ctx)
    return results
