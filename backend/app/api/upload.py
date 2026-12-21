import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from filelock import AsyncFileLock
from pymongo.errors import PyMongoError

from app.api.deps import get_submission_repository
from app.config import settings
from app.db.repository import SubmissionRepository
from app.models import Submission
from app.services.passwords import protect_password
from app.services.storage import (
    UnsupportedImage,
    UploadTooLarge,
    safe_filename,
    store_image,
)

router = APIRouter(tags=["uploads"])
logger = logging.getLogger(__name__)


@router.post("/upload")
async def upload_image(
    file: Annotated[UploadFile, File()],
    repository: Annotated[SubmissionRepository, Depends(get_submission_repository)],
    password: Annotated[str | None, Form()] = None,
    deep: Annotated[bool, Form()] = False,

):
    encrypted_password = None
    password_fingerprint = None

    if password:
        try:
            encrypted_password, password_fingerprint = protect_password(password)
        except ValueError:
            await file.close()
            raise HTTPException(
                status_code=503,
                detail="Password protection is not configured",
            ) from None

    directory = Path(settings.upload_dir)
    directory.mkdir(parents=True, exist_ok=True)

    lock_directory = directory / ".locks"
    lock_directory.mkdir(exist_ok=True)

    async with AsyncFileLock(
        str(lock_directory / "uploads.lock")
    ):
        try:
            stored = await store_image(
                file,
                settings.upload_dir,
                settings.max_upload_size,
            )
        except UploadTooLarge:
            raise HTTPException(
                status_code=413,
                detail="File exceeds maximum upload size",
            ) from None
        except UnsupportedImage:
            raise HTTPException(
                status_code=415,
                detail="Unsupported image format",
            ) from None
        finally:
            await file.close()

        options = {
            "deep": deep,
            "password_fingerprint": password_fingerprint,
        }

        now = datetime.now(UTC)

        submission = Submission(
            sha256=stored.sha256,
            filename=safe_filename(file.filename),
            mime=stored.mime,
            size=stored.size,
            created_at=now,
            expires_at=now + timedelta(hours=24),
            options=options,
            encrypted_password=encrypted_password,
        )

        try:
            existing = await repository.add(submission)
        except PyMongoError:
            if stored.created:
                try:
                    referenced = await repository.has_image_reference(
                        stored.sha256
                    )
                    if not referenced:
                        stored.path.unlink(missing_ok=True)
                except (PyMongoError, OSError):
                    logger.warning("Upload cleanup deferred")
            raise HTTPException(
                status_code=503,
                detail="Unable to save submission",
            ) from None

        return {
            "submission_id": existing.id,
            "sha256": existing.sha256,
            "status": existing.status,
        }
