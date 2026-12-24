"""Real Redis + RQ worker integration tests for Tartarus Issue #160.

In CI, ``TARTARUS_REQUIRE_REDIS_TESTS=1`` is set with a ``redis:7-alpine``
service container, so these tests are mandatory and will fail if Redis is
unreachable. Locally without a running Redis server, they skip cleanly.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from PIL import Image
from pymongo import ReturnDocument
from redis import Redis
from redis.exceptions import RedisError
from rq import SimpleWorker
from rq.job import Job

from app.config import settings
from app.db.repository import SUBMISSIONS, TOOL_RESULTS
from app.models import Submission
from app.services.queue import WORKER_ENTRYPOINT, AnalysisQueue, build_job_id
from app.workers.analysis import analyze_submission


class _InMemoryAsyncCollection:
    """Minimal async MongoDB collection double backed by a shared dict."""

    def __init__(self, store: dict[str, dict[str, Any]]) -> None:
        self._store = store

    async def find_one(
        self, query: dict[str, Any], projection: dict[str, int] | None = None
    ) -> dict[str, Any] | None:
        for doc in self._store.values():
            if all(doc.get(k) == v for k, v in query.items()):
                return dict(doc)
        return None

    async def find_one_and_update(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        return_document: Any = ReturnDocument.AFTER,
    ) -> dict[str, Any] | None:
        doc = self._store.get(query.get("_id", ""))
        if doc is None:
            return None
        allowed_statuses = query["status"]["$in"]
        gt_time = query["expires_at"]["$gt"]
        if doc["status"] not in allowed_statuses or doc["expires_at"] <= gt_time:
            return None
        doc.update(update["$set"])
        return dict(doc)

    async def replace_one(
        self, query: dict[str, Any], document: dict[str, Any], upsert: bool = False
    ) -> None:
        key = f"{query['submission_id']}::{query['tool']}"
        self._store[key] = dict(document)

    async def update_one(self, query: dict[str, Any], update: dict[str, Any]) -> Any:
        doc = self._store.get(query.get("_id", ""))

        class _Res:
            matched_count = 1 if doc is not None else 0
            modified_count = 1 if doc is not None else 0

        if doc is not None:
            doc.update(update["$set"])
        return _Res()

    def find(self, query: dict[str, Any]) -> Any:
        matches = [
            dict(doc)
            for doc in self._store.values()
            if all(doc.get(k) == v for k, v in query.items())
        ]

        class _Cursor:
            def sort(self, *_args: Any) -> _Cursor:
                return self

            def __aiter__(self) -> _Cursor:
                self._iter = iter(matches)
                return self

            async def __anext__(self) -> dict[str, Any]:
                try:
                    return next(self._iter)
                except StopIteration as exc:
                    raise StopAsyncIteration from exc

        return _Cursor()


class _FakeAsyncClient:
    def __init__(self, db: dict[str, _InMemoryAsyncCollection]) -> None:
        self._db = db

    def __getitem__(self, _name: str) -> dict[str, _InMemoryAsyncCollection]:
        return self._db

    async def close(self) -> None:
        return None


def _require_redis() -> Redis:
    conn = Redis.from_url(settings.redis_url, socket_connect_timeout=1.0)
    try:
        conn.ping()
    except (RedisError, OSError) as exc:
        if os.environ.get("TARTARUS_REQUIRE_REDIS_TESTS") == "1":
            pytest.fail(f"Redis is required in CI but unreachable: {exc}")
        pytest.skip(f"Redis not available locally: {exc}")
    return conn


@pytest.mark.integration
def test_real_redis_rq_enqueue_and_worker_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = _require_redis()
    queue_name = f"tartarus-test-{uuid4().hex[:12]}"
    sub_id = str(uuid4())
    expected_job_id = build_job_id(sub_id)
    assert expected_job_id == f"analyze-{sub_id}"

    # Prepare uploaded image + in-memory DB backing for the worker process.
    buf = BytesIO()
    Image.new("RGB", (8, 8), "green").save(buf, format="PNG")
    png_bytes = buf.getvalue()

    sha = "a" * 64
    (tmp_path / f"{sha}.bin").write_bytes(png_bytes)
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))

    sub = Submission(
        id=sub_id,
        sha256=sha,
        filename="integration.png",
        mime="image/png",
        size=len(png_bytes),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    sub_store: dict[str, dict[str, Any]] = {sub.id: sub.to_document()}
    res_store: dict[str, dict[str, Any]] = {}
    fake_db = {
        SUBMISSIONS: _InMemoryAsyncCollection(sub_store),
        TOOL_RESULTS: _InMemoryAsyncCollection(res_store),
    }

    async def fake_open_db() -> tuple[_FakeAsyncClient, dict[str, _InMemoryAsyncCollection]]:
        return _FakeAsyncClient(fake_db), fake_db

    monkeypatch.setattr("app.workers.analysis._open_worker_database", fake_open_db)

    analysis_queue = AnalysisQueue(
        connection=conn, queue_name=queue_name, job_timeout=30
    )
    try:
        enqueued_id = analysis_queue.enqueue_submission(sub_id)
        assert enqueued_id == expected_job_id

        fetched = Job.fetch(expected_job_id, connection=conn)
        assert fetched.id == expected_job_id
        assert fetched.func_name == WORKER_ENTRYPOINT
        assert tuple(fetched.args) == (sub_id,)

        # Duplicate enqueue reuses the existing active job ID.
        duplicate_id = analysis_queue.enqueue_submission(sub_id)
        assert duplicate_id == expected_job_id
        assert len(analysis_queue.queue.job_ids) == 1

        # Run a real RQ worker in burst mode against the isolated test queue.
        worker = SimpleWorker([analysis_queue.queue], connection=conn)
        worked = worker.work(burst=True)
        assert worked is True

        finished_job = Job.fetch(expected_job_id, connection=conn)
        assert finished_job.get_status() == "finished"
        assert finished_job.result["status"] == "done"
        assert finished_job.result["progress"] == 100

        # Verify database state & persisted ToolResult records.
        assert sub_store[sub_id]["status"] == "done"
        assert sub_store[sub_id]["progress"] == 100
        assert f"{sub_id}::file_size" in res_store
        assert res_store[f"{sub_id}::file_size"]["status"] == "ok"
        assert (
            res_store[f"{sub_id}::file_size"]["output"]["meta"]["size_bytes"]
            == len(png_bytes)
        )
        assert analyze_submission.__name__ == "analyze_submission"
    finally:
        # Clean up only our isolated test queue & job keys.
        try:
            Job.fetch(expected_job_id, connection=conn).delete()
        except Exception as exc:  # noqa: BLE001
            print(f"Cleanup ignored {type(exc).__name__}")
        analysis_queue.queue.delete(delete_jobs=True)
        conn.close()
