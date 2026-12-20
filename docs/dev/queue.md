# Submission queue

The API saves the upload and its submission first, then calls
`enqueue_analysis(submission_id, password)` from `app.workers.queue`.
The RQ job contains only the submission ID. The optional passphrase is held
under a short-lived Redis key and consumed after the worker claims the
submission. Keep Redis private and restrict access and persistence according to
the deployment's secret-handling requirements. Do not put passphrases in
submission options, job arguments, or logs.

## Worker lifecycle

The worker loads the submission and discovers analyzers through
`app.analyzers.registry`. An atomic update changes a queued submission to
running and records the number of planned analyzers. A duplicate job cannot
claim it again. Each analyzer is checked for eligibility, run in its own
process when eligible, and saved as a ToolResult immediately. A tool failure
or timeout is recorded and processing continues. A storage or job-level
failure marks the submission failed.

The analyzer's timeout limits its process. On POSIX the worker kills the
process group on timeout. The job has a 270-second soft budget and a
300-second RQ timeout as a backstop. The soft budget leaves time to record a
failure. The result exchange is capped at 2 MiB; output fields are redacted
for the supplied passphrase before storage.

## Status API

`GET /api/submissions/{id}` returns `status`, `progress` and `results`.
Progress is the number of distinct saved tool results divided by the planned
analyzer count. Completed submissions report `done` and 100%. Unknown IDs
return 404.

## Integration

The upload endpoint from #157 should call `enqueue_analysis` only after
storing a new submission and its SHA-256-named `.bin` file in `UPLOAD_DIR`.
Pass the optional password directly to the helper. Deduplicated submissions
should not be enqueued again. If enqueueing fails, the upload handler must
report the failure and arrange a retry or mark the submission failed.

The worker uses the analyzer contract from #159, including
`AnalyzerContext` and `discover_analyzers()`. Until that change is merged,
the temporary worker stub provides a file-size analyzer. Remove the stub
after integrating the winning implementation and recheck its interface.

From `backend/`, run `uv run --locked pytest` and
`uv run --locked ruff check .` to verify the worker and API tests.
