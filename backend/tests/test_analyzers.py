"""Tests for analyzer contracts, discovery and selection."""

from pathlib import Path

import pytest
from PIL import Image

from app.analyzers.base import (
    AnalyzerContext,
    AnalyzerResult,
    BaseAnalyzer,
)
from app.analyzers.file_size import FileSizeAnalyzer
from app.analyzers.registry import (
    discover_analyzers,
    select_analyzers,
)


class DeepAnalyzer(BaseAnalyzer):
    name = "deep_example"
    label = "Deep Example"
    supported_mimes = ("image/png",)
    deep_only = True

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        return AnalyzerResult(
            status="nothing",
            summary="Example result",
        )


@pytest.fixture
def ctx(tmp_path: Path) -> AnalyzerContext:
    image_path = tmp_path / "sample.png"
    Image.new("RGB", (8, 8)).save(image_path)

    return AnalyzerContext(
        file_path=image_path,
        mime="image/png",
        output_dir=tmp_path,
    )


def test_base_analyzer_is_abstract():
    with pytest.raises(TypeError):
        BaseAnalyzer()


def test_result_defaults_are_independent():
    first = AnalyzerResult("found", "First")
    second = AnalyzerResult("nothing", "Second")

    first.files.append("example.txt")
    first.meta["size"] = 10

    assert second.files == []
    assert second.meta == {}
    assert second.output == ""


def test_discover_file_size_analyzer():
    registry = discover_analyzers()

    assert registry["file_size"] is FileSizeAnalyzer


def test_file_size_analyzer(ctx):
    result = FileSizeAnalyzer().run(ctx)
    expected = ctx.file_path.stat().st_size

    assert result.status == "found"
    assert result.meta["size_bytes"] == expected
    assert result.output == f"{expected} bytes"


def test_missing_file_returns_error(ctx):
    ctx.file_path.unlink()

    result = FileSizeAnalyzer().run(ctx)

    assert result.status == "error"


def test_empty_file_size(ctx):
    ctx.file_path.write_bytes(b"")

    result = FileSizeAnalyzer().run(ctx)

    assert result.status == "found"
    assert result.meta["size_bytes"] == 0


def test_matching_mime_is_selected(ctx):
    assert FileSizeAnalyzer in select_analyzers(ctx)


def test_unsupported_mime_is_skipped(ctx):
    unsupported = AnalyzerContext(
        file_path=ctx.file_path,
        mime="text/plain",
        output_dir=ctx.output_dir,
    )

    assert select_analyzers(unsupported) == []


@pytest.mark.parametrize("deep", [False, True])
def test_deep_mode_filtering(ctx, monkeypatch, deep):
    monkeypatch.setattr(
        "app.analyzers.registry.discover_analyzers",
        lambda: {
            "file_size": FileSizeAnalyzer,
            "deep_example": DeepAnalyzer,
        },
    )

    context = AnalyzerContext(
        file_path=ctx.file_path,
        mime=ctx.mime,
        output_dir=ctx.output_dir,
        deep=deep,
    )

    selected = select_analyzers(context)

    assert FileSizeAnalyzer in selected
    assert (DeepAnalyzer in selected) == deep


def test_password_is_hidden_from_repr(ctx):
    context = AnalyzerContext(
        file_path=ctx.file_path,
        mime=ctx.mime,
        output_dir=ctx.output_dir,
        password="test-secret",
    )

    assert "test-secret" not in repr(context)


def test_new_plugin_is_discovered(tmp_path, monkeypatch):
    plugin = tmp_path / "extra_plugin.py"
    plugin.write_text(
        """
from app.analyzers.base import BaseAnalyzer, AnalyzerResult

class ExtraAnalyzer(BaseAnalyzer):
    name = "extra"
    label = "Extra Analyzer"
    supported_mimes = ("image/png",)

    def run(self, ctx):
        return AnalyzerResult("nothing", "Example")
""",
        encoding="utf-8",
    )

    import app.analyzers as package

    monkeypatch.setattr(package, "__path__", [*package.__path__, str(tmp_path)])
    monkeypatch.setattr(
        "app.analyzers.registry.analyzer_path",
        package.__path__,
    )

    try:
        registry = discover_analyzers()
        assert "extra" in registry
        assert "file_size" in registry
    finally:
        import sys

        sys.modules.pop("app.analyzers.extra_plugin", None)
        if hasattr(package, "extra_plugin"):
            delattr(package, "extra_plugin")


def test_duplicate_analyzer_names_are_rejected(tmp_path, monkeypatch):
    plugin = tmp_path / "duplicate_plugin.py"
    plugin.write_text(
        """
from app.analyzers.base import BaseAnalyzer, AnalyzerResult

class DuplicateAnalyzer(BaseAnalyzer):
    name = "file_size"
    label = "Duplicate"
    supported_mimes = ("image/png",)

    def run(self, ctx):
        return AnalyzerResult("nothing", "Example")
""",
        encoding="utf-8",
    )

    import app.analyzers as package

    monkeypatch.setattr(package, "__path__", [*package.__path__, str(tmp_path)])
    monkeypatch.setattr(
        "app.analyzers.registry.analyzer_path",
        package.__path__,
    )

    try:
        with pytest.raises(ValueError, match="Duplicate analyzer"):
            discover_analyzers()
    finally:
        import sys

        sys.modules.pop("app.analyzers.duplicate_plugin", None)
        if hasattr(package, "duplicate_plugin"):
            delattr(package, "duplicate_plugin")
