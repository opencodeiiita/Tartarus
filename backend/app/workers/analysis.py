"""RQ background worker for analyzing uploaded image submissions."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from rq.job import Job

from app.config import settings
from app.db.repository import SubmissionRepository, ToolResultRepository
from app.models import ToolResult
from app.services.passwords import decrypt_password
from app.workers.analyzer_adapter import (
    AnalyzerContext,
    BaseAnalyzer,
    discover_analyzers,
    execute_analyzer,
    map_analyzer_result_to_tool_result,
)

logger = logging.getLogger(__name__)


async def _open_worker_database() -> tuple[AsyncMongoClient, AsyncDatabase]:
    """Open a dedicated async MongoDB client for a single worker job."""
    client = AsyncMongoClient(
        settings.mongodb_url,
        serverSelectionTimeoutMS=5000,
        tz_aware=True,
    )
    return client, client[settings.mongodb_database]


def _compute_running_progress(completed: int, total: int) -> int:
    """Return a bounded 0..99% progress value while analysis is still running."""
    if total <= 0:
        return 0
    pct = int((completed / total) * 100)
    return max(0, min(99, pct))


async def _persist_tool_result_safely(
    *,
    submission_id: str,
    analyzer_cls: type[BaseAnalyzer],
    analyzer_result: Any,
    duration_ms: int,
    result_repo: ToolResultRepository,
) -> bool:
    """Convert and persist one analyzer result; return ``True`` if persisted."""
    try:
        tool_result = map_analyzer_result_to_tool_result(
            submission_id=submission_id,
            analyzer=analyzer_cls,
            result=analyzer_result,
            duration_ms=duration_ms,
        )
    except Exception as exc:  # noqa: BLE001 - isolate invalid analyzer output
        logger.error(
            "Invalid output from analyzer %r on submission %s (%s)",
            analyzer_cls.name,
            submission_id,
            type(exc).__name__,
        )
        tool_result = ToolResult(
            submission_id=submission_id,
            tool=analyzer_cls.name,
            status="error",
            summary=f"Analyzer output validation failed ({type(exc).__name__})",
            output={"error": type(exc).__name__},
            duration_ms=max(0, duration_ms),
        )

    try:
        await result_repo.upsert_for_submission(tool_result)
    except Exception as exc:  # noqa: BLE001 - isolate BSON/DB persistence failures
        logger.error(
            "Failed to persist result for analyzer %r on submission %s (%s)",
            analyzer_cls.name,
            submission_id,
            type(exc).__name__,
        )
        fallback = ToolResult(
            submission_id=submission_id,
            tool=analyzer_cls.name,
            status="error",
            summary=f"Result persistence failed ({type(exc).__name__})",
            output={"error": type(exc).__name__},
            duration_ms=max(0, duration_ms),
        )
        try:
            await result_repo.upsert_for_submission(fallback)
        except Exception as fallback_exc:  # noqa: BLE001 - never abort remaining tools
            logger.error(
                "Fallback result persistence also failed for %r on %s (%s)",
                analyzer_cls.name,
                submission_id,
                type(fallback_exc).__name__,
            )
            return False
        return True
    return True


async def run_submission_analysis(
    submission_id: str,
    *,
    submission_repo: SubmissionRepository,
    result_repo: ToolResultRepository,
    analyzer_classes: Sequence[type[BaseAnalyzer]] | None = None,
    discover: bool = True,
) -> dict[str, Any]:
    """Atomically claim ``submission_id`` and execute registered analyzers."""
    analyzers: list[BaseAnalyzer | type[BaseAnalyzer]]
    if analyzer_classes is not None:
        analyzers = list(analyzer_classes)
    elif discover:
        analyzers = list(discover_analyzers())
    else:
        analyzers = []
    total = len(analyzers)

    submission = await submission_repo.claim_for_processing(
        submission_id, total_analyzers=total
    )
    if submission is None:
        existing = await submission_repo.get(submission_id)
        if existing is None:
            logger.warning("Submission %s not found; skipping job", submission_id)
            return {"submission_id": submission_id, "status": "missing"}
        logger.info(
            "Submission %s not claimed (status=%s); skipping duplicate or expired run",
            submission_id,
            existing.status,
        )
        return {
            "submission_id": submission_id,
            "status": existing.status,
            "progress": existing.progress,
            "claimed": False,
        }

    if total == 0:
        logger.error("No analyzers registered; failing submission %s", submission_id)
        await submission_repo.update_progress(
            submission_id,
            status="failed",
            progress=0,
            total_analyzers=0,
            error="No analyzers are registered",
        )
        return {"submission_id": submission_id, "status": "failed", "progress": 0}

    password: str | None = None
    if submission.encrypted_password:
        try:
            password = decrypt_password(submission.encrypted_password)
        except Exception as exc:  # noqa: BLE001 - fail safely without leaking key/password
            logger.error(
                "Failed to decrypt password for submission %s (%s)",
                submission_id,
                type(exc).__name__,
            )
            await submission_repo.update_progress(
                submission_id,
                status="failed",
                error="Unable to decrypt submission password",
            )
            return {"submission_id": submission_id, "status": "failed", "progress": 0}

    image_path = Path(settings.upload_dir) / f"{submission.sha256}.bin"
    result_dir = Path(settings.upload_dir) / "results" / submission_id
    result_dir.mkdir(parents=True, exist_ok=True)
    deep = bool(submission.options.get("deep", False))
    ctx = AnalyzerContext(
        file_path=image_path,
        result_dir=result_dir,
        mime=submission.mime,
        deep=deep,
        password=password,
        submission_id=submission_id,
    )

    # Preserve already-completed results across retries (e.g. worker crash recovery).
    existing_results = await result_repo.list_for_submission(submission_id)
    completed_tools = {
        res.tool for res in existing_results if res.status in {"ok", "skipped"}
    }
    completed_count = len(completed_tools)

    if completed_count > 0:
        await submission_repo.update_progress(
            submission_id,
            progress=_compute_running_progress(completed_count, total),
        )

    persistence_failures: list[str] = []

    for analyzer_cls in analyzers:
        if analyzer_cls.name in completed_tools:
            continue

        started = time.monotonic()
        analyzer_result = await asyncio.to_thread(execute_analyzer, analyzer_cls, ctx)
        duration_ms = int((time.monotonic() - started) * 1000)

        persisted = await _persist_tool_result_safely(
            submission_id=submission_id,
            analyzer_cls=analyzer_cls,
            analyzer_result=analyzer_result,
            duration_ms=duration_ms,
            result_repo=result_repo,
        )

        if persisted:
            completed_tools.add(analyzer_cls.name)
            completed_count = len(completed_tools)
            await submission_repo.update_progress(
                submission_id,
                progress=_compute_running_progress(completed_count, total),
            )
        else:
            persistence_failures.append(analyzer_cls.name)

    if persistence_failures:
        final_progress = _compute_running_progress(len(completed_tools), total)
        error_msg = (
            f"Failed to persist results for: {', '.join(persistence_failures)}"
        )[:500]
        logger.error(
            "Submission %s finished with persistence failures (%s)",
            submission_id,
            ", ".join(persistence_failures),
        )
        await submission_repo.update_progress(
            submission_id,
            status="failed",
            progress=final_progress,
            error=error_msg,
        )
        return {
            "submission_id": submission_id,
            "status": "failed",
            "progress": final_progress,
            "claimed": True,
        }

    await submission_repo.update_progress(
        submission_id,
        status="done",
        progress=100,
    )
    logger.info(
        "Completed analysis for submission %s (%d analyzers)",
        submission_id,
        total,
    )
    return {
        "submission_id": submission_id,
        "status": "done",
        "progress": 100,
        "claimed": True,
    }


async def _run_job_with_db(submission_id: str) -> dict[str, Any]:
    client, database = await _open_worker_database()
    try:
        sub_repo = SubmissionRepository(database)
        res_repo = ToolResultRepository(database)
        try:
            return await run_submission_analysis(
                submission_id,
                submission_repo=sub_repo,
                result_repo=res_repo,
            )
        except Exception as exc:
            logger.error(
                "Analysis job failed for submission %s (%s)",
                submission_id,
                type(exc).__name__,
            )
            await sub_repo.update_progress(
                submission_id,
                status="failed",
                error=f"Analysis job failed ({type(exc).__name__})",
            )
            raise
    finally:
        await client.close()


def analyze_submission(submission_id: str) -> dict[str, Any]:
    """RQ worker entrypoint: analyze ``submission_id`` outside the HTTP request."""
    return asyncio.run(_run_job_with_db(submission_id))


async def _mark_submission_failed(submission_id: str, reason: str) -> None:
    client, database = await _open_worker_database()
    try:
        sub_repo = SubmissionRepository(database)
        await sub_repo.update_progress(
            submission_id,
            status="failed",
            error=reason[:500],
        )
    finally:
        await client.close()


def handle_job_failure(
    job: Job,
    _connection: Any,
    exc_type: type[BaseException] | None,
    _exc_value: BaseException | None,
    _traceback: Any,
) -> None:
    """RQ ``on_failure`` callback ensuring crashed/timed-out jobs never stay ``running``."""
    if not job.args:
        return
    submission_id = str(job.args[0])
    err_name = exc_type.__name__ if exc_type is not None else "JobFailure"
    reason = f"Background job failed ({err_name})"
    logger.error("RQ failure callback for submission %s: %s", submission_id, err_name)
    asyncio.run(_mark_submission_failed(submission_id, reason))
