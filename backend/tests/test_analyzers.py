"""Tests for analyzer contracts, discovery and filtering."""

from dataclasses import FrozenInstanceError
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.analyzers.base import (
    AnalyzerContext,
    AnalyzerResult,
    BaseAnalyzer,
)
from app.analyzers.file_size import FileSizeAnalyzer
from app.analyzers.registry import (
    discover_analyzers,
    select_analyzers,
    skip_reason,
)


@pytest.fixture
def ctx(tmp_path):
    file_path = tmp_path / "sample.png"
    file_path.write_bytes(b"sample data")

    return AnalyzerContext(
        file_path=file_path,
        result_dir=tmp_path,
        mime="image/png",
    )


class PngAnalyzer(BaseAnalyzer):
    name = "png_test"
    label = "PNG Test"
    supported_mimes = ("image/png",)

    def run(self, ctx):
        return AnalyzerResult(
            status="nothing",
            summary="PNG processed",
        )


class DeepAnalyzer(PngAnalyzer):
    name = "deep_test"
    label = "Deep Test"
    deep_only = True


def test_base_analyzer_is_abstract():
    with pytest.raises(TypeError):
        BaseAnalyzer()


@pytest.mark.parametrize(
    "status",
    ["found", "nothing", "error", "timeout", "skipped"],
)
def test_valid_result_statuses(status):
    result = AnalyzerResult(
        status=status,
        summary="Test result",
    )

    assert result.status == status


def test_invalid_result_status():
    with pytest.raises(ValidationError):
        AnalyzerResult(
            status="unknown",
            summary="Invalid status",
        )


def test_result_defaults_are_independent():
    first = AnalyzerResult(status="nothing", summary="First")
    second = AnalyzerResult(status="nothing", summary="Second")

    first.files.append("example.png")
    first.meta["size"] = 100

    assert second.files == []
    assert second.meta == {}


def test_context_is_immutable(ctx):
    with pytest.raises(FrozenInstanceError):
        ctx.deep = True


def test_password_not_in_context_repr(ctx):
    context = AnalyzerContext(
        file_path=ctx.file_path,
        result_dir=ctx.result_dir,
        mime=ctx.mime,
        password="secret-test-password",
    )

    assert "secret-test-password" not in repr(context)


def test_registry_discovers_file_size():
    registry = discover_analyzers()

    assert registry["file_size"] is FileSizeAnalyzer


def test_registry_discovery_is_repeatable():
    assert discover_analyzers() == discover_analyzers()


def test_matching_mime_is_selected(ctx):
    assert skip_reason(PngAnalyzer, ctx) is None


def test_unsupported_mime_is_skipped(ctx):
    context = AnalyzerContext(
        file_path=ctx.file_path,
        result_dir=ctx.result_dir,
        mime="image/jpeg",
    )

    assert skip_reason(PngAnalyzer, context) is not None


def test_unrestricted_mime_is_selected(ctx):
    assert skip_reason(FileSizeAnalyzer, ctx) is None


def test_deep_analyzer_skipped_by_default(ctx):
    assert skip_reason(DeepAnalyzer, ctx) is not None


def test_deep_analyzer_enabled(ctx):
    context = AnalyzerContext(
        file_path=ctx.file_path,
        result_dir=ctx.result_dir,
        mime=ctx.mime,
        deep=True,
    )

    assert skip_reason(DeepAnalyzer, context) is None


def test_deep_mode_does_not_override_mime(ctx):
    context = AnalyzerContext(
        file_path=ctx.file_path,
        result_dir=ctx.result_dir,
        mime="image/jpeg",
        deep=True,
    )

    assert skip_reason(DeepAnalyzer, context) is not None


def test_registry_filters_analyzers(ctx):
    registry = {
        "file_size": FileSizeAnalyzer,
        "png_test": PngAnalyzer,
        "deep_test": DeepAnalyzer,
    }

    selected = select_analyzers(registry, ctx)

    assert FileSizeAnalyzer in selected
    assert PngAnalyzer in selected
    assert DeepAnalyzer not in selected


def test_file_size_analyzer(ctx):
    result = FileSizeAnalyzer().run(ctx)

    assert result.status == "nothing"
    assert result.meta["size_bytes"] == 11
    assert result.files == []


def test_empty_file(ctx):
    ctx.file_path.write_bytes(b"")

    result = FileSizeAnalyzer().run(ctx)

    assert result.meta["size_bytes"] == 0


def test_missing_file(ctx):
    ctx.file_path.unlink()

    result = FileSizeAnalyzer().run(ctx)

    assert result.status == "error"


def test_directory_rejected(ctx):
    context = AnalyzerContext(
        file_path=ctx.result_dir,
        result_dir=ctx.result_dir,
        mime="image/png",
    )

    result = FileSizeAnalyzer().run(context)

    assert result.status == "error"


@pytest.fixture
def plugin_package(tmp_path, monkeypatch):
    name = f"test_plugins_{uuid4().hex}"
    directory = tmp_path / name
    directory.mkdir()

    (directory / "__init__.py").write_text(
        "",
        encoding="utf-8",
    )

    monkeypatch.syspath_prepend(str(tmp_path))

    return name, directory


def write_plugin(directory, module_name, plugin_name):
    source = f"""
from app.analyzers.base import BaseAnalyzer, AnalyzerResult

class ExampleAnalyzer(BaseAnalyzer):
    name = {plugin_name!r}
    label = "Example Analyzer"

    def run(self, ctx):
        return AnalyzerResult(
            status="nothing",
            summary="Example completed",
        )
"""

    (directory / f"{module_name}.py").write_text(
        source,
        encoding="utf-8",
    )


def test_new_plugin_without_registry_changes(plugin_package):
    package, directory = plugin_package

    write_plugin(directory, "example", "example_tool")

    registry = discover_analyzers(package)

    assert "example_tool" in registry


def test_discovery_order_is_deterministic(plugin_package):
    package, directory = plugin_package

    write_plugin(directory, "second", "second_tool")
    write_plugin(directory, "first", "first_tool")

    assert list(discover_analyzers(package)) == [
        "first_tool",
        "second_tool",
    ]


def test_duplicate_plugin_names_rejected(plugin_package):
    package, directory = plugin_package

    write_plugin(directory, "first", "duplicate")
    write_plugin(directory, "second", "duplicate")

    with pytest.raises(ValueError, match="Duplicate analyzer"):
        discover_analyzers(package)


def test_blank_plugin_name_rejected(plugin_package):
    package, directory = plugin_package

    write_plugin(directory, "invalid", "")

    with pytest.raises(ValueError, match="no valid name"):
        discover_analyzers(package)


def test_abstract_plugin_ignored(plugin_package):
    package, directory = plugin_package

    source = """
from app.analyzers.base import BaseAnalyzer

class AbstractPlugin(BaseAnalyzer):
    name = "abstract"
    label = "Abstract Plugin"
"""

    (directory / "abstract_plugin.py").write_text(
        source,
        encoding="utf-8",
    )

    assert discover_analyzers(package) == {}


def test_imported_plugin_ignored(plugin_package):
    package, directory = plugin_package

    (directory / "imports.py").write_text(
        "from app.analyzers.file_size import FileSizeAnalyzer\n",
        encoding="utf-8",
    )

    assert discover_analyzers(package) == {}


def test_aliased_plugin_registered_once(plugin_package):
    package, directory = plugin_package

    write_plugin(directory, "example", "example_tool")

    path = directory / "example.py"

    with path.open("a", encoding="utf-8") as file:
        file.write("\nAliasAnalyzer = ExampleAnalyzer\n")

    registry = discover_analyzers(package)

    assert list(registry) == ["example_tool"]
