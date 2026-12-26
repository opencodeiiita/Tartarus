"""Retry cleanup of unreferenced uploads, including after DB outages.

Run automatically on application startup and periodically, or manually via:
    python -m app.services.upload_cleanup
"""

import asyncio
import logging
import re
from pathlib import Path

from filelock import AsyncFileLock
from pymongo.errors import PyMongoError

from app.config import settings
from app.db.client import connect, disconnect, get_database
from app.db.repository import SubmissionRepository

logger = logging.getLogger(__name__)
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


async def reconcile_orphaned_uploads(
    upload_dir: str | Path, repository: SubmissionRepository
) -> int:
    """Delete files with no DB reference, under the same per-SHA locks."""
    directory = Path(upload_dir)
    if not directory.is_dir():
        return 0

    lock_dir = directory / ".locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    removed = 0
    for image in directory.glob("*.bin"):
        sha256 = image.stem
        if _SHA256.fullmatch(sha256) is None:
            continue
        async with AsyncFileLock(str(lock_dir / f"{sha256}.lock")):
            try:
                if image.is_file() and not await repository.has_image_reference(
                    sha256
                ):
                    image.unlink(missing_ok=True)
                    removed += 1
            except (PyMongoError, OSError) as exc:
                # A later sweep retries; never delete on a DB error.
                logger.warning(
                    "Cannot reconcile upload %s: %s",
                    sha256,
                    type(exc).__name__,
                )

    return removed


async def cleanup_loop(interval_seconds: int = 300) -> None:
    """Reconcile once at startup and retry at a fixed interval."""
    while True:
        try:
            await reconcile_orphaned_uploads(
                settings.upload_dir, SubmissionRepository(get_database())
            )
        except (PyMongoError, OSError) as exc:
            logger.warning("Upload reconciliation unavailable: %s", type(exc).__name__)
        await asyncio.sleep(interval_seconds)


async def _run_once() -> None:
    await connect()
    try:
        count = await reconcile_orphaned_uploads(
            settings.upload_dir, SubmissionRepository(get_database())
        )
        print(f"Reconciled {count} orphan uploads")
    finally:
        await disconnect()


if __name__ == "__main__":
    asyncio.run(_run_once())
