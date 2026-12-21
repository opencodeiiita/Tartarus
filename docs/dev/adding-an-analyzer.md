# Adding an analyzer

An analyzer is one tool that looks at an uploaded image. To add one, create
one file. You do not edit any other code.

## 1. Copy this

Save it as `backend/app/analyzers/first_bytes.py`:

```python
from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer


class FirstBytesAnalyzer(BaseAnalyzer):
    name = "first_bytes"
    label = "First bytes"
    supported_mimes = frozenset({"image/png", "image/jpeg"})

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        with ctx.path.open("rb") as file:
            header = file.read(8)
        return AnalyzerResult(
            status="found",
            summary="Read the first bytes.",
            output=header.hex(" "),
        )
```

## 2. Settings

| Setting | Meaning | Default |
|---|---|---|
| `name` | Unique ID: `a-z`, `0-9`, `_`, `.`, `-` (max 64) | required |
| `label` | Name shown to people | required |
| `supported_mimes` | File types it handles; `{"image/*"}` means all images | required |
| `needs_password` | Skip when the upload has no password | `False` |
| `deep_only` | Run only in deep analysis | `False` |
| `timeout` | Time limit in seconds | `30.0` |

## 3. What `run` receives

`ctx.path` (the upload), `ctx.mime`, `ctx.result_dir`, `ctx.deep` and
`ctx.password`.

## 4. What `run` returns

| Status | Use it when |
|---|---|
| `found` | You have something to show |
| `nothing` | It worked, but there is nothing to show |
| `error` | It could not finish |
| `timeout` | The time limit was reached |
| `skipped` | It did not apply (set for you) |

- `summary`: one short line, 1 to 500 characters.
- `output`: longer text.
- `files`: paths of extracted files, relative to `ctx.result_dir`.
- `meta`: extra JSON-friendly values.

## Rules

- Treat the upload as untrusted. Never execute it.
- Write only inside `ctx.result_dir`. Do not use names from the upload as paths.
- Never put the password in results or logs.
- If you call a program, pass a list of arguments (no `shell=True`) and use
  `timeout=self.timeout`.

## 5. Test it

Add a test in `backend/tests/`, then run from `backend/`:

```bash
uv run ruff check .
uv run pytest
```

## For the worker (not built yet)

Use `discover_analyzers()` and `run_analyzer(analyzer, ctx)`. The worker must
enforce `timeout` and convert each result to `ToolResult`: `found` and
`nothing` become `ok`, `timeout` becomes `error`, and `error` and `skipped`
stay the same.
