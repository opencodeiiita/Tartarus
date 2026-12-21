import asyncio
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bson import BSON

from app.db.repository import SubmissionRepository
from app.models import Submission
from app.workers.analysis import process_submission, run_isolated
from app.workers.analyzer_stub import load_stub
from app.workers.queue import enqueue_analysis, take_password


@dataclass
class Context:
    image_path: Path
    mime: str
    result_dir: Path
    deep: bool = False
    password: str | None = field(default=None, repr=False)


@dataclass
class Result:
    status: str = "found"
    summary: str = "Found"
    output: str = ""
    files: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)


@dataclass
class Analyzer:
    name: str
    behavior: str = "ok"
    timeout: float = 5

    def skip_reason(self, context):
        return "Deep analysis is disabled." if self.behavior == "skip" else None

    def run(self, context):
        if self.behavior == "sleep":
            time.sleep(5)
        if self.behavior == "crash":
            raise ValueError("private details")
        return Result(summary="Found a result")


def make_submission():
    now = datetime.now(UTC)
    return Submission(
        id="test-id",
        sha256="a" * 64,
        filename="image.png",
        mime="image/png",
        size=10,
        created_at=now,
        expires_at=now + timedelta(hours=1),
        options={"deep": False},
    )


def test_isolated_analyzer_success_failure_and_timeout(tmp_path):
    context = Context(tmp_path / "image.bin", "image/png", tmp_path)
    assert run_isolated(Analyzer("ok"), context, 10)["summary"] == "Found a result"
    assert run_isolated(Analyzer("bad", "crash"), context, 10)["status"] == "error"
    assert run_isolated(Analyzer("slow", "sleep"), context, 0.3)["status"] == "timeout"
    assert list(tmp_path.iterdir()) == []


def test_worker_continues_after_failure_and_records_skips(tmp_path):
    submissions = SimpleNamespace(
        start_analysis=AsyncMock(return_value=True), set_status=AsyncMock()
    )
    tools = SimpleNamespace(add=AsyncMock())
    analyzers = [Analyzer("bad"), Analyzer("skip", "skip"), Analyzer("good")]

    def runner(analyzer, context, timeout):
        assert timeout > 0
        if analyzer.name == "bad":
            raise ValueError("private details")
        return {
            "status": "found",
            "summary": "Found secret-value",
            "output": "secret-value",
            "files": ["result.png", "../escape", "/absolute", "C:\\outside"],
            "meta": {"note": "secret-value"},
        }

    asyncio.run(
        process_submission(
            make_submission(),
            submissions,
            tools,
            Context,
            analyzers,
            tmp_path,
            runner=runner,
            password_loader=lambda _: "secret-value",
        )
    )
    results = [call.args[0] for call in tools.add.await_args_list]
    assert [result.status for result in results] == ["error", "skipped", "ok"]
    assert results[-1].summary == "Found [redacted]"
    assert results[-1].output["text"] == "[redacted]"
    assert results[-1].output["meta"]["note"] == "[redacted]"
    assert results[-1].files == ["good/result.png"]
    submissions.start_analysis.assert_awaited_once_with("test-id", 3)
    submissions.set_status.assert_awaited_once_with("test-id", "completed")


def test_worker_preserves_download_path_when_password_matches_extension(tmp_path):
    submissions = SimpleNamespace(
        start_analysis=AsyncMock(return_value=True), set_status=AsyncMock()
    )
    tools = SimpleNamespace(add=AsyncMock())

    def runner(analyzer, context, timeout):
        (context.result_dir / "result.png").write_bytes(b"test attachment")
        return {
            "status": "found",
            "summary": "Exported png preview",
            "files": ["result.png", "../outside.png"],
        }

    asyncio.run(
        process_submission(
            make_submission(),
            submissions,
            tools,
            Context,
            [Analyzer("preview")],
            tmp_path,
            runner=runner,
            password_loader=lambda _: "png",
        )
    )
    result = tools.add.await_args.args[0]
    assert result.summary == "Exported [redacted] preview"
    assert result.files == ["preview/result.png"]
    assert (tmp_path / "results" / "test-id" / result.files[0]).is_file()


@pytest.mark.parametrize("invalid_meta", [{"bad\x00key": 1}, {"integer": 2**64}])
def test_worker_saves_error_and_continues_after_bson_encoding_failure(
    tmp_path, invalid_meta
):
    submissions = SimpleNamespace(
        start_analysis=AsyncMock(return_value=True), set_status=AsyncMock()
    )
    stored = []

    async def add_result(result):
        BSON.encode(result.to_document())
        stored.append(result)

    def runner(analyzer, context, timeout):
        meta = invalid_meta if analyzer.name == "bad" else {}
        return {"status": "found", "summary": "Found", "meta": meta}

    asyncio.run(
        process_submission(
            make_submission(),
            submissions,
            SimpleNamespace(add=add_result),
            Context,
            [Analyzer("bad"), Analyzer("good")],
            tmp_path,
            runner=runner,
        )
    )
    assert [(result.tool, result.status) for result in stored] == [
        ("bad", "error"),
        ("good", "ok"),
    ]
    assert stored[0].summary == "Could not serialize analyzer result."
    assert stored[0].output["meta"] == {}
    submissions.set_status.assert_awaited_once_with("test-id", "completed")


def test_duplicate_job_does_not_consume_password_or_write_results(tmp_path):
    submissions = SimpleNamespace(
        start_analysis=AsyncMock(return_value=False), set_status=AsyncMock()
    )
    tools = SimpleNamespace(add=AsyncMock())
    password = Mock()
    asyncio.run(
        process_submission(
            make_submission(),
            submissions,
            tools,
            Context,
            [Analyzer("a")],
            tmp_path,
            password_loader=password,
        )
    )
    password.assert_not_called()
    tools.add.assert_not_awaited()
    submissions.set_status.assert_not_awaited()


def test_failed_persistence_marks_job_failed(tmp_path):
    submissions = SimpleNamespace(
        start_analysis=AsyncMock(return_value=True), set_status=AsyncMock()
    )
    tools = SimpleNamespace(
        add=AsyncMock(side_effect=ValueError("database unavailable"))
    )
    with pytest.raises(RuntimeError, match="Submission analysis failed"):
        asyncio.run(
            process_submission(
                make_submission(),
                submissions,
                tools,
                Context,
                [Analyzer("a")],
                tmp_path,
                runner=lambda *_: {"status": "nothing", "summary": "No findings"},
            )
        )
    submissions.set_status.assert_awaited_once_with("test-id", "failed")


def test_global_budget_marks_job_failed(tmp_path):
    submissions = SimpleNamespace(
        start_analysis=AsyncMock(return_value=True), set_status=AsyncMock()
    )
    tools = SimpleNamespace(add=AsyncMock())

    def slow_runner(*_):
        time.sleep(0.1)
        return {"status": "found", "summary": "Found"}

    with pytest.raises(RuntimeError, match="timed out"):
        asyncio.run(
            process_submission(
                make_submission(),
                submissions,
                tools,
                Context,
                [Analyzer("slow")],
                tmp_path,
                runner=slow_runner,
                time_limit=0.02,
            )
        )
    submissions.set_status.assert_awaited_once_with("test-id", "failed")
    tools.add.assert_not_awaited()


def test_empty_registry_completes_and_rejects_path_names(tmp_path):
    submissions = SimpleNamespace(
        start_analysis=AsyncMock(return_value=True), set_status=AsyncMock()
    )
    tools = SimpleNamespace(add=AsyncMock())
    asyncio.run(
        process_submission(make_submission(), submissions, tools, Context, [], tmp_path)
    )
    submissions.set_status.assert_awaited_once_with("test-id", "completed")
    submissions.set_status.reset_mock()

    with pytest.raises(RuntimeError):
        asyncio.run(
            process_submission(
                make_submission(),
                submissions,
                tools,
                Context,
                [Analyzer("..")],
                tmp_path,
            )
        )
    submissions.set_status.assert_awaited_once_with("test-id", "failed")
    tools.add.assert_not_awaited()


def test_temporary_analyzer_runs_until_registry_is_merged(tmp_path):
    submission = make_submission()
    (tmp_path / f"{submission.sha256}.bin").write_bytes(b"abc")
    context_factory, analyzers = load_stub()
    submissions = SimpleNamespace(
        start_analysis=AsyncMock(return_value=True), set_status=AsyncMock()
    )
    tools = SimpleNamespace(add=AsyncMock())
    asyncio.run(
        process_submission(
            submission, submissions, tools, context_factory, analyzers, tmp_path
        )
    )
    result = tools.add.await_args.args[0]
    assert result.tool == "file_size"
    assert result.output["meta"] == {"size_bytes": 3}
    submissions.set_status.assert_awaited_once_with("test-id", "completed")


def test_claim_is_conditional_on_queued_status():
    collection = SimpleNamespace(
        update_one=AsyncMock(return_value=SimpleNamespace(modified_count=1))
    )
    repo = SubmissionRepository({"submissions": collection})
    assert asyncio.run(repo.start_analysis("test-id", 2))
    collection.update_one.assert_awaited_once_with(
        {"_id": "test-id", "status": "queued"},
        {"$set": {"status": "running", "planned_analyzers": 2}},
    )


def test_password_is_not_part_of_rq_arguments_and_is_consumed():
    connection = Mock()
    connection.getdel.return_value = "secret-value"
    with (
        patch("app.workers.queue.Redis.from_url", return_value=connection),
        patch("app.workers.queue.Queue") as queue,
    ):
        enqueue_analysis("test-id", "secret-value")
        queue.return_value.enqueue_call.assert_called_once_with(
            func="app.workers.analysis.analyze_submission",
            args=("test-id",),
            timeout=300,
        )
        assert connection.set.call_args.args == (
            "tartarus:submission-password:test-id",
            "secret-value",
        )
        assert take_password("test-id") == "secret-value"
        connection.getdel.assert_called_once_with(
            "tartarus:submission-password:test-id"
        )


def test_enqueue_failure_removes_temporary_password():
    connection = Mock()
    with (
        patch("app.workers.queue.Redis.from_url", return_value=connection),
        patch("app.workers.queue.Queue", side_effect=RuntimeError("unavailable")),
        pytest.raises(RuntimeError),
    ):
        enqueue_analysis("test-id", "secret-value")
    connection.delete.assert_called_once_with("tartarus:submission-password:test-id")
    connection.close.assert_called_once()
