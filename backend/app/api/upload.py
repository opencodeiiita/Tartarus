from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.api.deps import get_submission_repository
from app.config import settings
from app.db.repository import SubmissionRepository
from app.models import Submission
from app.services.storage import (
    UnsupportedImage,
    UploadTooLarge,
    safe_filename,
    store_image,
)

router = APIRouter(tags=["uploads"])


@router.post("/upload")
async def upload_image(
    file: Annotated[UploadFile, File()],
    repository: Annotated[SubmissionRepository, Depends(get_submission_repository)],
    password: Annotated[str | None, Form()] = None,
    deep: Annotated[bool, Form()] = False,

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
        "password": password or None,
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
    )

    existing = await repository.find_by_fingerprint(
        submission.sha256,
        submission.options_hash,
    )

    if existing is None:
        existing = await repository.add(submission)

    return {
        "submission_id": existing.id,
        "sha256": existing.sha256,
        "status": existing.status,
    }
