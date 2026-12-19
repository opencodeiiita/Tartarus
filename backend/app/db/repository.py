"""Repository layer for MongoDB access.

Route handlers and workers never touch a collection directly. They use
these classes, which keeps the storage details (collection names, the
``_id`` mapping, query shapes) in one place.
"""

from collections.abc import AsyncIterator

from pymongo.asynchronous.database import AsyncDatabase

from app.models import Submission, SubmissionStatus, ToolResult

SUBMISSIONS = "submissions"
TOOL_RESULTS = "tool_results"


class SubmissionRepository:
    """Reads and writes for uploaded images."""

    def __init__(self, database: AsyncDatabase) -> None:
        self._collection = database[SUBMISSIONS]

    async def add(self, submission: Submission) -> Submission:
        """Store a new submission."""
        await self._collection.insert_one(submission.to_document())
        return submission

    async def get(self, submission_id: str) -> Submission | None:
        """Return one submission, or ``None`` when it does not exist."""
        document = await self._collection.find_one({"_id": submission_id})
        if document is None:
            return None
        return Submission.from_document(document)

    async def find_by_fingerprint(
        self, sha256: str, options_hash: str
    ) -> Submission | None:
        """Return the submission with this image hash and options hash."""
        document = await self._collection.find_one(
            {"sha256": sha256, "options_hash": options_hash}
        )
        if document is None:
            return None
        return Submission.from_document(document)

    async def set_status(
        self, submission_id: str, status: SubmissionStatus
    ) -> bool:
        """Update the status of a submission and report whether it changed."""
        result = await self._collection.update_one(
            {"_id": submission_id},
            {"$set": {"status": status}},
        )
        return result.modified_count == 1


class ToolResultRepository:
    """Reads and writes for analyzer results."""

    def __init__(self, database: AsyncDatabase) -> None:
        self._collection = database[TOOL_RESULTS]

    async def add(self, result: ToolResult) -> ToolResult:
        """Store the result of one analyzer run."""
        await self._collection.insert_one(result.to_document())
        return result

    async def list_for_submission(self, submission_id: str) -> list[ToolResult]:
        """Return every result stored for a submission, oldest first."""
        cursor: AsyncIterator[dict] = self._collection.find(
            {"submission_id": submission_id}
        ).sort("_id", 1)
        return [ToolResult.from_document(document) async for document in cursor]
