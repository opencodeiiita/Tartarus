"""Indexes the storage layer depends on."""

import logging

from pymongo.asynchronous.database import AsyncDatabase

from app.db.repository import SUBMISSIONS

logger = logging.getLogger(__name__)


async def ensure_indexes(database: AsyncDatabase) -> None:
    """Create the submission indexes.

    ``create_index`` is idempotent: calling it again with the same
    name and definition is a no-op, so this is safe on every startup.

    * ``submission_fingerprint`` stops the same image with the same
      options from being stored twice, while still allowing the same
      image to be queued with different analysis options.
    * ``submission_ttl`` lets MongoDB delete submissions once
      ``expires_at`` passes, which keeps the 24 hour retention rule
      without a cleanup job.
    """
    submissions = database[SUBMISSIONS]

    await submissions.create_index(
        [("sha256", 1), ("options_hash", 1)],
        unique=True,
        name="submission_fingerprint",
    )
    await submissions.create_index(
        "expires_at",
        expireAfterSeconds=0,
        name="submission_ttl",
    )

    logger.info("MongoDB indexes are in place")
