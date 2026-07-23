"""Safe public job views and internal state records."""

from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Callable

from generation_progress import (
    MAX_PROGRESS_MESSAGE_LENGTH,
    GenerationStage,
    ProgressCallback,
    normalize_message,
    stage_value,
)

JOB_STATES = frozenset({"queued", "running", "complete", "failed", "cancelled"})


class GenerationJobError(RuntimeError):
    """Base error for job admission and lifecycle failures."""


class DuplicateGenerationJobError(GenerationJobError):
    """Raised when a project already has a queued or running generation."""


class GenerationJobCapacityError(GenerationJobError):
    """Raised when bounded retained job state cannot admit another job."""


class GenerationManagerShutdownError(GenerationJobError):
    """Raised when a job is submitted after application shutdown begins."""


@dataclass(frozen=True)
class JobSnapshot:
    """Safe immutable view of one job, without candidate data or binary bytes."""

    job_id: str | None
    project_id: str
    state: str
    stage: str
    percent: int
    message: str
    created_at: str | None
    started_at: str | None
    updated_at: str | None
    finished_at: str | None
    preview_available: bool
    events: tuple[dict[str, Any], ...] = ()

    def __post_init__(self) -> None:
        if self.job_id is not None and (
            not isinstance(self.job_id, str) or not self.job_id
        ):
            raise TypeError("Job ID must be a string or None")
        if not isinstance(self.project_id, str) or not self.project_id:
            raise TypeError("Project ID must be a string")
        if self.state not in JOB_STATES | {"idle"}:
            raise ValueError("Unknown generation job state")
        if self.stage != "idle":
            object.__setattr__(self, "stage", stage_value(self.stage))
        if isinstance(self.percent, bool) or not isinstance(self.percent, int):
            raise TypeError("Job percent must be an integer")
        if not 0 <= self.percent <= 100:
            raise ValueError("Job percent must be from 0 through 100")
        if not isinstance(self.message, str):
            raise TypeError("Job message must be a string")
        object.__setattr__(
            self,
            "message",
            normalize_message(self.message, "Generation status is unavailable."),
        )
        if not isinstance(self.preview_available, bool):
            raise TypeError("Preview availability must be boolean")
        for value in (
            self.created_at,
            self.started_at,
            self.updated_at,
            self.finished_at,
        ):
            _validate_timestamp(value)
        for event in self.events:
            _validate_event(event)

    @property
    def active(self) -> bool:
        return self.state in {"queued", "running"}

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "project_id": self.project_id,
            "state": self.state,
            "stage": self.stage,
            "percent": self.percent,
            "message": self.message,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "finished_at": self.finished_at,
            "preview_available": self.preview_available,
            "active": self.active,
            "events": [_event_dict(event) for event in self.events],
        }


@dataclass
class JobRecord:
    job_id: str
    project_id: str
    operation: Callable[[ProgressCallback], Any]
    state: str = "queued"
    stage: str = GenerationStage.QUEUED.value
    percent: int = 0
    message: str = "Generation is queued."
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    started_at: str | None = None
    updated_at: str | None = None
    finished_at: str | None = None
    preview: bytes | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    future: Future[Any] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.job_id, str) or not self.job_id:
            raise TypeError("Job ID must be a non-empty string")
        if not isinstance(self.project_id, str) or not self.project_id:
            raise TypeError("Project ID must be a non-empty string")
        if self.state not in JOB_STATES:
            raise ValueError("Unknown generation job state")
        self.stage = stage_value(self.stage)
        if not isinstance(self.message, str):
            raise TypeError("Job message must be a string")
        self.message = normalize_message(self.message, "Generation is queued.")
        for value in (
            self.created_at,
            self.started_at,
            self.updated_at,
            self.finished_at,
        ):
            _validate_timestamp(value)
        if self.preview is not None:
            if not isinstance(self.preview, (bytes, bytearray, memoryview)):
                raise TypeError("Job preview must be bytes or None")
            self.preview = bytes(self.preview)


def _validate_event(event: object) -> None:
    if not isinstance(event, dict):
        raise TypeError("Job events must be dictionaries")
    if not isinstance(event.get("stage"), str):
        raise TypeError("Job event stage must be a string")
    stage_value(event["stage"])
    percent = event.get("percent")
    if isinstance(percent, bool) or not isinstance(percent, int) or not 0 <= percent <= 100:
        raise ValueError("Job event percent is invalid")
    if not isinstance(event.get("message"), str):
        raise TypeError("Job event message must be a string")
    if len(event["message"]) > MAX_PROGRESS_MESSAGE_LENGTH:
        raise ValueError("Job event message is too long")
    if not isinstance(event.get("timestamp"), str):
        raise TypeError("Job event timestamp must be a string")
    _validate_timestamp(event["timestamp"])


def _event_dict(event: dict[str, Any]) -> dict[str, str | int]:
    _validate_event(event)
    return {
        "stage": event["stage"],
        "percent": event["percent"],
        "message": normalize_message(
            event["message"],
            "Generation status is unavailable.",
        ),
        "timestamp": event["timestamp"],
    }


def _validate_timestamp(value: object) -> None:
    if value is not None and (
        not isinstance(value, str) or not value or len(value) > 64
    ):
        raise TypeError("Job timestamp must be a bounded string or None")
    if isinstance(value, str):
        try:
            datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("Job timestamp must be ISO-8601") from exc
