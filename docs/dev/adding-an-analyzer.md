# Adding an Analyzer to Tartarus

## Overview

Tartarus uses a plugin-based architecture to make file analysis modular and extensible. Every analyzer follows the same interface by inheriting from `BaseAnalyzer` and implementing the `run()` method.

This allows new analyzers to be added without changing the registry. The shared `AnalyzerResult` model provides a consistent output format for integration with future worker and database components.

## Analyzer Contract

| Field | Purpose |
|---|---|
| `name` | Unique analyzer identifier |
| `label` | Human-readable display name |
| `supported_mimes` | Supported MIME types; an empty tuple means no additional MIME restriction |
| `needs_password` | Indicates whether the analyzer requires a password |
| `deep_only` | Restricts the analyzer to deep scans |
| `timeout` | Configured execution time limit, defaulting to 30 seconds |

Each analyzer must inherit from `BaseAnalyzer` and implement `run(ctx)`. The method receives an `AnalyzerContext` and returns an `AnalyzerResult`.

## Create a New Analyzer

Create a Python file inside `backend/app/analyzers/`, such as `example.py`.

```python
from app.analyzers.base import (
    AnalyzerContext,
    AnalyzerResult,
    BaseAnalyzer,
)


class ExampleAnalyzer(BaseAnalyzer):
    name = "example"
    label = "Example Analyzer"
    supported_mimes = ("image/png",)

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        return AnalyzerResult(
            status="nothing",
            summary="Analysis completed",
        )
```

This example demonstrates the minimum structure required to implement an analyzer.

### Automatic Discovery

The `discover_analyzers()` function in `registry.py` automatically discovers analyzer classes inside the configured package.

It uses `iter_modules()` to find Python modules, sorts them for deterministic discovery, and ignores private modules, packages, `base`, and `registry`.

Each discovered module is imported using `import_module()`. The registry examines its classes using `isclass()`, `issubclass()`, and `isabstract()`.

Only concrete subclasses of `BaseAnalyzer` defined in the discovered module are registered. The registry validates that every analyzer has a non-empty name and label.

Aliases of the same class are ignored, while distinct classes sharing an analyzer name raise a `ValueError`.

A new analyzer can therefore be registered simply by adding a correctly implemented Python module without modifying the registry.

### Verify Discovery

From the backend directory, run:

```bash
uv run python -c "from app.analyzers.registry import discover_analyzers; print(list(discover_analyzers()))"
```

The output should include the new analyzer's name if it was implemented correctly.

## Analyzer Context

`AnalyzerContext` is a frozen dataclass that provides information about the current analysis.

| Field | Meaning |
|---|---|
| `file_path` | Location of the input file |
| `result_dir` | Directory for generated results |
| `mime` | Input file MIME type |
| `deep` | Indicates whether deep analysis is enabled |
| `password` | Optional password provided to the analyzer |

The dataclass is frozen to prevent accidental reassignment of context fields during execution.

The password field uses `repr=False`, preventing it from appearing in the default object representation.

## Result Statuses

| Status | Meaning |
|---|---|
| `found` | A relevant finding was detected |
| `nothing` | Analysis completed without a finding |
| `error` | Analysis failed |
| `timeout` | Execution exceeded its allowed duration |
| `skipped` | Analyzer was not applicable |

`AnalyzerResult` is a Pydantic model containing the status, summary, text output, generated file list, and metadata.

Its `files` and `meta` fields use independent default factories to prevent mutable values from being shared between result instances.

## MIME and Deep-Scan Filtering

The registry uses `skip_reason()` to determine whether an analyzer should be skipped. It checks the `deep_only` setting first and then checks whether the input MIME type is supported.

`select_analyzers()` uses this function to return only eligible analyzer classes.

For a deep-only PNG analyzer:

| Input MIME | Deep mode | Result |
|---|---|---|
| `image/png` | True | Selected |
| `image/png` | False | Skipped |
| `image/jpeg` | True | Skipped |

The first case is selected because both conditions are satisfied. The second is skipped because deep analysis is disabled. The third is skipped because the MIME type is unsupported, even though deep analysis is enabled.

The registry filters plugins but does not execute them.

## Database and Worker Integration

`AnalyzerResult` and `ToolResult` serve different purposes.

| Property | AnalyzerResult | ToolResult |
|---|---|---|
| Purpose | Plugin output | Application/database result |
| Statuses | `found`, `nothing`, `error`, `timeout`, `skipped` | `ok`, `error`, `skipped` |
| Output | String | Dictionary |

`AnalyzerResult` is designed for individual analyzer execution, while `ToolResult` represents the structure used by the application to store and manage tool results.

This separation keeps plugins independent of database-specific implementation details.

A future worker could use the following status mapping:

| AnalyzerResult Status | ToolResult Status |
|---|---|
| `found` | `ok` |
| `nothing` | `ok` |
| `error` | `error` |
| `timeout` | `error` |
| `skipped` | `skipped` |

The original analyzer status should also be preserved in the structured output to distinguish findings, timeouts, and other execution outcomes.

This conversion is not currently implemented by the registry.

### Execution Responsibilities

The `timeout` attribute is configuration metadata. It specifies the intended execution time limit but does not enforce a timeout by itself.

Similarly, `needs_password` indicates a password requirement but is not enforced by the registry.

Actual timeout enforcement, password handling, exception isolation, and database conversion belong to the worker responsible for executing analyzers.

## Testing

From the backend directory, run:

```bash
uv run pytest tests/test_analyzers.py -v
uv run pytest
uv run ruff check .
```

The analyzer tests cover:

- Abstract base class enforcement.
- Valid and invalid result statuses.
- Independent result defaults.
- Immutable analyzer context.
- Password exclusion from default context representations.
- Automatic plugin discovery.
- Duplicate and invalid analyzer names.
- Regression test for registering aliased analyzer classes only once.
- MIME and deep-scan filtering.
- File-size analysis and filesystem errors.

The tests also verify that new plugins can be discovered without modifying the registry and that discovery order remains deterministic.

## Security Considerations

Analyzer discovery should be limited to trusted Python modules inside the configured plugin package. The registry imports discovered modules, so arbitrary uploaded files must never be treated as plugins or executed.

The `FileSizeAnalyzer` uses `Path.stat()` to inspect file metadata instead of unnecessarily reading the entire file into memory.

It checks that the input is a regular file and handles filesystem errors using `OSError`, returning an error result rather than exposing internal exception details.

Regular-file validation alone does not guarantee that a path belongs to an authorized upload directory. Input and output path validation must be handled by the trusted execution layer.

Passwords should not appear in logs. The `repr=False` setting on `AnalyzerContext.password` helps prevent accidental disclosure through the default object representation, but does not automatically sanitize other logging or serialization operations.

## Verification Results

The implementation was tested locally using Python 3.12.16.

| Test Suite | Result |
|---|---|
| Existing backend tests | 50 passed |
| Analyzer-specific tests | 30 passed |
| Complete backend test suite | 80 passed |

One existing Starlette deprecation warning remains unrelated to the analyzer implementation.

## References

- [Python Abstract Base Classes](https://docs.python.org/3/library/abc.html)
- [Python Dataclasses](https://docs.python.org/3/library/dataclasses.html)
- [Python pkgutil](https://docs.python.org/3/library/pkgutil.html)
- [Python importlib](https://docs.python.org/3/library/importlib.html)
- [Python inspect](https://docs.python.org/3/library/inspect.html)
- [Tartarus Security Guidelines](../../SECURITY.md)