# Background Analysis Queue

This note explains how Tartarus runs image analysis asynchronously using Redis, RQ, and MongoDB.

---

## 1. Why analysis runs outside the HTTP request

Steganography tools (`exiftool`, `binwalk`, `steghide`, `zsteg`, bit-plane extraction) can take seconds or minutes to finish. Running them inside `POST /api/upload` would tie up FastAPI workers, hit reverse-proxy timeouts, and block the user from seeing incremental findings. Instead, the upload route validates and stores the file, saves a `queued` submission, enqueues an RQ job, and returns immediately while a background worker runs the analyzers.

---

## 2. Upload-to-RQ-job lifecycle

```
Client ──POST /api/upload──▶ FastAPI API ──save──▶ MongoDB (status="queued", progress=0)
                                 │
                                 └──enqueue("analyze_submission", job_id="analyze-{id}")──▶ Redis / RQ
                                                                                               │
Client ◀─GET /api/submissions/{id}─ MongoDB ◀──atomic claim + upsert ToolResult── RQ Worker
```

1. `POST /api/upload` validates the image bytes, deduplicates by `(sha256, options_hash)`, and persists the `Submission` with `status="queued"` and `progress=0`.
2. `AnalysisQueue.enqueue_submission(submission_id)` enqueues `app.workers.analysis.analyze_submission` on the `default` queue with only `submission_id` and deterministic `job_id = f"analyze-{submission_id}"` (RQ rejects colons in custom job IDs).
3. If enqueueing fails, the API marks the submission `failed` and returns HTTP `503` so a submission is never left permanently `queued`.

---

## 3. Worker responsibilities & atomic claiming

The worker entrypoint `analyze_submission(submission_id)` in `backend/app/workers/analysis.py`:

1. Opens a dedicated `AsyncMongoClient` for the job and closes it in a `finally` block (never keeping a transaction open while analyzers run).
2. Discovers registered analyzer classes. If zero analyzers are registered, it fails the submission explicitly (`"No analyzers are registered"`) rather than marking it `done`.
3. Atomically claims the submission via `SubmissionRepository.claim_for_processing` (`find_one_and_update` matching `status in ["queued", "failed"]` and `expires_at > now`, setting `status="running"`). Concurrent deliveries that lose the claim exit immediately without running analyzers.
4. Decrypts `encrypted_password` in memory if present (never logging it).
5. Executes each analyzer in an isolated child process, validates and persists each `ToolResult` immediately via `upsert_for_submission`, and updates `progress`.
6. Marks the submission `status="done"` and `progress=100` once all analyzers complete.

---

## 4. Redis and RQ configuration

Configured via `Settings` in `backend/app/config.py` (matching `docker-compose.yml`):

| Setting | Env Var | Default | Purpose |
|---|---|---|---|
| `redis_url` | `REDIS_URL` | `redis://localhost:6379/0` | Redis broker URL (`redis://redis:6379/0` in Compose) |
| `rq_queue_name` | `RQ_QUEUE_NAME` | `default` | Queue consumed by `rq worker --url "$REDIS_URL" default` |
| `rq_job_timeout` | `RQ_JOB_TIMEOUT` | `300` | Global RQ job time limit (seconds) |
| `rq_result_ttl` | `RQ_RESULT_TTL` | `3600` | RQ job return-value retention |
| `rq_failure_ttl` | `RQ_FAILURE_TTL` | `86400` | RQ failed-job metadata retention |

---

## 5. Submission status, progress, and expiration

- **Lifecycle**: `queued` → `running` → `done` (or `failed` / `expired`).
- **Progress (`0`–`100`)**: `0%` when `queued`, `int((completed / total) * 100)` clamped to `0..99%` while `running`, `100%` when `done`, and preserved alongside `error` when `failed`.
- **Expiration & access**: `GET /api/submissions/{submission_id}` checks `status == "expired"` and `expires_at <= now` (UTC) **before** querying `tool_results`, returning HTTP `410 Gone` so expired submissions never expose results. Failed submissions return `results=[]` without querying `tool_results`, and `encrypted_password` is never returned.

---

## 6. Process isolation, timeouts, and error isolation

- **Per-tool process isolation**: `execute_analyzer` in `backend/app/workers/analyzer_adapter.py` runs each analyzer in a `multiprocessing` child process (`spawn` context for cross-platform compatibility). When `analyzer.timeout` expires, the parent calls `terminate()`, waits, escalates to `kill()` if still alive, and reaps the process—preventing timed-out plugins from continuing to run.
- **Global job timeout**: `rq_job_timeout` bounds the entire RQ job. If exceeded, RQ invokes `handle_job_failure`, marking the submission `failed` so it never stays `running`.
- **Per-tool conversion & persistence isolation**: `AnalyzerResult` → `ToolResult` validation and MongoDB `upsert_for_submission` (including BSON `InvalidDocument` or `PyMongoError`) are isolated per tool in `_persist_tool_result_safely`. A malformed or unserializable result records a safe `error` `ToolResult` and continues executing remaining analyzers.
- **Retries & idempotency**: `AnalysisQueue` reuses active `analyze-{submission_id}` jobs, and the worker skips tools that already have an `ok` or `skipped` result.

---

## 7. Compatibility adapter for Issue #159

`backend/app/workers/analyzer_adapter.py` imports from `app.analyzers` when Issue #159 (PR #177) is merged. Until then, it provides a compatible contract and a working `FileSizeAnalyzer` stub so submissions run real file-size analysis without creating merge conflicts in `app/analyzers/`.

---

## 8. Running the worker and tests

**Docker Compose**:

```sh
docker compose up --build
```

**Locally** (from `backend/` with Redis and MongoDB running):

```sh
uv run --locked rq worker --url redis://localhost:6379/0 default
uv run --locked ruff check .
uv run --locked pytest -v
```

In GitHub Actions CI, `redis:7-alpine` is started as a service container with `TARTARUS_REQUIRE_REDIS_TESTS=1` so `tests/test_queue_integration.py` runs against real Redis and an RQ `SimpleWorker`.
