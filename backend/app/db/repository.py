"""Repository layer for MongoDB access.

Route handlers and workers never touch a collection directly. They use
these classes, which keeps the storage details (collection names, the
``_id`` mapping, query shapes) in one place.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from app.models import Submission, SubmissionStatus, ToolResult

SUBMISSIONS = "submissions"
TOOL_RESULTS = "tool_results"


class SubmissionRepository:
    """Reads and writes for uploaded images."""

    def __init__(self, database: AsyncDatabase) -> None:
        self._collection = database[SUBMISSIONS]

    async def add(self, submission: Submission) -> Submission:
        """Store a new submission, or return the existing one on a duplicate."""
        document = submission.to_document()
        try:
            await self._collection.insert_one(document)
        except DuplicateKeyError:
            existing = await self.find_by_fingerprint(
                document["sha256"], document["options_hash"]
            )
            if existing is None:
                raise
            return existing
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

    async def has_image_reference(self, sha256: str) -> bool:
        """Check whether any submission references the stored image."""
        document = await self._collection.find_one(
            {"sha256": sha256}, {"_id": 1}
        )
        return document is not None

    async def claim_for_processing(
        self,
        submission_id: str,
        *,
        total_analyzers: int | None = None,
        now: datetime | None = None,
    ) -> Submission | None:
        """Atomically claim a queued or failed non-expired submission for processing.

        Uses ``find_one_and_update`` so concurrent workers cannot both claim
        and execute the same submission.
        """
        current_time = now if now is not None else datetime.now(UTC)
        updates: dict[str, Any] = {
            "status": "running",
            "progress": 0,
            "error": None,
        }
        if total_analyzers is not None:
            updates["total_analyzers"] = total_analyzers

        document = await self._collection.find_one_and_update(
            {
                "_id": submission_id,
                "status": {"$in": ["queued", "failed"]},
                "expires_at": {"$gt": current_time},
            },
            {"$set": updates},
            return_document=ReturnDocument.AFTER,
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

    async def update_progress(
        self,
        submission_id: str,
        *,
        status: SubmissionStatus | None = None,
        progress: int | None = None,
        total_analyzers: int | None = None,
        error: str | None = None,
        clear_error: bool = False,
    ) -> bool:
        """Atomically update submission status, progress, and error metadata."""
        updates: dict[str, object] = {}
        if status is not None:
            updates["status"] = status
        if progress is not None:
            updates["progress"] = progress
        if total_analyzers is not None:
            updates["total_analyzers"] = total_analyzers
        if clear_error:
            updates["error"] = None
        elif error is not None:
            updates["error"] = error

        if not updates:
            return False

        result = await self._collection.update_one(
            {"_id": submission_id},
            {"$set": updates},
        )
        return result.matched_count == 1


class ToolResultRepository:
    """Reads and writes for analyzer results."""

    def __init__(self, database: AsyncDatabase) -> None:
        self._collection = database[TOOL_RESULTS]
        self._submissions = database[SUBMISSIONS]

    async def add(self, result: ToolResult) -> ToolResult:
        """Store the result with the same expiry as its submission."""
        submission = await self._submissions.find_one(
            {"_id": result.submission_id}, {"expires_at": 1}
        )
        if submission is None:
            raise ValueError("Cannot store a result for a missing submission")
        document = result.to_document()
        document["expires_at"] = submission["expires_at"]
        await self._collection.insert_one(document)
        return result

    async def upsert_for_submission(self, result: ToolResult) -> ToolResult:
        """Insert or replace one tool result for a submission (retry-safe)."""
        submission = await self._submissions.find_one(
            {"_id": result.submission_id}, {"expires_at": 1}
        )
        if submission is None:
            raise ValueError("Cannot store a result for a missing submission")
        document = result.to_document()
        document["expires_at"] = submission["expires_at"]
        await self._collection.replace_one(
            {"submission_id": result.submission_id, "tool": result.tool},
            document,
            upsert=True,
        )
        return result

    async def list_for_submission(self, submission_id: str) -> list[ToolResult]:
        """Return every result stored for a submission sorted by ``_id``.

        ObjectId timestamps only have one-second resolution, so results
        written by different workers in the same second can come back in
        any order within that second.
        """
        cursor: AsyncIterator[dict] = self._collection.find(
            {"submission_id": submission_id}
        ).sort("_id", 1)
        return [ToolResult.from_document(document) async for document in cursor]
