"""RQ configuration and the entry point used by the upload route."""

from redis import Redis
from rq import Queue
from rq.job import Job

from app.config import settings

DEFAULT_QUEUE = "default"
JOB_TIMEOUT_SECONDS = 300
JOB_ENTRY_POINT = "app.workers.analysis.analyze_submission"
PASSWORD_TTL_SECONDS = 3600


def _password_key(submission_id: str) -> str:
    return f"tartarus:submission-password:{submission_id}"


def enqueue_submission(queue: Queue, submission_id: str) -> Job:
    """Queue only the opaque submission ID. Worker configuration supplies paths."""
    return queue.enqueue_call(
        func=JOB_ENTRY_POINT,
        args=(submission_id,),
        timeout=JOB_TIMEOUT_SECONDS,
    )


def enqueue_analysis(submission_id: str, password: str | None = None) -> Job:
    """Enqueue after saving an upload; keep the passphrase out of RQ job data."""
    connection = Redis.from_url(
        settings.redis_url, socket_connect_timeout=5, socket_timeout=5
    )
    try:
        key = _password_key(submission_id)
        if password:
            connection.set(key, password, ex=PASSWORD_TTL_SECONDS)
        try:
            return enqueue_submission(
                Queue(DEFAULT_QUEUE, connection=connection), submission_id
            )
        except Exception:
            if password:
                connection.delete(key)
            raise
    finally:
        connection.close()


def take_password(submission_id: str) -> str | None:
    """Consume the short-lived passphrase after the worker claims the job."""
    connection = Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=5,
        socket_timeout=5,
        decode_responses=True,
    )
    try:
        return connection.getdel(_password_key(submission_id))
    finally:
        connection.close()
