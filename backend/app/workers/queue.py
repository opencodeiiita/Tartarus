"""RQ configuration and the entry point used by the upload route."""

from rq import Queue
from rq.job import Job

DEFAULT_QUEUE = "default"
JOB_TIMEOUT_SECONDS = 300
JOB_ENTRY_POINT = "app.workers.analysis.analyze_submission"


def enqueue_submission(queue: Queue, submission_id: str) -> Job:
    """Queue only the opaque submission ID. Worker configuration supplies paths."""
    return queue.enqueue_call(
        func=JOB_ENTRY_POINT,
        args=(submission_id,),
        timeout=JOB_TIMEOUT_SECONDS,
    )
