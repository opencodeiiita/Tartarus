"""Tests for the analyzer contract, discovery and skip rules."""

from dataclasses import replace
from uuid import uuid4

import pytest

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.registry import discover_analyzers, run_analyzer


class Gated(BaseAnalyzer):
    name = "gated"
    label = "Gated"
    supported_mimes = frozenset({"image/png"})
    needs_password = True
    deep_only = True

    def run(self, ctx):
        return AnalyzerResult(status="nothing", summary="Ran.")


class Broken(BaseAnalyzer):
    name = "broken"
    label = "Broken"
    supported_mimes = frozenset({"image/*"})

    def run(self, ctx):
        raise RuntimeError(f"bad password {ctx.password}")


PLUGIN = """
from app.analyzers.base import BaseAnalyzer


class Plugin(BaseAnalyzer):
    name = {name!r}
    label = "Plugin"
    supported_mimes = frozenset({{"image/png"}})

    def run(self, ctx):
        pass


Alias = Plugin
"""


@pytest.fixture
def ctx(tmp_path):
    path = tmp_path / "a.png"
    path.write_bytes(b"12345")
    return AnalyzerContext(path, "image/png", tmp_path)


@pytest.fixture
def make_package(tmp_path, monkeypatch):
    def make(**modules):
        package = f"plugins_{uuid4().hex}"
        folder = tmp_path / package
        folder.mkdir()
        (folder / "__init__.py").write_text("")
        for module, name in modules.items():
            (folder / f"{module}.py").write_text(PLUGIN.format(name=name))
        monkeypatch.syspath_prepend(str(tmp_path))
        return package

    return make


def test_new_file_is_discovered_once_even_with_an_alias(make_package):
    assert list(discover_analyzers(make_package(one="one"))) == ["one"]


def test_duplicate_names_are_rejected(make_package):
    with pytest.raises(ValueError, match="Duplicate"):
        discover_analyzers(make_package(one="same", two="same"))


@pytest.mark.parametrize("name", ["", ".", "..", "Bad Name", "a" * 65])
def test_invalid_names_are_rejected(make_package, name):
    with pytest.raises(ValueError, match="invalid name"):
        discover_analyzers(make_package(one=name))


@pytest.mark.parametrize(
    ("changes", "status", "summary"),
    [
        ({"mime": "image/gif"}, "skipped", "Unsupported file type."),
        ({"deep": False}, "skipped", "Only runs in deep analysis."),
        ({"password": None}, "skipped", "Needs a password."),
        ({}, "nothing", "Ran."),
    ],
)
def test_skip_rules(ctx, changes, status, summary):
    eligible = replace(ctx, deep=True, password="pw")
    result = run_analyzer(Gated(), replace(eligible, **changes))
    assert (result.status, result.summary) == (status, summary)


def test_crash_becomes_error_without_leaking_the_password(ctx, caplog):
    secret = replace(ctx, password="s3cret")
    result = run_analyzer(Broken(), secret)
    assert result.status == "error"
    assert "s3cret" not in result.summary + caplog.text + repr(secret)


@pytest.mark.parametrize("content", [b"", b"12345"])
def test_file_size(ctx, content):
    ctx.path.write_bytes(content)
    result = run_analyzer(discover_analyzers()["file_size"], ctx)
    assert result.status == "found"
    assert result.meta == {"size_bytes": len(content)}


def test_file_size_missing_file(ctx):
    ctx.path.unlink()
    result = run_analyzer(discover_analyzers()["file_size"], ctx)
    assert result.status == "error"

def test_image_wildcard_skips_non_images(ctx):
    pdf = replace(ctx, mime="application/pdf")
    result = run_analyzer(discover_analyzers()["file_size"], pdf)
    assert result.status == "skipped"