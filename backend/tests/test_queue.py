"""Tests for Redis/RQ enqueueing, background worker, progress, and submission status API."""

from __future__ import annotations

import asyncio
import time
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import SecretStr
from rq.exceptions import NoSuchJobError

from app.api.deps import (
    get_analysis_queue,
    get_submission_repository,
    get_tool_result_repository,
)
from app.config import settings
from app.main import app
from app.models import Submission, ToolResult
from app.services.queue import WORKER_ENTRYPOINT, AnalysisQueue, build_job_id
from app.workers.analysis import handle_job_failure, run_submission_analysis
from app.workers.analyzer_adapter import AnalyzerContext, AnalyzerResult, BaseAnalyzer


class InMemorySubmissionRepo:
    def __init__(self) -> None:
        self.by_id: dict[str, Submission] = {}
        self.history: list[tuple[str, int]] = []

    async def add(self, submission: Submission) -> Submission:
        for existing in self.by_id.values():
            if (
                existing.sha256 == submission.sha256
                and existing.options_hash == submission.options_hash
            ):
                return existing
        self.by_id[submission.id] = submission
        return submission

    async def get(self, submission_id: str) -> Submission | None:
        return self.by_id.get(submission_id)

    async def has_image_reference(self, sha256: str) -> bool:
        return any(s.sha256 == sha256 for s in self.by_id.values())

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

    async def upsert_for_submission(self, result: ToolResult) -> ToolResult:
        self.by_key[(result.submission_id, result.tool)] = result
        return result

    async def list_for_submission(self, submission_id: str) -> list[ToolResult]:
        return [
            res
            for (sid, _tool), res in self.by_key.items()
            if sid == submission_id
        ]


def _png_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (8, 8), "blue").save(buf, format="PNG")
    return buf.getvalue()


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
# Upload & enqueue tests
# ---------------------------------------------------------------------------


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
    mock_rq.enqueue.return_value = MagicMock(id="analyze:sub-1")
    queue._queue = mock_rq

    monkeypatch.setattr(
        "app.services.queue.Job.fetch",
        MagicMock(side_effect=NoSuchJobError("not found")),
    )
    job_id = queue.enqueue_submission("sub-1")
    assert job_id == "analyze:sub-1"
    mock_rq.enqueue.assert_called_once()
    call_args, call_kwargs = mock_rq.enqueue.call_args
    assert call_args == (WORKER_ENTRYPOINT, "sub-1")
    assert call_kwargs["job_id"] == "analyze:sub-1"
    assert call_kwargs["job_timeout"] == 180

    # Active existing job is reused without calling enqueue again.
    active_job = MagicMock(id="analyze:sub-1")
    active_job.get_status.return_value = "queued"
    monkeypatch.setattr(
        "app.services.queue.Job.fetch", MagicMock(return_value=active_job)
    )
    reused_id = queue.enqueue_submission("sub-1")
    assert reused_id == "analyze:sub-1"
    assert mock_rq.enqueue.call_count == 1


# ---------------------------------------------------------------------------
# Worker execution, progress, failure isolation, and retries
# ---------------------------------------------------------------------------


def test_worker_runs_analyzers_persists_incrementally_and_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    sub_repo = InMemorySubmissionRepo()
    res_repo = InMemoryToolResultRepo()

    png = _png_bytes()
    sub = Submission(
        sha256="a" * 64,
        filename="cat.png",
        mime="image/png",
        size=len(png),
        expires_at="2099-01-01T00:00:00Z",
    )
    (tmp_path / f"{sub.sha256}.bin").write_bytes(png)
    asyncio.run(sub_repo.add(sub))

    observed_instances: list[int] = []

    class ToolOne(BaseAnalyzer):
        name = "tool_one"
        label = "Tool One"
        supported_mimes = ("image/png",)

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            observed_instances.append(id(self))
            return AnalyzerResult(status="found", summary="flag found")

    class ToolTwo(BaseAnalyzer):
        name = "tool_two"
        label = "Tool Two"
        supported_mimes = ("image/png",)

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            observed_instances.append(id(self))
            return AnalyzerResult(status="nothing", summary="clean")

    outcome = asyncio.run(
        run_submission_analysis(
            sub.id,
            submission_repo=sub_repo,
            result_repo=res_repo,
            analyzer_classes=[ToolOne, ToolTwo],
            discover=False,
        )
    )

    assert outcome["status"] == "done"
    assert outcome["progress"] == 100
    assert sub.status == "done"
    assert sub.progress == 100
    assert sub.total_analyzers == 2
    assert len(observed_instances) == 2
    assert ("running", 0) in sub_repo.history
    assert ("running", 50) in sub_repo.history
    assert ("done", 100) in sub_repo.history

    saved = asyncio.run(res_repo.list_for_submission(sub.id))
    assert [r.tool for r in saved] == ["tool_one", "tool_two"]
    assert all(r.status == "ok" for r in saved)


def test_worker_handles_empty_registry_and_missing_submission(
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
        expires_at="2099-01-01T00:00:00Z",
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
    assert empty_res["status"] == "done"
    assert empty_res["progress"] == 100
    assert sub.status == "done"


def test_worker_isolates_exceptions_timeouts_and_retry_idempotency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    sub_repo = InMemorySubmissionRepo()
    res_repo = InMemoryToolResultRepo()

    sub = Submission(
        sha256="c" * 64,
        filename="test.png",
        mime="image/png",
        size=10,
        expires_at="2099-01-01T00:00:00Z",
    )
    (tmp_path / f"{sub.sha256}.bin").write_bytes(b"1234567890")
    asyncio.run(sub_repo.add(sub))

    healthy_calls = 0

    class CrashingTool(BaseAnalyzer):
        name = "crashing"
        label = "Crashing"
        supported_mimes = ("image/png",)

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            raise RuntimeError("boom")

    class TimeoutTool(BaseAnalyzer):
        name = "slow"
        label = "Slow"
        supported_mimes = ("image/png",)
        timeout = 0.05

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            time.sleep(0.25)
            return AnalyzerResult(status="found", summary="late")

    class HealthyTool(BaseAnalyzer):
        name = "healthy"
        label = "Healthy"
        supported_mimes = ("image/png",)

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            nonlocal healthy_calls
            healthy_calls += 1
            return AnalyzerResult(status="found", summary="ok")

    asyncio.run(
        run_submission_analysis(
            sub.id,
            submission_repo=sub_repo,
            result_repo=res_repo,
            analyzer_classes=[CrashingTool, TimeoutTool, HealthyTool],
            discover=False,
        )
    )

    results = {r.tool: r for r in asyncio.run(res_repo.list_for_submission(sub.id))}
    assert results["crashing"].status == "error"
    assert results["slow"].status == "error"
    assert results["slow"].output["analyzer_status"] == "timeout"
    assert results["healthy"].status == "ok"
    assert healthy_calls == 1

    # Simulate a retry after a crash/failure: healthy is preserved and not re-run.
    sub.status = "failed"
    asyncio.run(
        run_submission_analysis(
            sub.id,
            submission_repo=sub_repo,
            result_repo=res_repo,
            analyzer_classes=[CrashingTool, TimeoutTool, HealthyTool],
            discover=False,
        )
    )
    assert healthy_calls == 1
    assert len(asyncio.run(res_repo.list_for_submission(sub.id))) == 3


# ---------------------------------------------------------------------------
# Status & progress API + RQ failure callback tests
# ---------------------------------------------------------------------------


def test_get_submission_status_lifecycle_and_404(api_env) -> None:
    client, sub_repo, res_repo, _ = api_env

    assert client.get("/api/submissions/does-not-exist").status_code == 404

    sub = Submission(
        sha256="d" * 64,
        filename="img.png",
        mime="image/png",
        size=100,
        expires_at="2099-01-01T00:00:00Z",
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
    d2 = r2.json()
    assert d2["status"] == "running"
    assert d2["progress"] == 50
    assert len(d2["results"]) == 1

    # Done -> 100%
    sub.status = "done"
    sub.progress = 100
    r3 = client.get(f"/api/submissions/{sub.id}")
    assert r3.status_code == 200
    assert r3.json()["progress"] == 100

    # Failed -> failed status and safe error
    sub.status = "failed"
    sub.progress = 50
    sub.error = "Background job failed (JobTimeoutException)"
    r4 = client.get(f"/api/submissions/{sub.id}")
    assert r4.status_code == 200
    d4 = r4.json()
    assert d4["status"] == "failed"
    assert d4["progress"] == 50
    assert d4["error"] == "Background job failed (JobTimeoutException)"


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
