"""Discover trusted project analyzers and plan a submission's analyzer runs."""

from dataclasses import dataclass
from importlib import import_module
from inspect import isabstract
from math import isfinite
from pkgutil import iter_modules
from re import fullmatch

from . import __path__ as analyzer_path
from .base import AnalyzerContext, AnalyzerResult, BaseAnalyzer

_MIME_NAME = r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*"


@dataclass(frozen=True, slots=True)
class PlannedAnalyzer:
    analyzer: BaseAnalyzer
    skipped: AnalyzerResult | None = None


def discover_analyzers() -> tuple[BaseAnalyzer, ...]:
    """Load concrete analyzers from built-in modules in deterministic order."""
    by_name: dict[str, BaseAnalyzer] = {}
    registered_classes: set[type[BaseAnalyzer]] = set()
    for module_info in sorted(iter_modules(analyzer_path), key=lambda item: item.name):
        if module_info.ispkg or module_info.name.startswith("_"):
            continue
        module = import_module(f".{module_info.name}", package=__package__)
        for candidate in vars(module).values():
            if (
                not isinstance(candidate, type)
                or candidate.__module__ != module.__name__
                or not issubclass(candidate, BaseAnalyzer)
                or isabstract(candidate)
                or candidate in registered_classes
            ):
                continue
            analyzer = candidate()
            name = getattr(analyzer, "name", "")
            if name in {".", ".."} or not fullmatch(r"[a-z0-9_.-]{1,64}", name):
                raise ValueError(f"{candidate.__name__} has an invalid analyzer name")
            if name in by_name:
                raise ValueError(f"Duplicate analyzer name: {name}")
            if not analyzer.label.strip():
                raise ValueError(f"{name} must provide a label")
            supported_mimes = getattr(analyzer, "supported_mimes", None)
            if (
                not isinstance(supported_mimes, (frozenset, set, list, tuple))
                or not supported_mimes
                or any(
                    not isinstance(mime, str)
                    or not fullmatch(rf"{_MIME_NAME}/{_MIME_NAME}", mime)
                    for mime in supported_mimes
                )
            ):
                raise ValueError(
                    f"{name} must provide a non-empty collection of MIME types"
                )
            if not isfinite(analyzer.timeout) or analyzer.timeout <= 0:
                raise ValueError(f"{name} must have a positive finite timeout")
            by_name[name] = analyzer
            registered_classes.add(candidate)

    return tuple(by_name[name] for name in sorted(by_name))


def plan_analyzers(
    analyzers: tuple[BaseAnalyzer, ...], ctx: AnalyzerContext
) -> tuple[PlannedAnalyzer, ...]:
    """Mark ineligible analyzers as skipped without calling any plugin's run method."""
    plan = []
    for analyzer in analyzers:
        reason = analyzer.skip_reason(ctx)
        skipped = AnalyzerResult(status="skipped", summary=reason) if reason else None
        plan.append(PlannedAnalyzer(analyzer, skipped))
    return tuple(plan)
