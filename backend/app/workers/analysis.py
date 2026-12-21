"""Run registered analyzers outside the RQ work horse and persist each result."""

import asyncio
import json
import multiprocessing
import os
import re
import signal
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path, PurePosixPath, PureWindowsPath
from time import monotonic
from typing import Any

from bson.errors import InvalidDocument

from app.config import settings
from app.db.client import connect, disconnect, get_database
from app.db.repository import SubmissionRepository, ToolResultRepository
from app.models import Submission, ToolResult
from app.workers.queue import JOB_TIMEOUT_SECONDS, take_password

SOFT_JOB_TIMEOUT = JOB_TIMEOUT_SECONDS - 30
MAX_RESULT_BYTES = 2 * 1024 * 1024
TOOL_NAME = re.compile(r"[a-z0-9_.-]{1,64}")


def _child_run(analyzer: Any, context: Any, destination: str) -> None:
    """Write a bounded JSON result; exceptions never include tool arguments."""
    if os.name == "posix":
        os.setsid()
    try:
        payload = json.dumps(asdict(analyzer.run(context)), ensure_ascii=False)
        if len(payload.encode("utf-8")) > MAX_RESULT_BYTES:
            raise ValueError("Result too large")
    except Exception:  # noqa: BLE001 - isolate arbitrary plugin failures
        payload = json.dumps({"status": "error", "summary": "Analyzer failed."})
    Path(destination).write_text(payload, encoding="utf-8")


def _stop_process(process: multiprocessing.Process) -> None:
    """Stop the process group on POSIX, including tools it may have launched."""
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            if process.is_alive():
                process.kill()
    else:
        process.kill()
    process.join()


def run_isolated(analyzer: Any, context: Any, timeout: float) -> dict[str, Any]:
    """Run one analyzer with a wall-clock limit and bounded result exchange."""
    if timeout <= 0:
        return {"status": "timeout", "summary": "Analysis timed out."}
    with tempfile.TemporaryDirectory(prefix=".runner-", dir=context.result_dir) as tmp:
        destination = Path(tmp) / "result.json"
        process = multiprocessing.get_context("spawn").Process(
            target=_child_run, args=(analyzer, context, str(destination))
        )
        try:
            process.start()
            process.join(timeout)
            if process.is_alive():
                _stop_process(process)
                return {"status": "timeout", "summary": "Analysis timed out."}
            if process.exitcode != 0 or not destination.is_file():
                return {"status": "error", "summary": "Analyzer failed."}
            if destination.stat().st_size > MAX_RESULT_BYTES:
                return {"status": "error", "summary": "Analyzer result was too large."}
            result = json.loads(destination.read_text(encoding="utf-8"))
            if not isinstance(result, dict):
                raise TypeError("Invalid analyzer result")
            return result
        except Exception:  # noqa: BLE001 - process and serialization boundary
            if process.pid is not None and process.is_alive():
                _stop_process(process)
            return {"status": "error", "summary": "Analyzer failed."}
        finally:
            if process.pid is not None and not process.is_alive():
                process.close()


def _redact(value: Any, password: str | None) -> Any:
    if not password:
        return value
    if isinstance(value, str):
        return value.replace(password, "[redacted]")
    if isinstance(value, list):
        return [_redact(item, password) for item in value]
    if isinstance(value, dict):
        return {
            _redact(key, password): _redact(item, password)
            for key, item in value.items()
        }
    return value


def _relative_files(name: str, files: Any) -> list[str]:
    if not isinstance(files, list):
        return []
    safe = []
    for file in files:
        if not isinstance(file, str) or not file or PureWindowsPath(file).drive:
            continue
        path = PurePosixPath(file.replace("\\", "/"))
        if not path.is_absolute() and ".." not in path.parts and path.parts:
            safe.append(f"{name}/{path.as_posix()}")
    return safe


def _tool_result(
    submission_id: str, name: str, payload: dict[str, Any], duration_ms: int
) -> ToolResult:
    status = payload.get("status")
    storage_status = {
        "found": "ok",
        "nothing": "ok",
        "error": "error",
        "timeout": "error",
        "skipped": "skipped",
    }.get(status, "error")
    summary = payload.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        summary = "Analyzer failed."
    output = payload.get("output", "")
    meta = payload.get("meta", {})
    return ToolResult(
        submission_id=submission_id,
        tool=name,
        status=storage_status,
        summary=summary[:500],
        output={
            "status": status
            if status in ("found", "nothing", "error", "timeout", "skipped")
            else "error",
            "text": output if isinstance(output, str) else "",
            "meta": meta if isinstance(meta, dict) else {},
        },
        files=_relative_files(name, payload.get("files", [])),
        duration_ms=duration_ms,
    )


def _load_registry() -> tuple[Callable[..., Any], Sequence[Any]]:
    try:
        from app.analyzers.base import AnalyzerContext
        from app.analyzers.registry import discover_analyzers
    except ModuleNotFoundError as exc:
        if exc.name not in {"app.analyzers.base", "app.analyzers.registry"}:
            raise
        # Remove this fallback after the winning #159 contract is merged.
        from app.workers.analyzer_stub import load_stub

        return load_stub()
    return AnalyzerContext, discover_analyzers()


async def process_submission(
    submission: Submission,
    submissions: SubmissionRepository,
    tools: ToolResultRepository,
    context_factory: Callable[..., Any],
    analyzers: Sequence[Any],
    upload_dir: Path,
    runner: Callable[..., dict[str, Any]] = run_isolated,
    time_limit: float = SOFT_JOB_TIMEOUT,
    password_loader: Callable[[str], str | None] | None = None,
) -> None:
    """Claim a queued submission, persist results as they finish, and update status."""
    if not await submissions.start_analysis(submission.id, len(analyzers)):
        return
    try:
        deadline = monotonic() + time_limit
        async with asyncio.timeout(time_limit):
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", submission.id):
                raise ValueError("Invalid submission identifier")
            result_root = upload_dir / "results" / submission.id
            password = (
                await asyncio.to_thread(password_loader, submission.id)
                if password_loader is not None
                else None
            )
            for analyzer in analyzers:
                name = analyzer.name
                if (
                    not isinstance(name, str)
                    or name in {".", ".."}
                    or not TOOL_NAME.fullmatch(name)
                ):
                    raise ValueError("Invalid analyzer name")
                started = monotonic()
                try:
                    tool_dir = result_root / name
                    tool_dir.mkdir(parents=True, exist_ok=True)
                    context = context_factory(
                        image_path=upload_dir / f"{submission.sha256}.bin",
                        mime=submission.mime,
                        result_dir=tool_dir,
                        deep=submission.options.get("deep") is True,
                        password=password,
                    )
                    reason = analyzer.skip_reason(context)
                    if reason:
                        payload = {"status": "skipped", "summary": reason}
                    else:
                        payload = await asyncio.to_thread(
                            runner,
                            analyzer,
                            context,
                            min(analyzer.timeout, max(0, deadline - monotonic())),
                        )
                    payload = {
                        **payload,
                        **{
                            key: _redact(payload.get(key), password)
                            for key in ("summary", "output", "meta")
                        },
                    }
                    result = _tool_result(
                        submission.id,
                        name,
                        payload,
                        int((monotonic() - started) * 1000),
                    )
                except Exception:  # noqa: BLE001 - one plugin must not stop the job
                    result = _tool_result(
                        submission.id,
                        name,
                        {"status": "error", "summary": "Analyzer failed."},
                        int((monotonic() - started) * 1000),
                    )
                try:
                    await tools.add(result)
                except (InvalidDocument, OverflowError, UnicodeEncodeError):
                    # The driver rejected the document before inserting it.
                    error = _tool_result(
                        submission.id,
                        name,
                        {
                            "status": "error",
                            "summary": "Could not serialize analyzer result.",
                        },
                        result.duration_ms,
                    )
                    await tools.add(error)
            await submissions.set_status(submission.id, "completed")
    except Exception:  # noqa: BLE001 - mark failed before returning to RQ
        await submissions.set_status(submission.id, "failed")
        raise RuntimeError("Submission analysis failed or timed out.") from None


async def _analyze_submission(submission_id: str) -> None:
    await connect()
    try:
        database = get_database()
        submissions = SubmissionRepository(database)
        tools = ToolResultRepository(database)
        submission = await submissions.get(submission_id)
        if submission is None or submission.status != "queued":
            return
        try:
            context_factory, analyzers = _load_registry()
        except Exception:  # noqa: BLE001 - discovery may fail during import
            if await submissions.start_analysis(submission_id, 0):
                await submissions.set_status(submission_id, "failed")
            raise RuntimeError("Analyzer registry is unavailable.") from None
        await process_submission(
            submission,
            submissions,
            tools,
            context_factory,
            analyzers,
            settings.upload_dir,
            password_loader=take_password,
        )
    finally:
        await disconnect()


def analyze_submission(submission_id: str) -> None:
    """RQ entry point. Each job owns its MongoDB connection and event loop."""
    asyncio.run(_analyze_submission(submission_id))
