"""Pydantic model for the result of one analyzer run."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ToolStatus = Literal["ok", "error", "skipped"]


class ToolResult(BaseModel):
    """What a single analyzer found for a submission."""

    model_config = ConfigDict(extra="forbid")

    submission_id: str = Field(min_length=1)
    tool: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_.-]+$")
    status: ToolStatus
    summary: str = Field(min_length=1, max_length=500)
    output: dict[str, Any] = Field(default_factory=dict)
    files: list[str] = Field(default_factory=list)
    duration_ms: int = Field(ge=0)

    @field_validator("files")
    @classmethod
    def files_must_not_be_blank(cls, value: list[str]) -> list[str]:
        if any(not path.strip() for path in value):
            raise ValueError("files must not contain blank paths")
        return value

    def to_document(self) -> dict[str, Any]:
        """Return the MongoDB document for this result."""
        return self.model_dump()

    @classmethod
    def from_document(cls, document: Any) -> ToolResult:
        """Build a result from a MongoDB document, ignoring its ``_id``."""
        data = dict(document)
        data.pop("_id", None)
        return cls.model_validate(data)
