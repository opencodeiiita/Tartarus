"""Tests for the analyzer plugin contract, registry, filtering, and execution."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.analyzers import (
    VALID_ANALYZER_STATUSES,
    AnalyzerContext,
    AnalyzerExecutor,
    AnalyzerRegistrationError,
    AnalyzerRegistry,
    AnalyzerResult,
    BaseAnalyzer,
    check_eligibility,
    create_analyzer,
    discover_analyzers,
    execute_analyzer,
    get_analyzer,
    get_analyzer_class,
    list_analyzer_classes,
    list_analyzers,
    mime_matches,
    register_analyzer,
    run_analyzers,
    select_analyzers,
)
from app.analyzers.file_size import FileSizeAnalyzer, format_file_size

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_context(
    file_path: Path,
    mime: str = "image/png",
    **overrides: Any,
) -> AnalyzerContext:
    data: dict[str, Any] = {
        "file_path": file_path,
        "mime": mime,
        "filename": file_path.name,
    }
    data.update(overrides)
    return AnalyzerContext(**data)


class _PngAnalyzer(BaseAnalyzer):
    name = "png_test"
    label = "PNG Test"
    supported_mimes = ("image/png",)
    deep_only = False
    timeout = 2.0

    def __init__(self) -> None:
        self.calls = 0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        self.calls += 1
        return AnalyzerResult(status="found", summary="png ok")


class _DeepJpegAnalyzer(BaseAnalyzer):
    name = "deep_jpeg_test"
    label = "Deep JPEG Test"
    supported_mimes = ("image/jpeg",)
    deep_only = True
    timeout = 2.0

    def __init__(self) -> None:
        self.calls = 0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        self.calls += 1
        return AnalyzerResult(status="nothing", summary="no jpeg secrets")


# ---------------------------------------------------------------------------
# Base contract tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", VALID_ANALYZER_STATUSES)
def test_analyzer_result_accepts_all_valid_statuses(status: str) -> None:
    result = AnalyzerResult(status=status)  # type: ignore[arg-type]
    assert result.status == status


def test_analyzer_result_defaults_and_types() -> None:
    result = AnalyzerResult(status="nothing")

    assert result.summary == ""
    assert result.output == ""
    assert result.files == []
    assert result.meta == {}


def test_analyzer_result_rejects_invalid_status() -> None:
    with pytest.raises(ValidationError):
        AnalyzerResult(status="ok")  # type: ignore[arg-type]


def test_analyzer_result_rejects_blank_file_paths() -> None:
    with pytest.raises(ValidationError):
        AnalyzerResult(status="found", files=["   "])


def test_analyzer_result_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        AnalyzerResult(status="nothing", unexpected="value")  # type: ignore[call-arg]


def test_analyzer_context_normalizes_path_and_mime(tmp_path: Path) -> None:
    ctx = AnalyzerContext(
        file_path=str(tmp_path / "sample.png"),  # type: ignore[arg-type]
        mime="  IMAGE/PNG ",
    )

    assert isinstance(ctx.file_path, Path)
    assert ctx.mime == "image/png"
    assert ctx.deep is False
    assert ctx.password is None
    assert ctx.work_dir is None


# ---------------------------------------------------------------------------
# Registry and discovery tests
# ---------------------------------------------------------------------------


def test_discover_analyzers_finds_file_size_deterministically() -> None:
    from app.analyzers.registry import registry

    imported_first = discover_analyzers()
    imported_second = discover_analyzers()

    assert "app.analyzers.file_size" in imported_first
    assert imported_first == imported_second
    assert isinstance(get_analyzer("file_size"), FileSizeAnalyzer)
    assert isinstance(create_analyzer("file_size"), FileSizeAnalyzer)
    assert create_analyzer("file_size") is not create_analyzer("file_size")
    assert get_analyzer_class("file_size") is FileSizeAnalyzer
    assert FileSizeAnalyzer in list_analyzer_classes()
    names = [analyzer.name for analyzer in list_analyzers()]
    assert names == sorted(names)
    assert len(names) == len(set(names))
    assert registry.get_class("file_size") is FileSizeAnalyzer


def test_discover_clear_discover_restores_registrations() -> None:
    from app.analyzers.registry import registry

    discover_analyzers()
    initial_classes = list_analyzer_classes()
    assert FileSizeAnalyzer in initial_classes

    registry.clear()
    assert list_analyzer_classes() == []
    assert get_analyzer_class("file_size") is None

    discover_analyzers()
    restored_classes = list_analyzer_classes()
    assert restored_classes == initial_classes
    assert get_analyzer_class("file_size") is FileSizeAnalyzer

    # Repeated discovery without clearing remains idempotent with no duplicates.
    discover_analyzers()
    assert list_analyzer_classes() == initial_classes


def test_registry_register_and_retrieve() -> None:
    local_registry = AnalyzerRegistry()

    @register_analyzer(target_registry=local_registry)
    class SampleAnalyzer(BaseAnalyzer):
        name = "sample_tool"
        label = "Sample Tool"
        supported_mimes = ("image/png",)

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            return AnalyzerResult(status="nothing")

    assert local_registry.get_class("sample_tool") is SampleAnalyzer
    first = local_registry.create("sample_tool")
    second = local_registry.get("sample_tool")
    assert isinstance(first, SampleAnalyzer)
    assert isinstance(second, SampleAnalyzer)
    assert first is not second
    assert local_registry.get("missing") is None
    assert local_registry.get_class("missing") is None
    assert local_registry.list_classes() == [SampleAnalyzer]
    assert [a.name for a in local_registry.list()] == ["sample_tool"]


def test_registry_same_class_is_idempotent_but_duplicate_name_raises() -> None:
    local_registry = AnalyzerRegistry()
    local_registry.register(_PngAnalyzer)
    # Re-registering the exact same class should succeed idempotently.
    local_registry.register(_PngAnalyzer)

    class ConflictingAnalyzer(BaseAnalyzer):
        name = "png_test"
        label = "Conflicting"
        supported_mimes = ("image/png",)

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            return AnalyzerResult(status="nothing")

    with pytest.raises(AnalyzerRegistrationError, match="Duplicate analyzer name"):
        local_registry.register(ConflictingAnalyzer)


@pytest.mark.parametrize(
    "bad_cls",
    [
        object,
        type("IncompleteAnalyzer", (BaseAnalyzer,), {"name": "inc", "label": "Inc"}),
        type(
            "InvalidNameAnalyzer",
            (BaseAnalyzer,),
            {
                "name": "Bad Name!",
                "label": "Bad",
                "run": lambda self, ctx: AnalyzerResult(status="nothing"),
            },
        ),
        type(
            "BlankLabelAnalyzer",
            (BaseAnalyzer,),
            {
                "name": "valid_name",
                "label": "   ",
                "run": lambda self, ctx: AnalyzerResult(status="nothing"),
            },
        ),
        type(
            "BadTimeoutAnalyzer",
            (BaseAnalyzer,),
            {
                "name": "bad_timeout",
                "label": "Bad Timeout",
                "timeout": 0,
                "run": lambda self, ctx: AnalyzerResult(status="nothing"),
            },
        ),
        type(
            "NanTimeoutAnalyzer",
            (BaseAnalyzer,),
            {
                "name": "nan_timeout",
                "label": "NaN Timeout",
                "timeout": float("nan"),
                "run": lambda self, ctx: AnalyzerResult(status="nothing"),
            },
        ),
        type(
            "InfTimeoutAnalyzer",
            (BaseAnalyzer,),
            {
                "name": "inf_timeout",
                "label": "Inf Timeout",
                "timeout": float("inf"),
                "run": lambda self, ctx: AnalyzerResult(status="nothing"),
            },
        ),
        type(
            "NegInfTimeoutAnalyzer",
            (BaseAnalyzer,),
            {
                "name": "neg_inf_timeout",
                "label": "Neg Inf Timeout",
                "timeout": float("-inf"),
                "run": lambda self, ctx: AnalyzerResult(status="nothing"),
            },
        ),
        type(
            "BadMimesAnalyzer",
            (BaseAnalyzer,),
            {
                "name": "bad_mimes",
                "label": "Bad Mimes",
                "supported_mimes": "image/png",
                "run": lambda self, ctx: AnalyzerResult(status="nothing"),
            },
        ),
        type(
            "NonStrMimeElementAnalyzer",
            (BaseAnalyzer,),
            {
                "name": "non_str_mime",
                "label": "Non Str Mime",
                "supported_mimes": (123,),
                "run": lambda self, ctx: AnalyzerResult(status="nothing"),
            },
        ),
        type(
            "EmptyMimeElementAnalyzer",
            (BaseAnalyzer,),
            {
                "name": "empty_mime",
                "label": "Empty Mime",
                "supported_mimes": ("",),
                "run": lambda self, ctx: AnalyzerResult(status="nothing"),
            },
        ),
        type(
            "WhitespaceMimeElementAnalyzer",
            (BaseAnalyzer,),
            {
                "name": "ws_mime",
                "label": "Whitespace Mime",
                "supported_mimes": ("image / png",),
                "run": lambda self, ctx: AnalyzerResult(status="nothing"),
            },
        ),
    ],
)
def test_registry_rejects_invalid_analyzers(bad_cls: type[Any]) -> None:
    local_registry = AnalyzerRegistry()
    with pytest.raises(AnalyzerRegistrationError):
        local_registry.register(bad_cls)


def test_discover_analyzers_discovers_new_plugin_and_surfaces_import_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.analyzers.registry import registry

    pkg_dir = tmp_path / "dummy_plugins"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "alpha_plugin.py").write_text(
        "from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer\n"
        "from app.analyzers.registry import register_analyzer\n\n"
        "@register_analyzer\n"
        "class AlphaPluginAnalyzer(BaseAnalyzer):\n"
        "    name = 'alpha_plugin'\n"
        "    label = 'Alpha Plugin'\n"
        "    supported_mimes = ('image/png',)\n\n"
        "    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:\n"
        "        return AnalyzerResult(status='found', summary='alpha ok')\n",
        encoding="utf-8",
    )
    (pkg_dir / "_private.py").write_text(
        "raise RuntimeError('should not be imported')\n", encoding="utf-8"
    )

    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        imported = discover_analyzers(
            package_name="dummy_plugins", package_path=pkg_dir
        )
        assert imported == ["dummy_plugins.alpha_plugin"]

        registered = get_analyzer("alpha_plugin")
        assert isinstance(registered, BaseAnalyzer)
        assert registered.label == "Alpha Plugin"

        (pkg_dir / "broken_plugin.py").write_text(
            "raise RuntimeError('broken plugin')\n", encoding="utf-8"
        )
        with pytest.raises(RuntimeError, match="broken plugin"):
            discover_analyzers(package_name="dummy_plugins", package_path=pkg_dir)
    finally:
        registry._analyzers.pop("alpha_plugin", None)
        for mod_name in list(sys.modules):
            if mod_name == "dummy_plugins" or mod_name.startswith("dummy_plugins."):
                sys.modules.pop(mod_name, None)


# ---------------------------------------------------------------------------
# Filtering and eligibility tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("supported", "file_mime", "expected"),
    [
        (("image/png",), "image/png", True),
        (("image/png",), "IMAGE/PNG; charset=utf-8", True),
        (("image/*",), "image/jpeg", True),
        (("*/*",), "application/octet-stream", True),
        (("image/png",), "image/jpeg", False),
        ((), "image/png", False),
        (("image/png",), "not-a-mime", False),
        (("image/png",), "image/*", False),
        (("image/png",), "image / png", False),
        (("image/png",), "image/ png", False),
        (("image/png",), "image /png", False),
        (("image/png",), "image/p ng", False),
    ],
)
def test_mime_matches(
    supported: tuple[str, ...], file_mime: str, expected: bool
) -> None:
    assert mime_matches(supported, file_mime) is expected


def test_deep_only_and_normal_filtering(tmp_path: Path) -> None:
    png_analyzer = _PngAnalyzer()
    deep_jpeg = _DeepJpegAnalyzer()

    # Normal mode with PNG: png_analyzer eligible, deep_jpeg skipped (deep_only)
    res_normal_png = select_analyzers(
        [png_analyzer, deep_jpeg], mime="image/png", deep=False
    )
    assert res_normal_png.eligible == [png_analyzer]
    assert [s.analyzer for s in res_normal_png.skipped] == [deep_jpeg]

    # Deep mode with JPEG: deep_jpeg eligible, png_analyzer skipped (MIME mismatch)
    res_deep_jpeg = select_analyzers(
        [png_analyzer, deep_jpeg], mime="image/jpeg", deep=True
    )
    assert res_deep_jpeg.eligible == [deep_jpeg]
    assert [s.analyzer for s in res_deep_jpeg.skipped] == [png_analyzer]

    # Normal analyzer remains eligible in both deep=False and deep=True
    assert check_eligibility(png_analyzer, mime="image/png", deep=False).eligible
    assert check_eligibility(png_analyzer, mime="image/png", deep=True).eligible


def test_ineligible_analyzers_are_not_executed(tmp_path: Path) -> None:
    sample = tmp_path / "sample.png"
    sample.write_bytes(b"png")

    png_analyzer = _PngAnalyzer()
    deep_jpeg = _DeepJpegAnalyzer()

    results = run_analyzers(
        make_context(sample, mime="image/png", deep=False),
        [png_analyzer, deep_jpeg],
    )

    assert results["png_test"].status == "found"
    assert png_analyzer.calls == 1
    assert results["deep_jpeg_test"].status == "skipped"
    assert "deep=True" in results["deep_jpeg_test"].summary
    assert deep_jpeg.calls == 0


# ---------------------------------------------------------------------------
# Example analyzer (FileSizeAnalyzer) tests
# ---------------------------------------------------------------------------


def test_file_size_analyzer_normal_file(tmp_path: Path) -> None:
    sample = tmp_path / "image.png"
    payload = b"x" * 2048
    sample.write_bytes(payload)

    analyzer = FileSizeAnalyzer()
    result = analyzer.run(make_context(sample, mime="image/png"))

    assert result.status == "found"
    assert result.meta["size_bytes"] == 2048
    assert result.meta["human_size"] == "2.00 KiB"
    assert "2.00 KiB" in result.summary
    assert "2048 bytes" in result.summary


def test_file_size_analyzer_empty_file(tmp_path: Path) -> None:
    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")

    analyzer = FileSizeAnalyzer()
    result = analyzer.run(make_context(empty, mime="image/png"))

    assert result.status == "found"
    assert result.meta["size_bytes"] == 0
    assert result.meta["human_size"] == "0 B"


def test_file_size_analyzer_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.png"

    analyzer = FileSizeAnalyzer()
    result = analyzer.run(make_context(missing, mime="image/png"))

    assert result.status == "error"
    assert result.meta["error"] == "file_not_found"
    assert "File not found" in result.summary


def test_file_size_analyzer_inaccessible_or_non_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    analyzer = FileSizeAnalyzer()

    # Directory instead of regular file
    dir_result = analyzer.run(make_context(tmp_path, mime="image/png"))
    assert dir_result.status == "error"
    assert dir_result.meta["error"] == "not_a_file"

    # Simulated OS permission failure on stat()
    target = tmp_path / "secret.png"
    target.write_bytes(b"123")

    def raise_permission_error(self: Path) -> Any:
        raise PermissionError("Access denied")

    monkeypatch.setattr(Path, "stat", raise_permission_error)
    perm_result = analyzer.run(make_context(target, mime="image/png"))
    assert perm_result.status == "error"
    assert perm_result.meta["error"] == "PermissionError"


def test_format_file_size_units() -> None:
    assert format_file_size(512) == "512 B"
    assert format_file_size(1024) == "1.00 KiB"
    assert format_file_size(1024 * 1024) == "1.00 MiB"


# ---------------------------------------------------------------------------
# Error handling and timeout tests
# ---------------------------------------------------------------------------


def test_execute_analyzer_isolates_exceptions_and_timeouts(tmp_path: Path) -> None:
    sample = tmp_path / "sample.png"
    sample.write_bytes(b"data")
    ctx = make_context(sample, mime="image/png")

    class CrashingAnalyzer(BaseAnalyzer):
        name = "crashing"
        label = "Crashing"
        supported_mimes = ("image/png",)

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            raise ValueError("boom")

    class SlowAnalyzer(BaseAnalyzer):
        name = "slow"
        label = "Slow"
        supported_mimes = ("image/png",)
        timeout = 0.05

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            time.sleep(0.3)
            return AnalyzerResult(status="found")

    class InvalidReturnAnalyzer(BaseAnalyzer):
        name = "invalid_return"
        label = "Invalid Return"
        supported_mimes = ("image/png",)

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            return "not-an-analyzer-result"  # type: ignore[return-value]

    healthy = FileSizeAnalyzer()
    results = run_analyzers(
        ctx,
        [CrashingAnalyzer(), SlowAnalyzer(), InvalidReturnAnalyzer(), healthy],
    )

    assert results["crashing"].status == "error"
    assert results["crashing"].meta["exception_type"] == "ValueError"
    assert "boom" in results["crashing"].summary

    assert results["slow"].status == "timeout"
    assert results["slow"].meta["timeout_seconds"] == 0.05

    assert results["invalid_return"].status == "error"
    assert results["invalid_return"].meta["returned_type"] == "str"

    # Healthy analyzer still succeeds cleanly without corruption.
    assert results["file_size"].status == "found"
    assert results["file_size"].meta["size_bytes"] == 4


def test_execute_analyzer_returns_skipped_for_ineligible(tmp_path: Path) -> None:
    sample = tmp_path / "sample.png"
    sample.write_bytes(b"data")
    deep_jpeg = _DeepJpegAnalyzer()

    result = execute_analyzer(deep_jpeg, make_context(sample, mime="image/png", deep=False))
    assert result.status == "skipped"
    assert deep_jpeg.calls == 0


def test_needs_password_skips_when_missing_and_never_exposes_secret(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    sample = tmp_path / "sample.png"
    sample.write_bytes(b"data")
    secret = "ultra-secret-pass-999"

    class PasswordAnalyzer(BaseAnalyzer):
        name = "pw_tool"
        label = "Password Tool"
        supported_mimes = ("image/png",)
        needs_password = True

        def __init__(self) -> None:
            self.calls = 0

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            self.calls += 1
            return AnalyzerResult(status="found", summary="unlocked")

    analyzer = PasswordAnalyzer()

    skipped_none = execute_analyzer(
        analyzer, make_context(sample, mime="image/png", password=None)
    )
    assert skipped_none.status == "skipped"
    assert "password" in skipped_none.summary.lower()
    assert analyzer.calls == 0

    skipped_empty = execute_analyzer(
        analyzer, make_context(sample, mime="image/png", password="")
    )
    assert skipped_empty.status == "skipped"
    assert analyzer.calls == 0

    with caplog.at_level("DEBUG", logger="app.analyzers"):
        ok_result = execute_analyzer(
            analyzer, make_context(sample, mime="image/png", password=secret)
        )
    assert ok_result.status == "found"
    assert analyzer.calls == 1
    assert secret not in ok_result.summary
    assert secret not in ok_result.output
    assert secret not in caplog.text


# ---------------------------------------------------------------------------
# Per-execution instance lifecycle & concurrency tests
# ---------------------------------------------------------------------------


def test_concurrent_executions_receive_isolated_instances(tmp_path: Path) -> None:
    import threading
    from concurrent.futures import ThreadPoolExecutor

    local_registry = AnalyzerRegistry()
    barrier = threading.Barrier(2, timeout=5.0)

    @register_analyzer(target_registry=local_registry)
    class StatefulAnalyzer(BaseAnalyzer):
        name = "stateful_test"
        label = "Stateful Test"
        supported_mimes = ("image/png",)
        timeout = 5.0

        def __init__(self) -> None:
            self.seen_filenames: list[str] = []
            self.last_filename: str | None = None

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            # Deliberately mutate instance state and synchronize both threads
            # so any shared instance would leak across concurrent uploads.
            self.seen_filenames.append(ctx.filename)
            self.last_filename = ctx.filename
            barrier.wait()
            return AnalyzerResult(
                status="found",
                summary=f"processed {self.last_filename}",
                meta={
                    "instance_id": id(self),
                    "seen_filenames": list(self.seen_filenames),
                    "last_filename": self.last_filename,
                },
            )

    file_a = tmp_path / "upload_a.png"
    file_b = tmp_path / "upload_b.png"
    file_a.write_bytes(b"a")
    file_b.write_bytes(b"b")

    ctx_a = make_context(file_a, mime="image/png")
    ctx_b = make_context(file_b, mime="image/png")

    cls = local_registry.get_class("stateful_test")
    assert cls is StatefulAnalyzer

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_a = pool.submit(run_analyzers, ctx_a, local_registry.list_classes())
        fut_b = pool.submit(run_analyzers, ctx_b, local_registry.list_classes())
        res_a = fut_a.result(timeout=5.0)["stateful_test"]
        res_b = fut_b.result(timeout=5.0)["stateful_test"]

    assert res_a.status == "found"
    assert res_b.status == "found"
    assert res_a.meta["instance_id"] != res_b.meta["instance_id"]
    assert res_a.meta["seen_filenames"] == ["upload_a.png"]
    assert res_b.meta["seen_filenames"] == ["upload_b.png"]
    assert res_a.meta["last_filename"] == "upload_a.png"
    assert res_b.meta["last_filename"] == "upload_b.png"


def test_run_analyzers_uses_fresh_registered_classes_by_default(tmp_path: Path) -> None:
    sample = tmp_path / "sample.png"
    sample.write_bytes(b"hello")
    discover_analyzers()

    results = run_analyzers(make_context(sample, mime="image/png"))
    assert "file_size" in results
    assert results["file_size"].status == "found"
    assert results["file_size"].meta["size_bytes"] == 5


def test_execute_analyzer_redacts_password_from_exceptions_and_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    sample = tmp_path / "sample.png"
    sample.write_bytes(b"data")
    secret = "super-secret-test-123"

    class LeakingExceptionAnalyzer(BaseAnalyzer):
        name = "leaking_pw"
        label = "Leaking Password"
        supported_mimes = ("image/png",)
        needs_password = True

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            raise RuntimeError(
                f"tool rejected passphrase {ctx.password!r} "
                f"(retry with {ctx.password} failed)"
            )

    ctx = make_context(sample, mime="image/png", password=secret)
    with caplog.at_level("DEBUG", logger="app.analyzers"):
        result = execute_analyzer(LeakingExceptionAnalyzer, ctx)

    assert result.status == "error"
    assert result.meta["exception_type"] == "RuntimeError"
    assert result.summary.count("[REDACTED]") == 2
    assert secret not in result.summary
    assert secret not in result.output
    assert secret not in str(result.meta)

    assert secret not in caplog.text
    assert "leaking_pw" in caplog.text
    assert "RuntimeError" in caplog.text


# ---------------------------------------------------------------------------
# Bounded concurrency, cooperative cancellation, and TimeoutError tests
# ---------------------------------------------------------------------------


def test_plugin_raising_timeout_error_returns_error_not_timeout(tmp_path: Path) -> None:
    sample = tmp_path / "sample.png"
    sample.write_bytes(b"data")

    class PluginTimeoutErrorAnalyzer(BaseAnalyzer):
        name = "plugin_timeout_error"
        label = "Plugin TimeoutError"
        supported_mimes = ("image/png",)
        timeout = 5.0

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            raise TimeoutError("upstream socket timed out")

    result = execute_analyzer(
        PluginTimeoutErrorAnalyzer, make_context(sample, mime="image/png")
    )

    assert result.status == "error"
    assert result.meta["exception_type"] == "TimeoutError"
    assert "upstream socket timed out" in result.summary


def test_bounded_executor_retains_slot_until_timed_out_task_finishes(
    tmp_path: Path,
) -> None:
    import threading

    sample = tmp_path / "sample.png"
    sample.write_bytes(b"data")

    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    observed_cancel = threading.Event()
    late_side_effect: list[str] = []

    class BlockingAnalyzer(BaseAnalyzer):
        name = "blocking"
        label = "Blocking"
        supported_mimes = ("image/png",)
        timeout = 0.05

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            started.set()
            # Wait until released by the test (simulating slow work),
            # then check cooperative cancellation before side effects.
            release.wait(timeout=5.0)
            if ctx.is_cancelled:
                observed_cancel.set()
            else:
                late_side_effect.append("should_not_happen")
            finished.set()
            return AnalyzerResult(status="found", summary="late success")

    executor = AnalyzerExecutor(max_workers=1)
    try:
        timeout_result = execute_analyzer(
            BlockingAnalyzer,
            make_context(sample, mime="image/png"),
            executor=executor,
        )
        assert timeout_result.status == "timeout"
        assert started.wait(timeout=2.0)

        # Timed-out task is still running, so it retains its capacity slot.
        assert executor.in_flight == 1

        # New execution while saturated fails predictably with capacity_exhausted.
        saturated_result = execute_analyzer(
            FileSizeAnalyzer,
            make_context(sample, mime="image/png"),
            executor=executor,
        )
        assert saturated_result.status == "error"
        assert saturated_result.meta["error"] == "capacity_exhausted"
        assert executor.in_flight == 1

        # Release the timed-out worker; it observes cancellation and frees slot.
        release.set()
        assert finished.wait(timeout=2.0)
        assert observed_cancel.is_set()
        assert late_side_effect == []
        # Returned timeout_result remains unchanged ("timeout", not "found").
        assert timeout_result.status == "timeout"

        # Wait briefly for done_callback to decrement in_flight on the worker thread.
        deadline = time.monotonic() + 2.0
        while executor.in_flight != 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert executor.in_flight == 0

        # Capacity is now available again for normal execution.
        ok_result = execute_analyzer(
            FileSizeAnalyzer,
            make_context(sample, mime="image/png"),
            executor=executor,
        )
        assert ok_result.status == "found"
        assert executor.in_flight == 0
    finally:
        release.set()
        executor.shutdown(wait=True)


def test_multiple_timed_out_analyzers_never_exceed_max_workers(tmp_path: Path) -> None:
    import threading

    sample = tmp_path / "sample.png"
    sample.write_bytes(b"data")

    release = threading.Event()
    all_started = threading.Barrier(3, timeout=5.0)  # 2 workers + test thread

    class SlowWorkerAnalyzer(BaseAnalyzer):
        name = "slow_worker"
        label = "Slow Worker"
        supported_mimes = ("image/png",)
        timeout = 0.05

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            all_started.wait()
            release.wait(timeout=5.0)
            return AnalyzerResult(status="found")

    executor = AnalyzerExecutor(max_workers=2)
    try:
        res1 = execute_analyzer(
            SlowWorkerAnalyzer, make_context(sample, mime="image/png"), executor=executor
        )
        res2 = execute_analyzer(
            SlowWorkerAnalyzer, make_context(sample, mime="image/png"), executor=executor
        )
        assert res1.status == "timeout"
        assert res2.status == "timeout"
        all_started.wait()
        assert executor.in_flight == 2

        # Third request cannot exceed max_workers=2.
        res3 = execute_analyzer(
            SlowWorkerAnalyzer, make_context(sample, mime="image/png"), executor=executor
        )
        assert res3.status == "error"
        assert res3.meta["error"] == "capacity_exhausted"
        assert executor.in_flight == 2
    finally:
        release.set()
        executor.shutdown(wait=True)

    assert executor.in_flight == 0


def test_capacity_released_on_submission_failure_and_pre_exec_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import Future

    sample = tmp_path / "sample.png"
    sample.write_bytes(b"data")

    # 1. Submission failure releases permit cleanly.
    executor = AnalyzerExecutor(max_workers=1)
    try:
        def failing_submit(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("pool submit failed")

        monkeypatch.setattr(executor._pool, "submit", failing_submit)
        fail_res = execute_analyzer(
            FileSizeAnalyzer, make_context(sample, mime="image/png"), executor=executor
        )
        assert fail_res.status == "error"
        assert fail_res.meta["error"] == "submission_failed"
        assert executor.in_flight == 0
    finally:
        executor.shutdown(wait=True)

    # 2. Pre-execution cancellation (future.cancel() == True) releases permit once.
    executor2 = AnalyzerExecutor(max_workers=1)
    try:
        pending_future: Future[AnalyzerResult] = Future()
        monkeypatch.setattr(executor2._pool, "submit", lambda *_a, **_kw: pending_future)
        monkeypatch.setattr(
            "app.analyzers.filtering.wait",
            lambda futs, timeout=None: (set(), set(futs)),
        )

        cancel_res = execute_analyzer(
            FileSizeAnalyzer, make_context(sample, mime="image/png"), executor=executor2
        )
        assert cancel_res.status == "timeout"
        assert pending_future.cancelled()
        assert executor2.in_flight == 0
    finally:
        executor2.shutdown(wait=True)
