import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.api.upload import router as upload_router
from app.api.upload_limit import UploadLimitMiddleware
from app.config import settings
from app.db.client import connect, disconnect, get_database
from app.db.indexes import ensure_indexes

logger = logging.getLogger(__name__)

# Uvicorn only configures its own loggers, so give the application
# loggers a handler as well. Without this the startup message about
# MongoDB would never reach the console.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Open MongoDB on startup and close it again on shutdown."""
    await connect()
    try:
        await ensure_indexes(get_database())
        logger.info("Startup complete")
        yield
    finally:
        await disconnect()


app = FastAPI(
    title="Tartarus API",
    version=settings.app_version,
    lifespan=lifespan,
)

app.add_middleware(UploadLimitMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router, prefix="/api")
app.include_router(upload_router, prefix="/api")
