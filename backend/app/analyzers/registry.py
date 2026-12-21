"""Find analyzers and run them safely."""

import logging
import re
from importlib import import_module
from inspect import isabstract, isclass
from pkgutil import iter_modules

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer

logger = logging.getLogger(__name__)


def discover_analyzers(package: str = "app.analyzers") -> dict[str, BaseAnalyzer]:
    """Import every module in the package and return its analyzers by name."""
    found: dict[str, BaseAnalyzer] = {}
    paths = import_module(package).__path__
    for info in sorted(iter_modules(paths), key=lambda item: item.name):
        module = import_module(f"{package}.{info.name}")
        # A set, so one class bound to two variable names counts once.
        classes = {
            value
            for value in vars(module).values()
            if isclass(value)
            and issubclass(value, BaseAnalyzer)
            and value.__module__ == module.__name__
            and not isabstract(value)
        }
        for cls in sorted(classes, key=lambda item: item.__name__):
            _validate(cls)
            if cls.name in found:
                raise ValueError(f"Duplicate analyzer name: {cls.name}")
            found[cls.name] = cls()
    return found


def _validate(cls: type[BaseAnalyzer]) -> None:
    """Fail at startup, with a clear message, if an analyzer is misdeclared."""
    name = getattr(cls, "name", "")
    # Same pattern as ToolResult.tool. "." and ".." are unsafe as folder names.
    if not re.fullmatch(r"[a-z0-9_.-]{1,64}", name) or name in {".", ".."}:
        raise ValueError(f"{cls.__name__}: invalid name {name!r}")
    if not getattr(cls, "label", "").strip():
        raise ValueError(f"{cls.__name__}: label is missing")
    if not getattr(cls, "supported_mimes", None):
        raise ValueError(f"{cls.__name__}: supported_mimes is missing")
    if cls.timeout <= 0:
        raise ValueError(f"{cls.__name__}: timeout must be positive")


def run_analyzer(analyzer: BaseAnalyzer, ctx: AnalyzerContext) -> AnalyzerResult:
    """Skip or run one analyzer. A crash becomes an "error" result."""
    reason = analyzer.skip_reason(ctx)
    if reason:
        return AnalyzerResult(status="skipped", summary=reason)
    try:
        return analyzer.run(ctx)
    except Exception as exc:  # noqa: BLE001 - one bad plugin must not stop the rest
        # Log only the type: the message could contain the password.
        logger.error("Analyzer %s failed: %s", analyzer.name, type(exc).__name__)
        return AnalyzerResult(status="error", summary="The analyzer failed.")
