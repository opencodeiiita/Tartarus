"""FastAPI dependencies for database access.

Routes ask for a repository instead of a collection:

    @router.get("/submissions/{submission_id}")
    async def read_submission(
        submission_id: str,
        repository: SubmissionRepository = Depends(get_submission_repository),
    ):
        return await repository.get(submission_id)
"""

from app.db.client import get_database
from app.db.repository import SubmissionRepository, ToolResultRepository


def get_submission_repository() -> SubmissionRepository:
    """Return a submission repository bound to the shared database."""
    return SubmissionRepository(get_database())


def get_tool_result_repository() -> ToolResultRepository:
    """Return a tool result repository bound to the shared database."""
    return ToolResultRepository(get_database())
