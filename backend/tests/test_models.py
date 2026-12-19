"""Validation tests for the MongoDB models."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from app.models import Submission, ToolResult, hash_options

SHA = "a" * 64
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def make_submission(**overrides: Any) -> Submission:
    data: dict[str, Any] = {
        "sha256": SHA,
        "filename": "cat.png",
        "mime": "image/png",
        "size": 1024,
        "created_at": NOW,
        "expires_at": NOW + timedelta(hours=24),
        "options": {"analyzers": ["lsb"], "password": None},
    }
    data.update(overrides)
    return Submission(**data)


def make_tool_result(**overrides: Any) -> ToolResult:
    data: dict[str, Any] = {
        "submission_id": "0f8fad5b-d9cb-469f-a165-70867728950e",
        "tool": "metadata",
        "status": "ok",
        "summary": "EXIF found",
        "output": {"make": "Canon"},
        "files": ["reports/metadata.json"],
        "duration_ms": 42,
    }
    data.update(overrides)
    return ToolResult(**data)


def test_submission_defaults() -> None:
    submission = make_submission()

    assert submission.status == "queued"
    assert submission.id
    assert submission.options_hash == hash_options(submission.options)


def test_options_hash_ignores_key_order() -> None:
    first = hash_options({"a": 1, "b": 2})
    second = hash_options({"b": 2, "a": 1})

    assert first == second


def test_options_hash_changes_with_options() -> None:
    light = make_submission(options={"analyzers": ["lsb"]})
    deep = make_submission(options={"analyzers": ["lsb", "metadata"]})

    assert light.options_hash != deep.options_hash


def test_options_hash_is_always_derived_from_options() -> None:
    submission = make_submission(options_hash="not-a-real-hash")

    assert submission.options_hash == hash_options(submission.options)


def test_sha256_is_normalised_to_lowercase() -> None:
    submission = make_submission(sha256="A" * 64)

    assert submission.sha256 == SHA


@pytest.mark.parametrize(
    "sha256",
    [
        "a" * 63,
        "a" * 65,
        "g" * 64,
        "",
        "not-a-hash",
    ],
)
def test_sha256_must_be_a_64_character_hex_string(sha256: str) -> None:
    with pytest.raises(ValidationError):
        make_submission(sha256=sha256)


@pytest.mark.parametrize("size", [0, -1, -1024])
def test_size_must_be_positive(size: int) -> None:
    with pytest.raises(ValidationError):
        make_submission(size=size)


def test_timestamps_must_be_timezone_aware() -> None:
    with pytest.raises(ValidationError):
        make_submission(created_at=datetime(2026, 12, 16, 12, 0))


def test_expires_at_must_be_after_created_at() -> None:
    with pytest.raises(ValidationError):
        make_submission(expires_at=NOW)


@pytest.mark.parametrize(
    "filename",
    ["../cat.png", "images/cat.png", "images\\cat.png", "..", "   "],
)
def test_filename_must_be_a_plain_name(filename: str) -> None:
    with pytest.raises(ValidationError):
        make_submission(filename=filename)


@pytest.mark.parametrize("mime", ["text/plain", "png", "image/", "IMAGE/PNG"])
def test_mime_must_be_an_image_type(mime: str) -> None:
    with pytest.raises(ValidationError):
        make_submission(mime=mime)


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        make_submission(password="secret")


def test_submission_survives_a_document_round_trip() -> None:
    submission = make_submission()

    document = submission.to_document()
    restored = Submission.from_document(document)

    assert document["_id"] == submission.id
    assert "id" not in document
    assert restored == submission


def test_tool_result_defaults() -> None:
    result = ToolResult(
        submission_id="0f8fad5b-d9cb-469f-a165-70867728950e",
        tool="lsb",
        status="ok",
        summary="No payload found",
        duration_ms=0,
    )

    assert result.output == {}
    assert result.files == []


@pytest.mark.parametrize("duration_ms", [-1, -500])
def test_duration_must_not_be_negative(duration_ms: int) -> None:
    with pytest.raises(ValidationError):
        make_tool_result(duration_ms=duration_ms)


@pytest.mark.parametrize("tool", ["", "LSB", "lsb scan", "lsb/scan"])
def test_tool_name_is_a_slug(tool: str) -> None:
    with pytest.raises(ValidationError):
        make_tool_result(tool=tool)


@pytest.mark.parametrize("summary", ["", "x" * 501])
def test_summary_length_is_bounded(summary: str) -> None:
    with pytest.raises(ValidationError):
        make_tool_result(summary=summary)


@pytest.mark.parametrize("status", ["done", "OK", "unknown"])
def test_tool_status_is_a_known_value(status: str) -> None:
    with pytest.raises(ValidationError):
        make_tool_result(status=status)


def test_tool_result_files_must_not_contain_blank_paths() -> None:
    with pytest.raises(ValidationError):
        make_tool_result(files=["reports/metadata.json", "  "])


def test_tool_result_ignores_the_mongo_id_on_read() -> None:
    document = make_tool_result().to_document()
    document["_id"] = "generated-by-mongo"

    restored = ToolResult.from_document(document)

    assert restored.tool == "metadata"


def test_options_hash_tracks_mutations_before_save() -> None:
    submission = make_submission()
    old_hash = submission.options_hash
    submission.options["analyzers"].append("metadata")
    document = submission.to_document()

    assert document["options_hash"] == hash_options(document["options"])
    assert document["options_hash"] != old_hash
