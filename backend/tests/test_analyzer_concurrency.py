"""Tests for bounded analyzer concurrency, cancellation, and process cleanup."""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.analyzers import (
    AnalyzerContext,
    AnalyzerResult,
    BoundedAnalyzerRunner,
    configure_max_concurrent_analyzers,
    run_analyzer_bounded,
    run_analyzers_bounded,
)
from app.analyzers.file_size import FileSizeAnalyzer
from tests.concurrency_test_helpers import (
    CrashingAnalyzer,
    DelayedWriteAnalyzer,
    IsoFileSizeAnalyzer,
    MarkerSleepAnalyzer,
)


def _is_pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _wait_pid_dead(pid: int, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while _is_pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not _is_pid_alive(pid)


def _make_ctx(tmp_path: Path, name: str, content: bytes = b"png") -> AnalyzerContext:
    img = tmp_path / f"{name}.png"
    img.write_bytes(content)
    res_dir = tmp_path / f"res_{name}"
    res_dir.mkdir(exist_ok=True)
    return AnalyzerContext(
        file_path=img,
        result_dir=res_dir,
        mime="image/png",
        submission_id=name,
    )


def test_configurable_concurrency_limit_enforces_peak_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = configure_max_concurrent_analyzers(2)
    assert runner.max_concurrent == 2

    active_lock = threading.Lock()
    active = 0
    peak = 0
    entered_two = threading.Event()

    def fake_run_analyzer(analyzer, ctx: AnalyzerContext) -> AnalyzerResult:
        nonlocal active, peak
        with active_lock:
            active += 1
            peak = max(peak, active)
            if active == 2:
                entered_two.set()
        # Hold the slot briefly so additional callers queue behind the semaphore.
        entered_two.wait(timeout=2.0)
        time.sleep(0.05)
        with active_lock:
            active -= 1
        return AnalyzerResult(status="found", summary=f"ok {ctx.submission_id}")

    monkeypatch.setattr("app.analyzers.concurrency.run_analyzer", fake_run_analyzer)

    analyzer = FileSizeAnalyzer()
    contexts = [_make_ctx(tmp_path, f"sub_{i}") for i in range(6)]

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(
            pool.map(
                lambda ctx: run_analyzer_bounded(analyzer, ctx, runner=runner),
                contexts,
            )
        )

    assert all(r.status == "found" for r in results)
    assert peak <= 2
    assert runner.peak_active <= 2
    assert runner.active_count == 0


def test_concurrent_upload_isolation(tmp_path: Path) -> None:
    runner = BoundedAnalyzerRunner(max_concurrent=2)
    ctx_a = _make_ctx(tmp_path, "upload_a", b"A" * 100)
    ctx_b = _make_ctx(tmp_path, "upload_b", b"B" * 2500)

    analyzers = (IsoFileSizeAnalyzer(),)
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_a = pool.submit(run_analyzers_bounded, analyzers, ctx_a, runner=runner)
        fut_b = pool.submit(run_analyzers_bounded, analyzers, ctx_b, runner=runner)
        res_a = fut_a.result(timeout=20.0)
        res_b = fut_b.result(timeout=20.0)

    assert res_a["file_size"].meta["size_bytes"] == 100
    assert res_b["file_size"].meta["size_bytes"] == 2500
    assert runner.active_count == 0


def test_capacity_recovers_after_analyzer_errors(tmp_path: Path) -> None:
    runner = BoundedAnalyzerRunner(max_concurrent=1)
    ctx = _make_ctx(tmp_path, "err_case", b"12345")

    err_res = runner.run(CrashingAnalyzer(), ctx)
    assert err_res.status == "error"
    assert runner.active_count == 0

    ok_res = runner.run(IsoFileSizeAnalyzer(), ctx)
    assert ok_res.status == "nothing"
    assert ok_res.meta["size_bytes"] == 5
    assert runner.active_count == 0


def test_capacity_recovery_and_slot_retention_on_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = BoundedAnalyzerRunner(max_concurrent=1)
    started = threading.Event()
    release = threading.Event()

    def blocking_run(analyzer, ctx: AnalyzerContext) -> AnalyzerResult:
        started.set()
        release.wait(timeout=5.0)
        return AnalyzerResult(status="nothing", summary="done")

    monkeypatch.setattr("app.analyzers.concurrency.run_analyzer", blocking_run)

    ctx_running = _make_ctx(tmp_path, "running")
    ctx_waiting = _make_ctx(tmp_path, "waiting")
    cancel_running = threading.Event()
    cancel_waiting = threading.Event()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_running = pool.submit(
            runner.run, FileSizeAnalyzer(), ctx_running, cancel_event=cancel_running
        )
        assert started.wait(timeout=2.0)
        assert runner.active_count == 1

        # Setting cancel on an already-running task must NOT release its slot early.
        cancel_running.set()
        assert runner.active_count == 1

        # Waiting task cancelled while blocked on the semaphore aborts without running.
        fut_waiting = pool.submit(
            runner.run, FileSizeAnalyzer(), ctx_waiting, cancel_event=cancel_waiting
        )
        time.sleep(0.05)
        cancel_waiting.set()
        waiting_res = fut_waiting.result(timeout=2.0)
        assert waiting_res.status == "skipped"
        assert "Cancelled" in waiting_res.summary
        assert runner.active_count == 1

        # Only once underlying work finishes is the slot released.
        release.set()
        running_res = fut_running.result(timeout=2.0)
        assert running_res.status == "nothing"
        assert runner.active_count == 0


def test_capacity_recovers_only_after_timed_out_process_exits(tmp_path: Path) -> None:
    runner = BoundedAnalyzerRunner(max_concurrent=1)
    ctx = _make_ctx(tmp_path, "timeout_case")

    res = runner.run(DelayedWriteAnalyzer(), ctx)
    assert res.status == "timeout"
    assert runner.active_count == 0

    pid_file = ctx.result_dir / "pid_timeout_case.txt"
    assert pid_file.exists()
    child_pid = int(pid_file.read_text(encoding="utf-8").strip())
    assert _wait_pid_dead(child_pid)

    # Subsequent run executes normally once slot is free.
    ok_res = runner.run(
        IsoFileSizeAnalyzer(), _make_ctx(tmp_path, "after_timeout", b"abc")
    )
    assert ok_res.status == "nothing"
    assert ok_res.meta["size_bytes"] == 3


@pytest.mark.parametrize("run_idx", range(4))
def test_delayed_write_cannot_occur_after_timeout_cleanup(
    tmp_path: Path, run_idx: int
) -> None:
    runner = BoundedAnalyzerRunner(max_concurrent=1)
    ctx = _make_ctx(tmp_path, f"delayed_{run_idx}")

    res = runner.run(DelayedWriteAnalyzer(), ctx)
    assert res.status == "timeout"
    assert runner.active_count == 0

    pid_file = ctx.result_dir / f"pid_delayed_{run_idx}.txt"
    assert pid_file.exists()
    child_pid = int(pid_file.read_text(encoding="utf-8").strip())
    assert _wait_pid_dead(child_pid)

    delayed_file = ctx.result_dir / f"delayed_delayed_{run_idx}.txt"
    assert not delayed_file.exists()
    # Confirm no background process writes the file after timeout return.
    time.sleep(0.2)
    assert not delayed_file.exists()


def test_marker_sleep_analyzer_runs_within_concurrency_limit(tmp_path: Path) -> None:
    runner = BoundedAnalyzerRunner(max_concurrent=2)
    contexts = [_make_ctx(tmp_path, f"m_{i}") for i in range(3)]

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(
            pool.map(lambda c: runner.run(MarkerSleepAnalyzer(), c), contexts)
        )

    assert all(r.status == "found" for r in results)
    assert runner.peak_active <= 2
    assert runner.active_count == 0
