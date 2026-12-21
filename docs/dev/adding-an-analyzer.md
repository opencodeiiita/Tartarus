# Adding an Analyzer

Tartarus discovers analyzer plugins automatically.
Adding a plugin requires no changes to the core registry.

## 1. Create a plugin

Create example.py inside backend/app/analyzers/.

    from app.analyzers.base import (
        AnalyzerContext,
        AnalyzerResult,
        BaseAnalyzer,
    )

    class ExampleAnalyzer(BaseAnalyzer):
        name = "example"
        label = "Example Analyzer"
        supported_mimes = ("image/png",)
        needs_password = False
        deep_only = False
        timeout = 30

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            return AnalyzerResult(
                status="nothing",
                summary="No additional information found",
            )

## 2. Plugin attributes

| Attribute | Purpose |
| --- | --- |
| name | Unique plugin identifier |
| label | Human-readable name |
| supported_mimes | Accepted MIME types |
| needs_password | Whether a password is required |
| deep_only | Whether deep mode is required |
| timeout | Intended execution limit in seconds |

Timeout and password requirements are metadata.
Their enforcement belongs to the execution layer.

## 3. Analyzer context

- file_path: Path to the uploaded image.
- mime: Validated MIME type.
- output_dir: Directory for generated artifacts.
- deep: Whether deep analysis is enabled.
- password: Optional password, excluded from repr.

## 4. Analyzer results

Every plugin returns an AnalyzerResult containing:

- status: found, nothing, error, timeout or skipped.
- summary: Short description of the result.
- output: Textual analysis output.
- files: Extracted artifact paths.
- meta: Additional structured information.

AnalyzerResult is separate from the database ToolResult.
Conversion and persistence belong to the execution layer.

## 5. Automatic discovery

The registry discovers concrete BaseAnalyzer subclasses
from trusted modules inside app/analyzers/.

Duplicate plugin names raise ValueError.
No manual registration is required.

## 6. Plugin selection

Use select_analyzers(context) to obtain compatible classes.

Unsupported MIME types are excluded.
Deep-only plugins are excluded when deep mode is disabled.

The registry selects plugins without executing them.

## 7. Security

- Never execute uploaded files.
- Never import modules from uploaded files.
- Do not log passwords.
- Keep artifacts inside the assigned output directory.
- Follow SECURITY.md for external tool execution.

## 8. Testing

Add tests under backend/tests/.

Cover successful analysis, missing files, MIME compatibility
and deep-mode behavior where applicable.

Run these commands from backend/:

    uv run ruff check .
    uv run pytest -q

See app/analyzers/file_size.py for a working example.
