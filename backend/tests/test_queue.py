"""Tests for RQ enqueueing, process-isolated worker, atomic claim, and status API."""

from __future__ import annotations

import asyncio
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from bson.errors import InvalidDocument
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import SecretStr
from pymongo.errors import PyMongoError
from redis import Redis
from rq.exceptions import NoSuchJobError
from rq.job import Job

from app.api.deps import (
    get_analysis_queue,
    get_submission_repository,
    get_tool_result_repository,
)
from app.config import settings
from app.db.repository import SUBMISSIONS, SubmissionRepository
from app.main import app
from app.models import Submission, ToolResult
from app.services.queue import WORKER_ENTRYPOINT, AnalysisQueue, build_job_id
from app.workers.analysis import handle_job_failure, run_submission_analysis
from app.workers.analyzer_adapter import (
    USING_COMPAT_ADAPTER,
    AnalyzerContext,
    AnalyzerResult,
    BaseAnalyzer,
    discover_analyzers,
    execute_analyzer,
)

# ---------------------------------------------------------------------------
# Top-level picklable analyzers for multiprocessing spawn tests
# ---------------------------------------------------------------------------


class _ToolOne(BaseAnalyzer):
    name = "tool_one"
    label = "Tool One"
    supported_mimes = ("image/png",)

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        return AnalyzerResult(status="found", summary="flag found")


class _ToolTwo(BaseAnalyzer):
    name = "tool_two"
    label = "Tool Two"
    supported_mimes = ("image/png",)

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        return AnalyzerResult(status="nothing", summary="clean")


class _CrashingTool(BaseAnalyzer):
    name = "crashing"
    label = "Crashing"
    supported_mimes = ("image/png",)

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        raise RuntimeError("boom")


from tests.process_timeout_helper import (
    AbruptExitTool,
    LargeOutputTool,
    PidRecordingSlowTool,
)


class _HealthyTool(BaseAnalyzer):
    name = "healthy"
    label = "Healthy"
    supported_mimes = ("image/png",)

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        return AnalyzerResult(status="found", summary="ok")


class _InvalidOutputTool(BaseAnalyzer):
    name = "invalid_out"
    label = "Invalid Out"
    supported_mimes = ("image/png",)

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        return AnalyzerResult(status="found", summary="bad")


class _UnserializableTool(BaseAnalyzer):
    name = "unserializable"
    label = "Unserializable"
    supported_mimes = ("image/png",)

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        return AnalyzerResult(status="found", summary="bson fail")


class _PersistFailTool(BaseAnalyzer):
    name = "persist_fail"
    label = "Persist Fail"
    supported_mimes = ("image/png",)

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        return AnalyzerResult(status="found", summary="db fail")


# ---------------------------------------------------------------------------
# In-memory test doubles
# ---------------------------------------------------------------------------


class InMemorySubmissionRepo:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.by_id: dict[str, Submission] = {}
        self.history: list[tuple[str, int]] = []

    async def add(self, submission: Submission) -> Submission:
        with self._lock:
            for existing in self.by_id.values():
                if (
                    existing.sha256 == submission.sha256
                    and existing.options_hash == submission.options_hash
                ):
                    return existing
            self.by_id[submission.id] = submission
            return submission

    async def get(self, submission_id: str) -> Submission | None:
        with self._lock:
            return self.by_id.get(submission_id)

    async def has_image_reference(self, sha256: str) -> bool:
        with self._lock:
            return any(s.sha256 == sha256 for s in self.by_id.values())

    async def claim_for_processing(
        self,
        submission_id: str,
        *,
        total_analyzers: int | None = None,
        now: datetime | None = None,
    ) -> Submission | None:
        current_time = now if now is not None else datetime.now(UTC)
        with self._lock:
            sub = self.by_id.get(submission_id)
            if sub is None:
                return None
            if sub.status not in {"queued", "failed"} or sub.expires_at <= current_time:
                return None
            sub.status = "running"
            sub.progress = 0
            sub.error = None
            if total_analyzers is not None:
                sub.total_analyzers = total_analyzers
            self.history.append((sub.status, sub.progress))
            return sub.model_copy(deep=True)

    async def update_progress(
        self,
        submission_id: str,
        *,
        status: Any = None,
        progress: int | None = None,
        total_analyzers: int | None = None,
        error: str | None = None,
        clear_error: bool = False,
    ) -> bool:
        with self._lock:
            sub = self.by_id.get(submission_id)
            if sub is None:
                return False
            if status is not None:
                sub.status = status
            if progress is not None:
                sub.progress = progress
            if total_analyzers is not None:
                sub.total_analyzers = total_analyzers
            if clear_error:
                sub.error = None
            elif error is not None:
                sub.error = error
            self.history.append((sub.status, sub.progress))
            return True


class InMemoryToolResultRepo:
    def __init__(self) -> None:
        self.by_key: dict[tuple[str, str], ToolResult] = {}
        self.list_calls = 0

    async def upsert_for_submission(self, result: ToolResult) -> ToolResult:
        self.by_key[(result.submission_id, result.tool)] = result
        return result

    async def list_for_submission(self, submission_id: str) -> list[ToolResult]:
        self.list_calls += 1
        return [
            res
            for (sid, _tool), res in self.by_key.items()
            if sid == submission_id
        ]


def _png_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (8, 8), "blue").save(buf, format="PNG")
    return buf.getvalue()


def _is_pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        import ctypes.wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


@pytest.fixture
def api_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    sub_repo = InMemorySubmissionRepo()
    res_repo = InMemoryToolResultRepo()
    enqueued: list[str] = []

    class StubQueue:
        def enqueue_submission(self, submission_id: str) -> str:
            enqueued.append(submission_id)
            return build_job_id(submission_id)

    monkeypatch.setattr(
        settings, "upload_password_key", SecretStr(Fernet.generate_key().decode())
    )
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(settings, "max_upload_size", 1024 * 1024)

    app.dependency_overrides[get_submission_repository] = lambda: sub_repo
    app.dependency_overrides[get_tool_result_repository] = lambda: res_repo
    app.dependency_overrides[get_analysis_queue] = lambda: StubQueue()

    try:
        yield TestClient(app), sub_repo, res_repo, enqueued
    finally:
        app.dependency_overrides.pop(get_submission_repository, None)
        app.dependency_overrides.pop(get_tool_result_repository, None)
        app.dependency_overrides.pop(get_analysis_queue, None)


# ---------------------------------------------------------------------------
# Comment 2: RQ custom job ID validation & upload enqueue tests
# ---------------------------------------------------------------------------


def test_rq_job_create_accepts_dash_id_and_rejects_colon() -> None:
    conn = Redis.from_url("redis://localhost:6379/0")
    job_id = build_job_id("sub-abc-123")
    assert job_id == "analyze-sub-abc-123"

    job = Job.create(
        func=WORKER_ENTRYPOINT,
        args=("sub-abc-123",),
        id=job_id,
        connection=conn,
    )
    assert job.id == "analyze-sub-abc-123"

    with pytest.raises(ValueError, match="letters, numbers, underscores and dashes"):
        Job.create(
            func=WORKER_ENTRYPOINT,
            args=("sub-abc-123",),
            id="analyze:sub-abc-123",
            connection=conn,
        )


def test_upload_queues_job_without_running_analyzers(api_env) -> None:
    client, _sub_repo, res_repo, enqueued = api_env

    resp = client.post(
        "/api/upload",
        files={"file": ("sample.png", _png_bytes(), "image/png")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "queued"
    assert enqueued == [body["submission_id"]]
    assert asyncio.run(res_repo.list_for_submission(body["submission_id"])) == []


def test_upload_marks_failed_when_enqueue_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sub_repo = InMemorySubmissionRepo()

    class BrokenQueue:
        def enqueue_submission(self, submission_id: str) -> str:
            raise ConnectionError("redis down")

    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    app.dependency_overrides[get_submission_repository] = lambda: sub_repo
    app.dependency_overrides[get_analysis_queue] = lambda: BrokenQueue()
    try:
        client = TestClient(app)
        resp = client.post(
            "/api/upload",
            files={"file": ("sample.png", _png_bytes(), "image/png")},
        )
        assert resp.status_code == 503
        sub = next(iter(sub_repo.by_id.values()))
        assert sub.status == "failed"
        assert sub.error == "Failed to enqueue analysis job"
    finally:
        app.dependency_overrides.pop(get_submission_repository, None)
        app.dependency_overrides.pop(get_analysis_queue, None)


def test_analysis_queue_passes_minimal_args_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_conn = MagicMock()
    queue = AnalysisQueue(connection=fake_conn, queue_name="default", job_timeout=180)
    mock_rq = MagicMock()
    mock_rq.enqueue.return_value = MagicMock(id="analyze-sub-1")
    queue._queue = mock_rq

    monkeypatch.setattr(
        "app.services.queue.Job.fetch",
        MagicMock(side_effect=NoSuchJobError("not found")),
    )
    job_id = queue.enqueue_submission("sub-1")
    assert job_id == "analyze-sub-1"
    mock_rq.enqueue.assert_called_once()
    call_args, call_kwargs = mock_rq.enqueue.call_args
    assert call_args == (WORKER_ENTRYPOINT, "sub-1")
    assert call_kwargs["job_id"] == "analyze-sub-1"
    assert call_kwargs["job_timeout"] == 180

    active_job = MagicMock(id="analyze-sub-1")
    active_job.get_status.return_value = "queued"
    monkeypatch.setattr(
        "app.services.queue.Job.fetch", MagicMock(return_value=active_job)
    )
    reused_id = queue.enqueue_submission("sub-1")
    assert reused_id == "analyze-sub-1"
    assert mock_rq.enqueue.call_count == 1


# ---------------------------------------------------------------------------
# Comment 3: Fallback file-size analyzer & non-empty registry requirement
# ---------------------------------------------------------------------------


def test_fallback_registry_provides_working_file_size_analyzer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    assert USING_COMPAT_ADAPTER is False
    discovered = discover_analyzers()
    assert any(analyzer.name == "file_size" for analyzer in discovered)

    sub_repo = InMemorySubmissionRepo()
    res_repo = InMemoryToolResultRepo()
    png = _png_bytes()
    sub = Submission(
        sha256="1" * 64,
        filename="real.png",
        mime="image/png",
        size=len(png),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    (tmp_path / f"{sub.sha256}.bin").write_bytes(png)
    asyncio.run(sub_repo.add(sub))

    outcome = asyncio.run(
        run_submission_analysis(
            sub.id,
            submission_repo=sub_repo,
            result_repo=res_repo,
        )
    )
    assert outcome["status"] == "done"
    results = asyncio.run(res_repo.list_for_submission(sub.id))
    file_size_res = next(r for r in results if r.tool == "file_size")
    assert file_size_res.status == "ok"
    assert file_size_res.output["meta"]["size_bytes"] == len(png)

    # Missing file on disk produces an explicit error ToolResult, not fabricated ok.
    fs_analyzer = next(a for a in discovered if a.name == "file_size")
    monkeypatch.setattr(type(fs_analyzer), "timeout", 15.0)
    missing_res = execute_analyzer(
        fs_analyzer,
        AnalyzerContext(
            file_path=tmp_path / "missing.bin",
            result_dir=tmp_path / "res_missing",
            mime="image/png",
        ),
    )
    assert missing_res.status == "error"


def test_worker_fails_when_zero_analyzers_and_handles_missing_submission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    sub_repo = InMemorySubmissionRepo()
    res_repo = InMemoryToolResultRepo()

    missing = asyncio.run(
        run_submission_analysis(
            "missing-id",
            submission_repo=sub_repo,
            result_repo=res_repo,
            analyzer_classes=[],
            discover=False,
        )
    )
    assert missing["status"] == "missing"

    sub = Submission(
        sha256="b" * 64,
        filename="empty.png",
        mime="image/png",
        size=10,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    asyncio.run(sub_repo.add(sub))

    empty_res = asyncio.run(
        run_submission_analysis(
            sub.id,
            submission_repo=sub_repo,
            result_repo=res_repo,
            analyzer_classes=[],
            discover=False,
        )
    )
    assert empty_res["status"] == "failed"
    assert sub.status == "failed"
    assert sub.error == "No analyzers are registered"


# ---------------------------------------------------------------------------
# Comment 4: Process-isolated timeout & real termination verification
# ---------------------------------------------------------------------------


def test_process_timeout_terminates_child_process_and_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    sample = tmp_path / "sample.png"
    sample.write_bytes(_png_bytes())

    work_dir = tmp_path / "proc_work"
    work_dir.mkdir()

    ctx = AnalyzerContext(
        file_path=sample,
        result_dir=work_dir,
        mime="image/png",
        submission_id="sub-timeout-pid",
    )
    res = execute_analyzer(PidRecordingSlowTool, ctx)

    assert res.status == "timeout"
    assert res.meta["terminated"] is True
    pid_file = work_dir / "child.pid"
    assert pid_file.exists()
    child_pid = int(pid_file.read_text(encoding="utf-8").strip())

    deadline = time.monotonic() + 2.0
    while _is_pid_alive(child_pid) and time.monotonic() < deadline:
        time.sleep(0.05)

    assert not _is_pid_alive(child_pid)
    assert not (work_dir / "finished.marker").exists()

    # Subsequent healthy analyzer still runs and completes the submission.
    sub_repo = InMemorySubmissionRepo()
    res_repo = InMemoryToolResultRepo()
    sub = Submission(
        sha256="c" * 64,
        filename="test.png",
        mime="image/png",
        size=10,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    (tmp_path / f"{sub.sha256}.bin").write_bytes(b"1234567890")
    asyncio.run(sub_repo.add(sub))

    outcome = asyncio.run(
        run_submission_analysis(
            sub.id,
            submission_repo=sub_repo,
            result_repo=res_repo,
            analyzer_classes=[_CrashingTool, PidRecordingSlowTool, _HealthyTool],
            discover=False,
        )
    )
    assert outcome["status"] == "done"
    saved = {r.tool: r for r in asyncio.run(res_repo.list_for_submission(sub.id))}
    assert saved["crashing"].status == "error"
    assert saved["slow_pid"].status == "error"
    assert saved["slow_pid"].output["analyzer_status"] == "timeout"
    assert saved["healthy"].status == "ok"


# ---------------------------------------------------------------------------
# Comment 5: Atomic claim & concurrent duplicate-delivery protection
# ---------------------------------------------------------------------------


def test_submission_repository_claim_uses_atomic_find_one_and_update() -> None:
    sub = Submission(
        sha256="e" * 64,
        filename="atomic.png",
        mime="image/png",
        size=42,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    claimed_doc = sub.to_document()
    claimed_doc["status"] = "running"

    db = {SUBMISSIONS: AsyncMock()}
    db[SUBMISSIONS].find_one_and_update.return_value = claimed_doc
    repo = SubmissionRepository(db)  # type: ignore[arg-type]

    claimed = asyncio.run(repo.claim_for_processing(sub.id, total_analyzers=2))
    assert claimed is not None
    assert claimed.status == "running"
    db[SUBMISSIONS].find_one_and_update.assert_awaited_once()
    query = db[SUBMISSIONS].find_one_and_update.await_args.args[0]
    assert query["_id"] == sub.id
    assert query["status"] == {"$in": ["queued", "failed"]}
    assert "$gt" in query["expires_at"]


def test_concurrent_workers_claim_submission_only_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    sub_repo = InMemorySubmissionRepo()
    res_repo = InMemoryToolResultRepo()

    png = _png_bytes()
    sub = Submission(
        sha256="f" * 64,
        filename="race.png",
        mime="image/png",
        size=len(png),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    (tmp_path / f"{sub.sha256}.bin").write_bytes(png)
    asyncio.run(sub_repo.add(sub))

    exec_count = 0
    exec_lock = threading.Lock()
    original_exec = execute_analyzer

    def counting_exec(analyzer_cls: Any, ctx: AnalyzerContext) -> AnalyzerResult:
        nonlocal exec_count
        with exec_lock:
            exec_count += 1
        return original_exec(analyzer_cls, ctx)

    monkeypatch.setattr("app.workers.analysis.execute_analyzer", counting_exec)

    async def run_two_concurrently() -> tuple[dict[str, Any], dict[str, Any]]:
        return await asyncio.gather(
            run_submission_analysis(
                sub.id,
                submission_repo=sub_repo,
                result_repo=res_repo,
                analyzer_classes=[_ToolOne, _ToolTwo],
                discover=False,
            ),
            run_submission_analysis(
                sub.id,
                submission_repo=sub_repo,
                result_repo=res_repo,
                analyzer_classes=[_ToolOne, _ToolTwo],
                discover=False,
            ),
        )

    out1, out2 = asyncio.run(run_two_concurrently())
    claimed_flags = sorted([bool(out1.get("claimed")), bool(out2.get("claimed"))])
    assert claimed_flags == [False, True]
    assert exec_count == 2  # ToolOne + ToolTwo ran exactly once total
    saved = asyncio.run(res_repo.list_for_submission(sub.id))
    assert len(saved) == 2
    assert sub.status == "done"


# ---------------------------------------------------------------------------
# Comment 6: Per-tool conversion, BSON, and persistence isolation
# ---------------------------------------------------------------------------


def test_worker_isolates_invalid_output_bson_and_persistence_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    sub_repo = InMemorySubmissionRepo()

    class FaultyResultRepo(InMemoryToolResultRepo):
        async def upsert_for_submission(self, result: ToolResult) -> ToolResult:
            if result.tool == "unserializable" and result.status == "ok":
                raise InvalidDocument("cannot encode object")
            if result.tool == "persist_fail" and result.status == "ok":
                raise PyMongoError("write failed")
            return await super().upsert_for_submission(result)

    faulty_repo = FaultyResultRepo()
    sub = Submission(
        sha256="2" * 64,
        filename="errors.png",
        mime="image/png",
        size=10,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    (tmp_path / f"{sub.sha256}.bin").write_bytes(b"1234567890")
    asyncio.run(sub_repo.add(sub))

    from app.workers import analysis as analysis_mod

    orig_map = analysis_mod.map_analyzer_result_to_tool_result

    def faulty_map(**kwargs: Any) -> ToolResult:
        if kwargs["analyzer"].name == "invalid_out":
            raise ValueError("malformed analyzer output")
        return orig_map(**kwargs)

    monkeypatch.setattr(analysis_mod, "map_analyzer_result_to_tool_result", faulty_map)

    outcome = asyncio.run(
        run_submission_analysis(
            sub.id,
            submission_repo=sub_repo,
            result_repo=faulty_repo,  # type: ignore[arg-type]
            analyzer_classes=[
                _ToolOne,
                _InvalidOutputTool,
                _UnserializableTool,
                _PersistFailTool,
                _HealthyTool,
            ],
            discover=False,
        )
    )

    assert outcome["status"] == "done"
    saved = {r.tool: r for r in asyncio.run(faulty_repo.list_for_submission(sub.id))}
    assert saved["tool_one"].status == "ok"
    assert saved["invalid_out"].status == "error"
    assert saved["unserializable"].status == "error"
    assert saved["persist_fail"].status == "error"
    assert saved["healthy"].status == "ok"


def test_large_pipe_output_does_not_false_timeout(tmp_path: Path) -> None:
    sample = tmp_path / "sample.png"
    sample.write_bytes(_png_bytes())

    res_dir = tmp_path / "res_large"
    res_dir.mkdir()
    res = execute_analyzer(
        LargeOutputTool,
        AnalyzerContext(file_path=sample, result_dir=res_dir, mime="image/png"),
    )
    assert res.status == "found"
    assert len(res.output) == 1024 * 1024
    assert res.meta["bytes"] == 1024 * 1024


def test_abrupt_child_exit_is_isolated_and_continues(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(
        settings, "upload_password_key", SecretStr(Fernet.generate_key().decode())
    )
    from app.services.passwords import protect_password

    secret = "secret-pw-999"
    enc_pw, _ = protect_password(secret)

    sub_repo = InMemorySubmissionRepo()
    res_repo = InMemoryToolResultRepo()
    sub = Submission(
        sha256="3" * 64,
        filename="abrupt.png",
        mime="image/png",
        size=10,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        encrypted_password=enc_pw,
    )
    (tmp_path / f"{sub.sha256}.bin").write_bytes(b"1234567890")
    asyncio.run(sub_repo.add(sub))

    with caplog.at_level("DEBUG", logger="app.workers"):
        outcome = asyncio.run(
            run_submission_analysis(
                sub.id,
                submission_repo=sub_repo,
                result_repo=res_repo,
                analyzer_classes=[AbruptExitTool, _HealthyTool],
                discover=False,
            )
        )

    assert outcome["status"] == "done"
    saved = {r.tool: r for r in asyncio.run(res_repo.list_for_submission(sub.id))}
    assert saved["abrupt_exit"].status == "error"
    assert saved["healthy"].status == "ok"
    assert secret not in caplog.text
    assert secret not in saved["abrupt_exit"].summary


def test_double_persistence_failure_marks_submission_failed_and_keeps_healthy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    sub_repo = InMemorySubmissionRepo()

    class DoubleFailRepo(InMemoryToolResultRepo):
        async def upsert_for_submission(self, result: ToolResult) -> ToolResult:
            if result.tool == "persist_fail":
                raise PyMongoError("persistent db failure")
            return await super().upsert_for_submission(result)

    repo = DoubleFailRepo()
    sub = Submission(
        sha256="4" * 64,
        filename="dbl_fail.png",
        mime="image/png",
        size=10,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    (tmp_path / f"{sub.sha256}.bin").write_bytes(b"1234567890")
    asyncio.run(sub_repo.add(sub))

    outcome = asyncio.run(
        run_submission_analysis(
            sub.id,
            submission_repo=sub_repo,
            result_repo=repo,  # type: ignore[arg-type]
            analyzer_classes=[_PersistFailTool, _HealthyTool],
            discover=False,
        )
    )

    assert outcome["status"] == "failed"
    assert outcome["progress"] == 50
    assert sub.status == "failed"
    assert sub.progress == 50
    assert sub.error is not None and "persist_fail" in sub.error
    saved = {r.tool: r for r in asyncio.run(repo.list_for_submission(sub.id))}
    assert "healthy" in saved and saved["healthy"].status == "ok"


# ---------------------------------------------------------------------------
# Comment 7: Expiration & status API protection
# ---------------------------------------------------------------------------


def test_get_submission_status_lifecycle_404_and_expired_410(api_env) -> None:
    client, sub_repo, res_repo, _ = api_env

    assert client.get("/api/submissions/does-not-exist").status_code == 404

    now = datetime.now(UTC)
    sub = Submission(
        sha256="d" * 64,
        filename="img.png",
        mime="image/png",
        size=100,
        created_at=now - timedelta(hours=1),
        expires_at=now + timedelta(hours=23),
        encrypted_password="fernet-encrypted-secret",
        total_analyzers=2,
    )
    asyncio.run(sub_repo.add(sub))

    # Queued -> 0%
    r1 = client.get(f"/api/submissions/{sub.id}")
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["status"] == "queued"
    assert d1["progress"] == 0
    assert d1["results"] == []
    assert "encrypted_password" not in d1

    # Running with 1 of 2 results -> 50%
    sub.status = "running"
    asyncio.run(
        res_repo.upsert_for_submission(
            ToolResult(
                submission_id=sub.id,
                tool="file_size",
                status="ok",
                summary="100 B",
                duration_ms=2,
            )
        )
    )
    r2 = client.get(f"/api/submissions/{sub.id}")
    assert r2.status_code == 200
    assert r2.json()["progress"] == 50
    assert len(r2.json()["results"]) == 1

    # Done -> 100%
    sub.status = "done"
    sub.progress = 100
    r3 = client.get(f"/api/submissions/{sub.id}")
    assert r3.status_code == 200
    assert r3.json()["progress"] == 100

    # Failed -> returns previously persisted partial results
    sub.status = "failed"
    sub.progress = 50
    sub.error = "Background job failed (JobTimeoutException)"
    r4 = client.get(f"/api/submissions/{sub.id}")
    assert r4.status_code == 200
    d4 = r4.json()
    assert d4["status"] == "failed"
    assert d4["progress"] == 50
    assert len(d4["results"]) == 1
    assert d4["results"][0]["tool"] == "file_size"

    # Failed with no saved results -> returns empty list
    sub_empty_fail = Submission(
        sha256="5" * 64,
        filename="empty_fail.png",
        mime="image/png",
        size=100,
        status="failed",
        progress=0,
        error="Failed early",
        expires_at=now + timedelta(hours=23),
    )
    asyncio.run(sub_repo.add(sub_empty_fail))
    r4_empty = client.get(f"/api/submissions/{sub_empty_fail.id}")
    assert r4_empty.status_code == 200
    assert r4_empty.json()["status"] == "failed"
    assert r4_empty.json()["results"] == []

    # Expired by timestamp -> 410 Gone and NEVER queries tool results
    calls_before_expired = res_repo.list_calls
    sub.status = "done"
    sub.expires_at = now - timedelta(seconds=1)
    r5 = client.get(f"/api/submissions/{sub.id}")
    assert r5.status_code == 410
    assert res_repo.list_calls == calls_before_expired

    # Expired by status -> 410 Gone and NEVER queries tool results
    sub.status = "expired"
    sub.expires_at = now + timedelta(hours=1)
    r6 = client.get(f"/api/submissions/{sub.id}")
    assert r6.status_code == 410
    assert res_repo.list_calls == calls_before_expired


def test_rq_failure_callback_marks_submission_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: list[tuple[str, str]] = []

    async def fake_mark(submission_id: str, reason: str) -> None:
        recorded.append((submission_id, reason))

    monkeypatch.setattr("app.workers.analysis._mark_submission_failed", fake_mark)
    fake_job = MagicMock(args=("sub-99",))

    handle_job_failure(fake_job, None, TimeoutError, TimeoutError("job timeout"), None)
    assert recorded == [("sub-99", "Background job failed (TimeoutError)")]


def test_merged_registry_discovery_and_context_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify real ``app.analyzers.discover_analyzers()`` and parent/child ``AnalyzerContext``."""
    from app.analyzers import discover_analyzers as real_discover_analyzers
    from app.analyzers.file_size import FileSizeAnalyzer as MergedFileSizeAnalyzer
    from tests.process_timeout_helper import ContextCheckTool

    assert USING_COMPAT_ADAPTER is False
    discovered = discover_analyzers()
    real_discovered = real_discover_analyzers()
    assert len(discovered) == len(real_discovered)
    assert any(isinstance(a, MergedFileSizeAnalyzer) for a in discovered)

    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    sub_repo = InMemorySubmissionRepo()
    res_repo = InMemoryToolResultRepo()
    png = _png_bytes()
    sub = Submission(
        sha256="2" * 64,
        filename="ctx.png",
        mime="image/png",
        size=len(png),
        options={"deep": True},
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    (tmp_path / f"{sub.sha256}.bin").write_bytes(png)
    asyncio.run(sub_repo.add(sub))

    outcome = asyncio.run(
        run_submission_analysis(
            sub.id,
            submission_repo=sub_repo,
            result_repo=res_repo,
            analyzer_classes=[ContextCheckTool],
            discover=False,
        )
    )
    assert outcome["status"] == "done"
    results = asyncio.run(res_repo.list_for_submission(sub.id))
    assert len(results) == 1
    meta = results[0].output["meta"]
    expected_result_dir = tmp_path / "results" / sub.id
    assert meta["result_dir"] == str(expected_result_dir)
    assert meta["submission_id"] == sub.id
    assert meta["deep"] is True
    assert (expected_result_dir / "context_ok.txt").read_text(encoding="utf-8") == f"{sub.id}:True"


class _CustomSkipAnalyzer(BaseAnalyzer):
    name = "custom_skip"
    label = "Custom Skip"
    supported_mimes = frozenset({"image/png"})
    needs_password = False
    deep_only = False

    def skip_reason(self, ctx: AnalyzerContext) -> str | None:
        if ctx.submission_id == "blocked":
            return "Skipped by custom plugin rule"
        return super().skip_reason(ctx)

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        return AnalyzerResult(status="found", summary="executed custom plugin")


def test_execute_analyzer_respects_custom_skip_reason_override(
    tmp_path: Path,
) -> None:
    sample = tmp_path / "sample.png"
    sample.write_bytes(_png_bytes())
    res_dir = tmp_path / "res"
    res_dir.mkdir()

    blocked_ctx = AnalyzerContext(
        file_path=sample,
        result_dir=res_dir,
        mime="image/png",
        submission_id="blocked",
    )
    skipped = execute_analyzer(_CustomSkipAnalyzer(), blocked_ctx)
    assert skipped.status == "skipped"
    assert skipped.summary == "Skipped by custom plugin rule"

    allowed_ctx = AnalyzerContext(
        file_path=sample,
        result_dir=res_dir,
        mime="image/png",
        submission_id="allowed",
    )
    ran = execute_analyzer(_CustomSkipAnalyzer(), allowed_ctx)
    assert ran.status == "found"
    assert ran.summary == "executed custom plugin"


@pytest.mark.skipif(
    os.name != "posix",
    reason="run_tool() uses POSIX selectors and process groups",
)
def test_timed_out_analyzer_terminates_run_tool_cli_descendants(
    tmp_path: Path,
) -> None:
    from tests.process_timeout_helper import SlowCliRunToolAnalyzer

    sample = tmp_path / "sample.png"
    sample.write_bytes(_png_bytes())
    res_dir = tmp_path / "cli_timeout"
    res_dir.mkdir()

    ctx = AnalyzerContext(
        file_path=sample,
        result_dir=res_dir,
        mime="image/png",
        submission_id="cli-timeout",
    )
    res = execute_analyzer(SlowCliRunToolAnalyzer(), ctx)

    assert res.status == "timeout"
    assert res.meta["terminated"] is True
    analyzer_pid = int((res_dir / "analyzer.pid").read_text(encoding="utf-8"))
    cli_pid = int((res_dir / "cli.pid").read_text(encoding="utf-8"))
    assert analyzer_pid != cli_pid

    deadline = time.monotonic() + 2.0
    while (_is_pid_alive(analyzer_pid) or _is_pid_alive(cli_pid)) and (
        time.monotonic() < deadline
    ):
        time.sleep(0.05)

    assert not _is_pid_alive(analyzer_pid)
    assert not _is_pid_alive(cli_pid)
