"""Automatic discovery and registration for Tartarus analyzer plugins."""

from __future__ import annotations

import importlib
import logging
import pkgutil
from collections.abc import Callable
from pathlib import Path

from app.analyzers.base import BaseAnalyzer, validate_analyzer_class

logger = logging.getLogger(__name__)

_INTERNAL_MODULES: frozenset[str] = frozenset(
    {
        "__init__",
        "base",
        "filtering",
        "registry",
    }
)


class AnalyzerRegistrationError(ValueError):
    """Raised when an analyzer cannot be registered."""


class AnalyzerRegistry:
    """Registry storing validated analyzer classes and creating per-execution instances."""

    def __init__(self) -> None:
        self._analyzers: dict[str, type[BaseAnalyzer]] = {}

    def register[T: BaseAnalyzer](self, analyzer_cls: type[T]) -> type[T]:
        """Validate and register an analyzer class without sharing a global instance."""
        try:
            validate_analyzer_class(analyzer_cls)
        except (TypeError, ValueError) as exc:
            raise AnalyzerRegistrationError(str(exc)) from exc

        name = analyzer_cls.name
        existing = self._analyzers.get(name)
        if existing is not None:
            if existing is analyzer_cls:
                return analyzer_cls
            raise AnalyzerRegistrationError(
                f"Duplicate analyzer name {name!r}: "
                f"already registered by {existing.__name__}, "
                f"cannot register {analyzer_cls.__name__}"
            )

        self._analyzers[name] = analyzer_cls
        logger.debug("Registered analyzer %r (%s)", name, analyzer_cls.__name__)
        return analyzer_cls

    def get_class(self, name: str) -> type[BaseAnalyzer] | None:
        """Return a registered analyzer class by name, or ``None`` if not found."""
        return self._analyzers.get(name)

    def create(self, name: str) -> BaseAnalyzer | None:
        """Create and return a fresh analyzer instance by name, or ``None``."""
        analyzer_cls = self._analyzers.get(name)
        if analyzer_cls is None:
            return None
        return analyzer_cls()

    def get(self, name: str) -> BaseAnalyzer | None:
        """Return a fresh analyzer instance by name, or ``None`` if not found."""
        return self.create(name)

    def list_classes(self) -> list[type[BaseAnalyzer]]:
        """Return all registered analyzer classes in deterministic name order."""
        return [self._analyzers[name] for name in sorted(self._analyzers)]

    def list(self) -> list[BaseAnalyzer]:
        """Return fresh instances of all registered analyzers in deterministic order."""
        return [self._analyzers[name]() for name in sorted(self._analyzers)]

    def clear(self) -> None:
        """Remove all registered analyzers (primarily for isolated tests)."""
        self._analyzers.clear()


registry = AnalyzerRegistry()


def register_analyzer[T: BaseAnalyzer](
    analyzer_cls: type[T] | None = None,
    *,
    target_registry: AnalyzerRegistry | None = None,
) -> type[T] | Callable[[type[T]], type[T]]:
    """Class decorator that registers a ``BaseAnalyzer`` subclass."""
    dest = target_registry if target_registry is not None else registry

    def decorator(cls: type[T]) -> type[T]:
        registered = dest.register(cls)
        if target_registry is None:
            # Mark classes registered for the default registry so
            # discover_analyzers() can restore them after registry.clear()
            # even when the module is already cached in sys.modules.
            registered._tartarus_auto_register = True  # type: ignore[attr-defined]
        return registered

    if analyzer_cls is not None:
        return decorator(analyzer_cls)
    return decorator


def discover_analyzers(
    package_name: str = "app.analyzers",
    package_path: Path | None = None,
    *,
    target_registry: AnalyzerRegistry | None = None,
) -> list[str]:
    """Import all analyzer modules under ``package_name`` in deterministic order.

    Skips private modules (starting with ``_``) and core framework modules.
    Import errors are logged and re-raised so broken plugins are never hidden.
    Also re-registers ``@register_analyzer`` classes defined in already-cached
    modules so discovery remains idempotent and works after ``registry.clear()``.
    """
    if package_path is None:
        package_path = Path(__file__).resolve().parent

    dest = target_registry if target_registry is not None else registry

    module_names = sorted(
        info.name
        for info in pkgutil.iter_modules([str(package_path)])
        if not info.name.startswith("_") and info.name not in _INTERNAL_MODULES
    )

    imported: list[str] = []
    for module_name in module_names:
        full_name = f"{package_name}.{module_name}"
        try:
            module = importlib.import_module(full_name)
        except Exception:
            logger.exception("Failed to import analyzer module %s", full_name)
            raise

        for obj in vars(module).values():
            if (
                isinstance(obj, type)
                and issubclass(obj, BaseAnalyzer)
                and getattr(obj, "__module__", None) == module.__name__
                and getattr(obj, "_tartarus_auto_register", False)
            ):
                dest.register(obj)

        imported.append(full_name)

    return imported


def get_analyzer_class(name: str) -> type[BaseAnalyzer] | None:
    """Return a registered analyzer class from the default registry by name."""
    return registry.get_class(name)


def create_analyzer(name: str) -> BaseAnalyzer | None:
    """Create a fresh analyzer instance from the default registry by name."""
    return registry.create(name)


def get_analyzer(name: str) -> BaseAnalyzer | None:
    """Return a fresh analyzer instance from the default registry by name."""
    return registry.get(name)


def list_analyzer_classes() -> list[type[BaseAnalyzer]]:
    """Return all registered analyzer classes from the default registry."""
    return registry.list_classes()


def list_analyzers() -> list[BaseAnalyzer]:
    """Return fresh instances of all registered analyzers from the default registry."""
    return registry.list()
