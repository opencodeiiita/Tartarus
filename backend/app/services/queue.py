"""Redis/RQ job queue integration for background submission analysis."""

from __future__ import annotations

import logging
from typing import Any

from redis import Redis
from rq import Callback, Queue
from rq.exceptions import NoSuchJobError
from rq.job import Job

from app.config import settings

logger = logging.getLogger(__name__)

WORKER_ENTRYPOINT = "app.workers.analysis.analyze_submission"
FAILURE_CALLBACK = "app.workers.analysis.handle_job_failure"
_ACTIVE_JOB_STATUSES = frozenset({"queued", "started", "deferred", "scheduled"})


def build_job_id(submission_id: str) -> str:
    """Return a deterministic RQ-compatible job ID for a submission."""
    return f"analyze-{submission_id}"


class AnalysisQueue:
    """Thin wrapper around an RQ queue for enqueuing analysis jobs."""

    def __init__(
        self,
        connection: Redis | None = None,
        *,
        queue_name: str | None = None,
        job_timeout: int | None = None,
        result_ttl: int | None = None,
        failure_ttl: int | None = None,
    ) -> None:
        self._connection = (
            connection
            if connection is not None
            else Redis.from_url(settings.redis_url)
        )
        self._queue_name = queue_name or settings.rq_queue_name
        self._job_timeout = (
            settings.rq_job_timeout if job_timeout is None else job_timeout
        )
        self._result_ttl = (
            settings.rq_result_ttl if result_ttl is None else result_ttl
        )
        self._failure_ttl = (
            settings.rq_failure_ttl if failure_ttl is None else failure_ttl
        )
        self._queue = Queue(
            name=self._queue_name,
            connection=self._connection,
            default_timeout=self._job_timeout,
        )

    @property
    def queue(self) -> Queue:
        """Expose the underlying RQ ``Queue`` instance."""
        return self._queue

    def enqueue_submission(self, submission_id: str) -> str:
        """Enqueue ``analyze_submission`` for ``submission_id`` idempotently.

        Passes only ``submission_id`` (no DB sessions, file handles, or
        request objects) and uses a deterministic ``job_id`` so duplicate
        enqueues do not schedule redundant work while a job is active.
        """
        job_id = build_job_id(submission_id)

        try:
            existing: Job | None = Job.fetch(job_id, connection=self._connection)
        except NoSuchJobError:
            existing = None

        if existing is not None:
            status = existing.get_status(refresh=False)
            if status in _ACTIVE_JOB_STATUSES:
                logger.debug(
                    "Reusing active RQ job %s (status=%s) for submission %s",
                    job_id,
                    status,
                    submission_id,
                )
                return existing.id

        job: Any = self._queue.enqueue(
            WORKER_ENTRYPOINT,
            submission_id,
            job_id=job_id,
            job_timeout=self._job_timeout,
            result_ttl=self._result_ttl,
            failure_ttl=self._failure_ttl,
            on_failure=Callback(FAILURE_CALLBACK),
        )
        logger.info(
            "Enqueued job %s on queue %r for submission %s (timeout=%ss)",
            job.id,
            self._queue_name,
            submission_id,
            self._job_timeout,
        )
        return str(job.id)
