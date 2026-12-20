from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_submission_repository, get_tool_result_repository
from app.api.submissions import router
from app.models import ToolResult
from app.workers.queue import enqueue_submission


def test_enqueue_passes_only_the_submission_id():
    queue = Mock()
    assert enqueue_submission(queue, "abc") is queue.enqueue_call.return_value
    queue.enqueue_call.assert_called_once_with(
        func="app.workers.analysis.analyze_submission", args=("abc",), timeout=300
    )


def test_status_endpoint_reports_partial_progress_and_completed_results():
    submission = SimpleNamespace(status="running", planned_analyzers=4)
    submissions = SimpleNamespace(get=AsyncMock(return_value=submission))
    result = ToolResult(
        submission_id="abc",
        tool="file_size",
        status="ok",
        summary="Found",
        duration_ms=1,
    )
    tools = SimpleNamespace(list_for_submission=AsyncMock(return_value=[result]))
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.dependency_overrides[get_submission_repository] = lambda: submissions
    app.dependency_overrides[get_tool_result_repository] = lambda: tools

    with TestClient(app) as client:
        response = client.get("/api/submissions/abc")
        assert response.status_code == 200
        assert response.json() == {
            "status": "running",
            "progress": 25,
            "results": [result.model_dump()],
        }
        submission.status = "completed"
        response = client.get("/api/submissions/abc")
        assert response.json()["status"] == "done"
        assert response.json()["progress"] == 100
        submissions.get.return_value = None
        assert client.get("/api/submissions/absent").status_code == 404
