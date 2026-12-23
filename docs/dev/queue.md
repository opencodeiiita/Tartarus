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
                                 └──enqueue("analyze_submission", submission_id)──▶ Redis / RQ
                                                                                       │
Client ◀─GET /api/submissions/{id}─ MongoDB ◀──upsert ToolResult & progress── RQ Worker
```

1. `POST /api/upload` validates the image bytes, deduplicates by `(sha256, options_hash)`, and persists the `Submission` with `status="queued"` and `progress=0`.
2. `AnalysisQueue.enqueue_submission(submission_id)` enqueues `app.workers.analysis.analyze_submission` on the `default` queue with only `submission_id` (no DB sessions, file handles, or request objects).
3. If enqueueing fails, the API marks the submission `failed` and returns HTTP `503` so a submission is never left permanently `queued`.

---

## 3. Worker responsibilities

The worker entrypoint `analyze_submission(submission_id)` in `backend/app/workers/analysis.py`:

1. Opens a dedicated `AsyncMongoClient` for the job and closes it in a `finally` block (never keeping a transaction open while analyzers run).
2. Fetches the `Submission` and returns early if it is missing or already `done`/`completed`.
3. Discovers registered analyzer classes and sets `status="running"`, `progress=0`, `total_analyzers=N`.
4. Decrypts `encrypted_password` in memory if present (never logging it).
5. Executes each analyzer independently with a fresh instance, persists each `ToolResult` immediately via `upsert_for_submission`, and updates `progress`.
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

## 5. Submission status transitions & progress calculation

- **Lifecycle**: `queued` → `running` → `done` (or `failed` on unrecoverable job/enqueue error).
- **Progress (`0`–`100`)**:
  - `queued`: `0%`.
  - `running`: `int((completed / total_analyzers) * 100)`, clamped to `0..99` so `100%` is never reported before every analyzer finishes.
  - `done` (or `completed`): `100%`.
  - `failed`: retains the last recorded progress alongside `error` so clients can see partial results.
- `GET /api/submissions/{submission_id}` reads persisted `Submission` + `ToolResult`s without running any analyzers and never returns `encrypted_password`.

---

## 6. Per-tool timeout vs. global job timeout

- **Per-tool timeout**: Each analyzer defines its own `timeout` (enforced by `execute_analyzer`). A slow analyzer records an error/timeout `ToolResult` and does not stop subsequent analyzers.
- **Global job timeout**: `rq_job_timeout` bounds the entire RQ job. If exceeded, RQ terminates the job and invokes `handle_job_failure`, which marks the submission `failed` so it never stays `running`.
- **Thread limitation**: Python threads cannot forcibly kill arbitrary running Python code (`Future.cancel()` only cancels queued work). External CLI tools requiring hard OS termination should use `app.utils.runner.run_tool`.

---

## 7. Exception isolation, retries, and crash recovery

- **Isolation**: An exception in analyzer A is caught, sanitized (redacting any password), persisted as `ToolResult(status="error")`, and execution continues with analyzer B.
- **Idempotent enqueueing**: `AnalysisQueue` uses a deterministic `job_id = f"analyze:{submission_id}"` and reuses active queued/started jobs.
- **Retry-safe persistence**: `ToolResultRepository.upsert_for_submission` keys on `(submission_id, tool)`, and the worker skips tools that already have an `ok` or `skipped` result, preserving completed work across retries.

---

## 8. Compatibility adapter for Issue #159

`backend/app/workers/analyzer_adapter.py` imports directly from `app.analyzers` when Issue #159 (PR #177) is present. Until PR #177 is merged into `main`, it provides a small interface-compatible fallback (`BaseAnalyzer`, `AnalyzerContext`, `AnalyzerResult`, `execute_analyzer`) and maps `AnalyzerResult` → `ToolResult` without creating merge conflicts in `app/analyzers/`.

---

## 9. Running the worker

**Docker Compose** (recommended):

```sh
docker compose up --build
```

**Locally** (from `backend/` with Redis and MongoDB running):

```sh
uv run --locked rq worker --url redis://localhost:6379/0 default
```
