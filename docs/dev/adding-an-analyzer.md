# Adding an analyzer

Add one Python module under [backend/app/analyzers](../../backend/app/analyzers/).
Use [file_size.py](../../backend/app/analyzers/file_size.py) as the smallest
working example. The registry discovers concrete subclasses of
`BaseAnalyzer` defined in that directory. No registration list needs editing.

## Declare the contract

- Use a unique lowercase `name` suitable for a saved tool result and a
  human-readable `label`.
- List the exact `supported_mimes` that the analyzer handles. Read the
  MIME value validated by the upload layer.
- Set `deep_only = True` for an opt-in analyzer and
  `needs_password = True` if it cannot run without a passphrase.
- Set `timeout` in seconds. The worker is responsible for enforcing it.

Implement `run(ctx)` and return an `AnalyzerResult`. Use `found` when
there is a useful result, `nothing` when analysis succeeds without a
finding, and `error` for an expected failure. The registry plans
`skipped` results before execution. A worker can report `timeout`
when a run exceeds its budget.

Keep the summary short. Use `output` for optional text and `meta` for
JSON-compatible values. Write generated files under `ctx.result_dir`
and list their relative paths in `files`. Use the provided paths and
never include passphrases in returned data, exception messages, or logs.
Do not perform work when the module is imported.

## Worker integration

Call `discover_analyzers()` once per worker process. For each upload,
construct its `AnalyzerContext` and call `plan_analyzers()`. Persist
skipped results as such. For other entries, invoke `run(ctx)` through
the worker's timeout and error handling.

The analyzer result is an execution contract. The existing
`ToolResult` storage model has a different status vocabulary and
expects structured output, so the worker should map statuses and pack
the text and metadata when saving.

From `backend/`, run `uv run --locked pytest tests/test_analyzers.py`.
For a new analyzer, add a small focused test using a synthetic fixture
and check how it responds to missing or unsupported input.
