# Adding an Analyzer Plugin

This guide explains how Tartarus's analyzer plugin architecture works and how to add a new analyzer in a single file.

---

## 1. What is an analyzer?

An **analyzer** is a self-contained plugin that inspects an uploaded file (for example, checking file size, reading EXIF metadata, scanning strings, or running a CLI tool) and returns a standardized `AnalyzerResult`.

---

## 2. How the plugin architecture works

The analyzer framework lives in `backend/app/analyzers/` and has three core parts:

1. **Contract (`base.py`)** — defines `BaseAnalyzer`, `AnalyzerContext`, and `AnalyzerResult`.
2. **Registry (`registry.py`)** — automatically discovers modules in `app/analyzers/` and registers classes decorated with `@register_analyzer`.
3. **Filtering & Execution (`filtering.py`)** — checks `deep_only` and `supported_mimes` eligibility before running an analyzer, enforces timeouts, and isolates failures.

Because discovery is automatic, adding a new analyzer requires **only one new file** inside `backend/app/analyzers/`—no edits to core code or central lists are needed.

---

## 3. The `BaseAnalyzer` contract

Every analyzer subclasses `app.analyzers.BaseAnalyzer` and implements `run(self, ctx: AnalyzerContext) -> AnalyzerResult`.

### Class attributes

| Attribute | Type | Default | Description |
|---|---|---|---|
| `name` | `str` | *(required)* | Unique machine identifier matching `^[a-z0-9_.-]+$` (e.g., `"file_size"`). |
| `label` | `str` | *(required)* | Non-empty human-readable name shown in UI/logs (e.g., `"File Size"`). |
| `supported_mimes` | `Sequence[str]` | `()` | MIME patterns this analyzer supports (e.g., `("image/png",)` or `("*/*",)`). |
| `needs_password` | `bool` | `False` | If `True`, the analyzer requires a non-empty `ctx.password` and is skipped when missing. |
| `deep_only` | `bool` | `False` | If `True`, the analyzer only runs when `ctx.deep` is `True`. |
| `timeout` | `float` | `30.0` | Positive execution timeout in seconds. |

### `AnalyzerContext` (`ctx`)

`ctx` is a frozen dataclass containing only what an analyzer needs:

- `ctx.file_path` (`Path`): path to the staged/stored file on disk.
- `ctx.mime` (`str`): normalized MIME type (e.g., `"image/png"`).
- `ctx.filename` (`str`): sanitized original filename (optional, defaults to `""`).
- `ctx.password` (`str | None`): optional plaintext passphrase (defaults to `None`).
- `ctx.deep` (`bool`): whether deep analysis mode was requested (defaults to `False`).
- `ctx.work_dir` (`Path | None`): optional scratch directory for extracted artifacts (defaults to `None`).
- `ctx.cancel_event` (`threading.Event`) and `ctx.is_cancelled` (`bool`): cooperative cancellation signal set when an execution exceeds `timeout`.

Database handles, application settings, and encrypted secrets are intentionally excluded from `AnalyzerContext`.

---

## 4. What `AnalyzerResult` contains

`AnalyzerResult` is a Pydantic model (`ConfigDict(extra="forbid")`) with consistent fields across all analyzers:

| Field | Type | Default | Description |
|---|---|---|---|
| `status` | `Literal["found", "nothing", "error", "timeout", "skipped"]` | *(required)* | Outcome of the analysis. |
| `summary` | `str` | `""` | Short human-readable summary of what happened. |
| `output` | `str` | `""` | Detailed text output (e.g., CLI stdout or formatted report). |
| `files` | `list[str]` | `[]` | Paths to extracted files (blank strings are rejected). |
| `meta` | `dict[str, Any]` | `{}` | Structured metadata (e.g., `{"size_bytes": 2048}`). |

---

## 5. How automatic registration and instance lifecycle work

1. Decorate your class with `@register_analyzer` from `app.analyzers.registry`.
2. Calling `discover_analyzers()` imports every non-private module in `app/analyzers/` in sorted filename order (skipping `_`-prefixed files and internal framework modules).
3. Each `@register_analyzer` class is validated (`validate_analyzer_class`) and stored **as a class** in the `registry` by `name` (never as a globally shared mutable instance).
4. Duplicate names across different classes raise `AnalyzerRegistrationError`, and import errors in a plugin module are logged and re-raised rather than hidden.
5. **Idempotent discovery & rediscovery**: `discover_analyzers()` is idempotent and also re-registers `@register_analyzer` classes from already-imported modules, so calling `discover_analyzers()` again after `registry.clear()` restores all plugin registrations without requiring module reloads.
6. **Per-execution instance lifecycle & thread safety**:
   - `get_analyzer_class(name)` / `list_analyzer_classes()` return the registered classes; `create_analyzer(name)` / `get_analyzer(name)` / `list_analyzers()` instantiate fresh objects on every call.
   - `execute_analyzer(analyzer_cls, ctx)` and `run_analyzers(ctx)` create a **fresh analyzer instance per upload/execution**, preventing cross-request state leakage when multiple uploads run concurrently.
   - Keep class-level attributes (`name`, `label`, `supported_mimes`, `needs_password`, `deep_only`, `timeout`) immutable (e.g., use tuples for `supported_mimes`), and keep all request-specific data in `ctx` or local variables inside `run(ctx)` rather than mutating class attributes or module-level globals.

---

## 6. Supported MIME types

Define `supported_mimes` as a tuple or list of MIME patterns:

- Exact match: `("image/png", "image/jpeg")`
- Subtype wildcard: `("image/*",)`
- All files: `("*/*",)`

MIME matching is case-insensitive and strips parameters (e.g., `"IMAGE/PNG; charset=utf-8"` matches `"image/png"`). An empty `supported_mimes = ()` matches nothing so analyzers fail closed.

---

## 7. How `deep_only` works

- `deep_only = False` (default): eligible in both normal (`deep=False`) and deep (`deep=True`) modes.
- `deep_only = True`: skipped when `deep=False` and eligible only when `deep=True`.

Ineligible analyzers are never executed (`run()` is not called) and receive `AnalyzerResult(status="skipped", summary=...)` when run via `execute_analyzer` or `run_analyzers`.

---

## 8. How timeouts, concurrency, and errors are handled

When executed through `execute_analyzer(analyzer, ctx)` or `run_analyzers(ctx, analyzers)`:

- **Global concurrency limit**: All analyzer runs share a globally bounded `AnalyzerExecutor` sized by `settings.analyzer_max_workers` (`ANALYZER_MAX_WORKERS`, default `8`). If all slots are occupied (including by timed-out tasks still finishing), new executions fail predictably with `AnalyzerResult(status="error", meta={"error": "capacity_exhausted", ...})`.
- **Timeouts & cooperative cancellation**: `execute_analyzer` uses `concurrent.futures.wait()` to enforce `analyzer.timeout`. When the deadline expires, it sets `ctx.cancel_event` (`ctx.is_cancelled == True`), attempts `future.cancel()` (if not yet started), and returns `AnalyzerResult(status="timeout", summary=..., meta={"timeout_seconds": ...})`. Any late result from a timed-out task is discarded and cannot overwrite the returned timeout result.
- **Why running threads cannot be forcibly stopped**: Python cannot forcibly kill an already-running thread, so a timed-out task retains its capacity slot until it actually returns. Plugins must check `ctx.is_cancelled` before expensive loops or side effects, and external CLI tools requiring hard termination must use `app.utils.runner.run_tool` (subprocess process-group isolation).
- **Plugin `TimeoutError` vs. executor timeout**: Because `concurrent.futures.wait()` checks completion unambiguously, a plugin that raises `TimeoutError` before the deadline is classified as an ordinary plugin exception (`status="error"`, `meta={"exception_type": "TimeoutError"}`), not an executor timeout (`status="timeout"`).
- **Unhandled exceptions & secret redaction**: Caught and converted to `AnalyzerResult(status="error", summary=..., meta={"exception_type": ...})` with any exact `ctx.password` occurrences redacted to `[REDACTED]`. Logs record only the analyzer name and exception type—never raw messages or tracebacks.
- **Expected file errors**: Inside `run()`, handle predictable errors (such as `FileNotFoundError` or `OSError`) and return `AnalyzerResult(status="error", ...)` with a clear summary.

> **Security note:** Never use `shell=True` in `subprocess` calls (CI enforces this with an AST check). For external CLI tools, use `app.utils.runner.run_tool`.

---

## 9. Complete example analyzer

Create `backend/app/analyzers/my_header_check.py`:

```python
"""Example analyzer that checks whether a PNG starts with the PNG signature."""

from __future__ import annotations

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.registry import register_analyzer

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@register_analyzer
class PngSignatureAnalyzer(BaseAnalyzer):
    name = "png_signature"
    label = "PNG Signature Check"
    supported_mimes = ("image/png",)
    needs_password = False
    deep_only = False
    timeout = 5.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        try:
            with ctx.file_path.open("rb") as handle:
                header = handle.read(len(PNG_SIGNATURE))
        except OSError as exc:
            return AnalyzerResult(
                status="error",
                summary=f"Could not read file: {exc}",
                meta={"error": type(exc).__name__},
            )

        if header == PNG_SIGNATURE:
            return AnalyzerResult(
                status="found",
                summary="Valid PNG signature detected",
                meta={"valid_signature": True},
            )

        return AnalyzerResult(
            status="nothing",
            summary="PNG signature not found",
            meta={"valid_signature": False},
        )
```

---

## 10. Writing and running tests

Place tests in `backend/tests/` using `pytest` and `tmp_path` fixtures (no network calls or real user uploads).

```python
from pathlib import Path
from app.analyzers import AnalyzerContext
from app.analyzers.file_size import FileSizeAnalyzer


def test_file_size(tmp_path: Path) -> None:
    sample = tmp_path / "sample.png"
    sample.write_bytes(b"hello")

    ctx = AnalyzerContext(file_path=sample, mime="image/png", filename="sample.png")
    result = FileSizeAnalyzer().run(ctx)

    assert result.status == "found"
    assert result.meta["size_bytes"] == 5
```

Run the analyzer tests and CI checks from `backend/`:

```sh
uv run --locked ruff check .
uv run --locked pytest tests/test_analyzers.py
uv run --locked pytest
```

---

## 11. Common mistakes and debugging tips

- **Forgot `@register_analyzer`**: Your file is imported by `discover_analyzers()`, but the class won't appear in `list_analyzers()`.
- **Invalid `name`**: `name` must be lowercase (`^[a-z0-9_.-]+$`). Uppercase letters or spaces raise `AnalyzerRegistrationError`.
- **Empty `supported_mimes`**: Defaults to `()`, which matches no MIME types. Always set `supported_mimes = ("image/png",)` or `("*/*",)`.
- **Duplicate `name`**: Two different classes sharing the same `name` will raise `AnalyzerRegistrationError`.
- **Slow or blocking code without `timeout`**: Set a realistic `timeout` on your class and avoid unbounded reads on large files.
