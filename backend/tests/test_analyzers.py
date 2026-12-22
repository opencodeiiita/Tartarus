from dataclasses import replace
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from app.analyzers import registry
from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.file_size import FileSizeAnalyzer
from app.analyzers.registry import discover_analyzers, plan_analyzers


class GatedAnalyzer(BaseAnalyzer):
    name = "gated"
    label = "Gated"
    supported_mimes = frozenset({"image/png"})
    needs_password = True
    deep_only = True

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        pytest.fail("Planning should never execute an analyzer")


@pytest.fixture
def context(tmp_path: Path) -> AnalyzerContext:
    image_path = tmp_path / "upload.bin"
    image_path.write_bytes(b"test image data")
    return AnalyzerContext(image_path, "image/png", tmp_path / "results")


def test_discovery_finds_the_builtin_example():
    analyzers = {analyzer.name: analyzer for analyzer in discover_analyzers()}
    assert isinstance(analyzers["file_size"], FileSizeAnalyzer)


def test_discovery_registers_class_exposed_under_two_aliases_once(monkeypatch):
    module = ModuleType("app.analyzers.example")
    module.Plugin = type("Plugin", (GatedAnalyzer,), {"__module__": module.__name__})
    module.Alias = module.Plugin
    monkeypatch.setattr(
        registry,
        "iter_modules",
        lambda path: [SimpleNamespace(name="example", ispkg=False)],
    )
    monkeypatch.setattr(registry, "import_module", lambda name, package: module)

    (analyzer,) = discover_analyzers()

    assert type(analyzer) is module.Plugin


@pytest.mark.parametrize("name", [".", ".."])
def test_discovery_rejects_path_segments_as_names(monkeypatch, name):
    module = ModuleType("app.analyzers.example")
    module.Plugin = type(
        "Plugin", (GatedAnalyzer,), {"__module__": module.__name__, "name": name}
    )
    monkeypatch.setattr(
        registry,
        "iter_modules",
        lambda path: [SimpleNamespace(name="example", ispkg=False)],
    )
    monkeypatch.setattr(registry, "import_module", lambda name, package: module)

    with pytest.raises(ValueError, match="invalid analyzer name"):
        discover_analyzers()


def test_discovery_rejects_duplicate_names(monkeypatch):
    def duplicate_module(name):
        module = ModuleType(f"app.analyzers.{name}")
        module.Plugin = type(
            "Plugin", (GatedAnalyzer,), {"__module__": module.__name__}
        )
        return module

    modules = {name: duplicate_module(name) for name in ("one", "two")}
    monkeypatch.setattr(
        registry,
        "iter_modules",
        lambda path: [SimpleNamespace(name=name, ispkg=False) for name in modules],
    )
    monkeypatch.setattr(
        registry, "import_module", lambda name, package: modules[name[1:]]
    )

    with pytest.raises(ValueError, match="Duplicate analyzer name: gated"):
        discover_analyzers()


@pytest.mark.parametrize(
    "supported_mimes",
    ["image/png", b"image/png", frozenset(), ["image/png", 1], {"png"}],
)
def test_discovery_rejects_invalid_supported_mimes(monkeypatch, supported_mimes):
    module = ModuleType("app.analyzers.example")
    module.Plugin = type(
        "Plugin",
        (GatedAnalyzer,),
        {"__module__": module.__name__, "supported_mimes": supported_mimes},
    )
    monkeypatch.setattr(
        registry,
        "iter_modules",
        lambda path: [SimpleNamespace(name="example", ispkg=False)],
    )
    monkeypatch.setattr(registry, "import_module", lambda name, package: module)

    with pytest.raises(ValueError, match="non-empty collection of MIME types"):
        discover_analyzers()


@pytest.mark.parametrize(
    ("changes", "summary"),
    [
        ({"mime": "image/jpeg"}, "Unsupported image type."),
        ({}, "Requires deep analysis."),
        ({"deep": True, "password": ""}, "Requires a passphrase."),
        ({"deep": True, "password": "test-passphrase"}, None),
    ],
)
def test_plan_checks_mime_deep_and_passphrase(context, changes, summary):
    analyzer = GatedAnalyzer()
    ctx = replace(context, **changes)
    (entry,) = plan_analyzers((analyzer,), ctx)

    assert entry.analyzer is analyzer
    assert "test-passphrase" not in repr(ctx)
    if summary is None:
        assert entry.skipped is None
    else:
        assert entry.skipped == AnalyzerResult(status="skipped", summary=summary)


def test_file_size_reports_the_exact_byte_count(context):
    result = FileSizeAnalyzer().run(context)
    assert result.status == "found"
    assert result.meta == {"size_bytes": 15}
    assert result.files == []


def test_file_size_handles_missing_image(context):
    result = FileSizeAnalyzer().run(
        replace(context, image_path=context.image_path.with_name("missing.bin"))
    )
    assert result.status == "error"
    assert result.meta == {}
