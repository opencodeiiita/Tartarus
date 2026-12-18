from datetime import UTC, datetime

from fastapi import APIRouter

from app.config import settings

router = APIRouter(tags=["Health"])


@router.get("/health")
def health_check():
    return {
        "status": "ok",
        "version": settings.app_version,
        "time": datetime.now(UTC).isoformat(),
    }
