"""Submission status, progress, and tool result retrieval endpoint."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from app.api.deps import get_submission_repository, get_tool_result_repository
from app.db.repository import SubmissionRepository, ToolResultRepository
from app.models import Submission, SubmissionStatus, ToolResult

router = APIRouter(tags=["submissions"])


class SubmissionStatusResponse(BaseModel):
    """Public status, progress, and completed results for a submission."""

    model_config = ConfigDict(extra="forbid")

    submission_id: str
    sha256: str
    filename: str
    mime: str
    size: int
    status: SubmissionStatus
    progress: int
    total_analyzers: int | None
    error: str | None
    created_at: datetime
    expires_at: datetime
    results: list[ToolResult]


def compute_effective_progress(
    submission: Submission, results: list[ToolResult]
) -> int:
    """Return a consistent 0..100 progress percentage for ``submission``."""
    if submission.status == "queued":
        return 0
    if submission.status in {"done", "completed"}:
        return 100
    if submission.status == "running":
        if submission.total_analyzers and submission.total_analyzers > 0:
            derived = int((len(results) / submission.total_analyzers) * 100)
            return max(0, min(99, max(submission.progress, derived)))
        return max(0, min(99, submission.progress))
    return max(0, min(100, submission.progress))


@router.get(
    "/submissions/{submission_id}",
    response_model=SubmissionStatusResponse,
)
async def get_submission_status(
    submission_id: str,
    submission_repo: Annotated[
        SubmissionRepository, Depends(get_submission_repository)
    ],
    result_repo: Annotated[
        ToolResultRepository, Depends(get_tool_result_repository)
    ],
) -> SubmissionStatusResponse:
    """Return current status, progress percentage, and persisted tool results."""
    submission = await submission_repo.get(submission_id)
    if submission is None:
        raise HTTPException(status_code=404, detail="Submission not found")

    if submission.status == "expired" or submission.expires_at <= datetime.now(UTC):
        raise HTTPException(status_code=410, detail="Submission has expired")

    if submission.status == "failed":
        return SubmissionStatusResponse(
            submission_id=submission.id,
            sha256=submission.sha256,
            filename=submission.filename,
            mime=submission.mime,
            size=submission.size,
            status=submission.status,
            progress=compute_effective_progress(submission, []),
            total_analyzers=submission.total_analyzers,
            error=submission.error,
            created_at=submission.created_at,
            expires_at=submission.expires_at,
            results=[],
        )

    results = await result_repo.list_for_submission(submission_id)
    progress = compute_effective_progress(submission, results)

    return SubmissionStatusResponse(
        submission_id=submission.id,
        sha256=submission.sha256,
        filename=submission.filename,
        mime=submission.mime,
        size=submission.size,
        status=submission.status,
        progress=progress,
        total_analyzers=submission.total_analyzers,
        error=submission.error,
        created_at=submission.created_at,
        expires_at=submission.expires_at,
        results=results,
    )
