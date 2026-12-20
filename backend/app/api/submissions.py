"""Read progress and completed results for a submission."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import get_submission_repository, get_tool_result_repository
from app.db.repository import SubmissionRepository, ToolResultRepository
from app.models import ToolResult

router = APIRouter()


class SubmissionProgress(BaseModel):
    status: Literal["queued", "running", "done", "failed", "expired"]
    progress: int = Field(ge=0, le=100)
    results: list[ToolResult]


@router.get("/submissions/{submission_id}", response_model=SubmissionProgress)
async def get_submission_progress(
    submission_id: str,
    submissions: Annotated[SubmissionRepository, Depends(get_submission_repository)],
    tools: Annotated[ToolResultRepository, Depends(get_tool_result_repository)],
) -> SubmissionProgress:
    submission = await submissions.get(submission_id)
    if submission is None:
        raise HTTPException(status_code=404, detail="Submission not found.")

    results = await tools.list_for_submission(submission_id)
    if submission.status == "completed":
        return SubmissionProgress(status="done", progress=100, results=results)

    progress = 0
    if submission.planned_analyzers:
        finished = len({result.tool for result in results})
        progress = min(99, 100 * finished // submission.planned_analyzers)
    return SubmissionProgress(
        status=submission.status, progress=progress, results=results
    )
