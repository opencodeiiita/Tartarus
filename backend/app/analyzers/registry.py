"""Discovery and selection of analyzer plugins."""

from importlib import import_module
from inspect import isabstract, isclass
from pkgutil import iter_modules

from app.analyzers.base import AnalyzerContext, BaseAnalyzer


def discover_analyzers(
    package_name: str = "app.analyzers",
) -> dict[str, type[BaseAnalyzer]]:
    """Discover concrete analyzer classes in the plugin package."""

    package = import_module(package_name)
    registry: dict[str, type[BaseAnalyzer]] = {}

    modules = sorted(
        iter_modules(package.__path__),
        key=lambda module: module.name,
    )

    for module_info in modules:
        if module_info.name.startswith("_"):
            continue

        if module_info.name in {"base", "registry"}:
            continue

        if module_info.ispkg:
            continue

        module = import_module(f"{package_name}.{module_info.name}")

        for candidate in vars(module).values():
            if not isclass(candidate):
                continue

            if candidate is BaseAnalyzer:
                continue

            if not issubclass(candidate, BaseAnalyzer):
                continue

            if isabstract(candidate):
                continue

            if candidate.__module__ != module.__name__:
                continue

            name = getattr(candidate, "name", None)
            label = getattr(candidate, "label", None)

            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"{candidate.__name__} has no valid name")

            if not isinstance(label, str) or not label.strip():
                raise ValueError(f"{candidate.__name__} has no valid label")

            if name in registry:
                if registry[name] is candidate:
                    continue

                raise ValueError(f"Duplicate analyzer name: {name}")

            registry[name] = candidate

    return registry


def skip_reason(
    analyzer: type[BaseAnalyzer],
    ctx: AnalyzerContext,
) -> str | None:
    """Return why an analyzer should be skipped, if applicable."""

    if analyzer.deep_only and not ctx.deep:
        return "Deep analysis is disabled"

    if analyzer.supported_mimes and ctx.mime not in analyzer.supported_mimes:
        return f"Unsupported MIME type: {ctx.mime}"

    return None


def select_analyzers(
    registry: dict[str, type[BaseAnalyzer]],
    ctx: AnalyzerContext,
) -> list[type[BaseAnalyzer]]:
    """Return analyzers eligible for the supplied context."""

    return [
        analyzer for analyzer in registry.values() if skip_reason(analyzer, ctx) is None
    ]
