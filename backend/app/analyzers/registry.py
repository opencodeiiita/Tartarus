"""Automatic discovery and selection of analyzer plugins."""

import inspect
import pkgutil
from importlib import import_module

from app.analyzers import __path__ as analyzer_path
from app.analyzers.base import AnalyzerContext, BaseAnalyzer


def discover_analyzers() -> dict[str, type[BaseAnalyzer]]:
    """Discover concrete analyzer classes in this package."""

    registry: dict[str, type[BaseAnalyzer]] = {}

    for module_info in sorted(
        pkgutil.iter_modules(analyzer_path),
        key=lambda item: item.name,
    ):
        if module_info.name.startswith("_"):
            continue

        if module_info.name in {"base", "registry"}:
            continue

        module = import_module(f"app.analyzers.{module_info.name}")

        for _, analyzer in inspect.getmembers(module, inspect.isclass):
            if analyzer.__module__ != module.__name__:
                continue

            if not issubclass(analyzer, BaseAnalyzer):
                continue

            if inspect.isabstract(analyzer):
                continue

            if analyzer.name in registry:
                raise ValueError(f"Duplicate analyzer: {analyzer.name}")

            registry[analyzer.name] = analyzer

    return registry


def select_analyzers(
    ctx: AnalyzerContext,
) -> list[type[BaseAnalyzer]]:
    """Select plugins compatible with the requested analysis."""

    selected = []

    for analyzer in discover_analyzers().values():
        if analyzer.deep_only and not ctx.deep:
            continue

        if ctx.mime not in analyzer.supported_mimes:
            continue

        selected.append(analyzer)

    return selected
