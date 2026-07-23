"""Locked state operations for the bounded generation job manager."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Callable

from generation_progress import (
    GenerationStage,
    ProgressEvent,
    default_percent,
    normalize_message,
    stage_rank,
    stage_value,
)
from web.generation_job_models import JobRecord, JobSnapshot

TERMINAL_STATES = frozenset({"complete", "failed", "cancelled"})


def timestamp() -> str:
    return datetime.now(UTC).isoformat()


def snapshot(job: JobRecord) -> JobSnapshot:
    return JobSnapshot(
        job.job_id,
        job.project_id,
        job.state,
        job.stage,
        job.percent,
        job.message,
        job.created_at,
        job.started_at,
        job.updated_at,
        job.finished_at,
        job.preview is not None,
        tuple(dict(event) for event in job.events),
    )


def safe_error(
    formatter: Callable[[Exception], str],
    error: Exception,
    generic_failure: str,
) -> str:
    try:
        message = formatter(error)
    except Exception:
        message = generic_failure
    return normalize_message(message, generic_failure) if isinstance(message, str) else generic_failure


def record_event(manager: Any, job: JobRecord, event: ProgressEvent) -> None:
    if not isinstance(event, ProgressEvent):
        raise TypeError("Generation callbacks must provide ProgressEvent values")
    stage = stage_value(event.stage)
    if stage_rank(stage) < stage_rank(job.stage):
        return
    percent = event.percent if event.percent is not None else default_percent(stage)
    if percent is None:
        percent = job.percent
    percent = max(job.percent, percent)
    message = normalize_message(event.message, "Generation is in progress.")
    job.events.append(
        {
            "stage": stage,
            "percent": percent,
            "message": message,
            "timestamp": event.occurred_at,
        }
    )
    del job.events[: max(0, len(job.events) - manager.max_events_per_job)]
    job.stage = stage
    job.percent = percent
    job.message = message
    job.updated_at = timestamp()
    if event.artwork_bytes is not None and stage == GenerationStage.ARTWORK_READY.value:
        store_preview(manager, job, event.artwork_bytes)


def store_preview(manager: Any, job: JobRecord, data: bytes) -> None:
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("Artwork preview must be bytes")
    preview = bytes(data)
    if len(preview) > manager.max_preview_bytes:
        return
    clear_preview(manager, job)
    evict_preview_bytes(manager, len(preview))
    job.preview = preview
    manager._preview_bytes += len(preview)


def evict_preview_bytes(manager: Any, required: int) -> None:
    for candidate in manager._jobs.values():
        if manager._preview_bytes + required <= manager.max_preview_bytes:
            return
        if candidate.preview is not None:
            clear_preview(manager, candidate)


def clear_preview(manager: Any, job: JobRecord) -> None:
    if job.preview is not None:
        manager._preview_bytes -= len(job.preview)
        job.preview = None


def evict_completed(manager: Any) -> None:
    while len(manager._jobs) >= manager.max_retained_jobs:
        candidate_id = next(
            (
                identifier
                for identifier, candidate in manager._jobs.items()
                if candidate.state in TERMINAL_STATES
            ),
            None,
        )
        if candidate_id is None:
            return
        candidate = manager._jobs.pop(candidate_id)
        if manager._latest_by_project.get(candidate.project_id) == candidate_id:
            manager._latest_by_project.pop(candidate.project_id, None)
        clear_preview(manager, candidate)


def finish_cancelled(manager: Any, job: JobRecord, message: str) -> None:
    clear_preview(manager, job)
    record_event(
        manager,
        job,
        ProgressEvent(GenerationStage.FAILED, message, percent=job.percent),
    )
    job.state = "cancelled"
    job.finished_at = timestamp()
