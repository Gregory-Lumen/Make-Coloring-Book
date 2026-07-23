"""Admission, reservation, and worker lifecycle for generation jobs."""

from __future__ import annotations

import logging
import uuid
from typing import Any, Callable

from generation_progress import GenerationStage, ProgressCallback, ProgressEvent
from web.generation_job_models import (
    DuplicateGenerationJobError,
    GenerationJobCapacityError,
    GenerationJobError,
    GenerationManagerShutdownError,
    JobRecord,
    JobSnapshot,
)
from web.generation_job_state import (
    clear_preview,
    evict_completed,
    finish_cancelled,
    record_event,
    safe_error,
    snapshot,
    timestamp,
)

log = logging.getLogger(__name__)
GENERIC_FAILURE = "Generation failed unexpectedly. Check the server log for details."
ACTIVE_STATES = frozenset({"queued", "running"})


class _ProjectOperationLease:
    def __init__(self, manager: Any, project_id: str) -> None:
        self._manager = manager
        self.project_id = project_id
        self._released = False
        self._claimed = False
        self._transferred = False

    def claim(self) -> None:
        with self._manager._lock:
            if self._released or self._claimed:
                raise GenerationJobError(
                    "Project operation reservation is no longer available"
                )
            if self.project_id not in self._manager._exclusive_projects:
                raise GenerationJobError(
                    "Project operation reservation is no longer available"
                )
            self._claimed = True

    def transfer(self) -> None:
        with self._manager._lock:
            if self._released or not self._claimed or self._transferred:
                raise GenerationJobError(
                    "Project operation reservation is no longer available"
                )
            self._transferred = True

    def release(self) -> None:
        with self._manager._lock:
            if self._released or self._transferred:
                return
            self._released = True
            self._manager._exclusive_projects.discard(self.project_id)

    def release_owned(self) -> None:
        with self._manager._lock:
            if self._released:
                return
            self._released = True
            self._manager._exclusive_projects.discard(self.project_id)

    def __enter__(self) -> "_ProjectOperationLease":
        return self

    def __exit__(self, _type: object, _value: object, _traceback: object) -> None:
        self.release()


class GenerationJobLifecycle:
    """Methods that coordinate reservation ownership and worker completion."""

    def start(
        self,
        project_id: str,
        operation: Callable[[ProgressCallback], Any],
        *,
        reservation: _ProjectOperationLease | None = None,
    ) -> JobSnapshot:
        """Admit and queue a job without waiting for the operation to finish."""

        owned_reservation = self._owned_reservation(reservation)
        transferred = False
        try:
            if not isinstance(project_id, str) or not project_id:
                raise TypeError("Project ID must be a non-empty string")
            if not callable(operation):
                raise TypeError("Generation operation must be callable")
            with self._lock:
                self._validate_start_reservation(project_id, reservation)
                self._validate_start_capacity(project_id)
                if reservation is not None:
                    reservation.claim()
                job = JobRecord(uuid.uuid4().hex, project_id, operation)
                record_event(
                    self,
                    job,
                    ProgressEvent(
                        GenerationStage.QUEUED,
                        "Generation is queued.",
                        percent=0,
                    ),
                )
                self._jobs[job.job_id] = job
                self._latest_by_project[project_id] = job.job_id
                try:
                    job.future = self._executor.submit(self._run, job.job_id)
                except BaseException:
                    self._jobs.pop(job.job_id, None)
                    if self._latest_by_project.get(project_id) == job.job_id:
                        self._latest_by_project.pop(project_id, None)
                    raise
                if reservation is not None:
                    try:
                        self._reservations[job.job_id] = reservation
                        reservation.transfer()
                    except BaseException:
                        self._reservations.pop(job.job_id, None)
                        raise
                    transferred = True
                return snapshot(job)
        finally:
            if owned_reservation and not transferred:
                reservation.release()

    def begin_generation(self, project_id: str) -> _ProjectOperationLease:
        """Reserve a project before preparing a generation candidate."""

        return self._begin_exclusive(project_id)

    def begin_rebuild(self, project_id: str) -> _ProjectOperationLease:
        """Reserve a project before a synchronous contour rebuild reads state."""

        return self._begin_exclusive(project_id)

    def _begin_exclusive(self, project_id: str) -> _ProjectOperationLease:
        with self._lock:
            if self._shutting_down:
                raise GenerationManagerShutdownError(
                    "Generation manager is shutting down"
                )
            current_id = self._latest_by_project.get(project_id)
            current = self._jobs.get(current_id) if current_id else None
            if (
                project_id in self._exclusive_projects
                or current is not None
                and current.state in ACTIVE_STATES
            ):
                raise DuplicateGenerationJobError(
                    f"Generation already in progress for project {project_id}"
                )
            self._exclusive_projects.add(project_id)
            return _ProjectOperationLease(self, project_id)

    def _owned_reservation(
        self, reservation: _ProjectOperationLease | None
    ) -> bool:
        return (
            isinstance(reservation, _ProjectOperationLease)
            and reservation._manager is self
        )

    def _validate_start_reservation(
        self,
        project_id: str,
        reservation: _ProjectOperationLease | None,
    ) -> None:
        if self._shutting_down:
            raise GenerationManagerShutdownError(
                "Generation manager is shutting down"
            )
        if reservation is None:
            if project_id in self._exclusive_projects:
                raise DuplicateGenerationJobError(
                    f"Project operation already in progress for project {project_id}"
                )
            return
        if not self._owned_reservation(reservation):
            raise GenerationJobError(
                "Project operation reservation does not belong to this manager"
            )
        if reservation.project_id != project_id:
            raise GenerationJobError(
                "Project operation reservation does not match the job"
            )

    def _validate_start_capacity(
        self,
        project_id: str,
    ) -> None:
        current_id = self._latest_by_project.get(project_id)
        current = self._jobs.get(current_id) if current_id else None
        if current is not None and current.state in ACTIVE_STATES:
            raise DuplicateGenerationJobError(
                f"Generation already in progress for project {project_id}"
            )
        evict_completed(self)
        if len(self._jobs) >= self.max_retained_jobs:
            raise GenerationJobCapacityError("Generation job history is full")

    def shutdown(self, *, wait: bool = True) -> None:
        """Cancel queued work and let running provider calls finish naturally."""

        with self._lock:
            if not self._shutting_down:
                self._shutting_down = True
                queued = [job for job in self._jobs.values() if job.state == "queued"]
                for job in queued:
                    cancelled = job.future.cancel() if job.future is not None else True
                    if cancelled:
                        finish_cancelled(
                            self,
                            job,
                            "Generation was cancelled because the server is shutting down.",
                        )
                        self._release_reservation(job.job_id)
                for job in self._jobs.values():
                    if job.state == "running":
                        job.message = (
                            "Server shutdown started; the current provider call will finish."
                        )
                        job.updated_at = timestamp()
        self._executor.shutdown(wait=wait, cancel_futures=True)

    def _run(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state != "queued":
                return
            if self._shutting_down:
                finish_cancelled(
                    self,
                    job,
                    "Generation was cancelled because the server is shutting down.",
                )
                self._release_reservation(job_id)
                return
            job.state = "running"
            job.started_at = timestamp()
            job.updated_at = job.started_at
        try:
            job.operation(lambda event: self._progress(job_id, event))
        except Exception as exc:
            with self._lock:
                job = self._jobs.get(job_id)
                if job is None:
                    return
                message = safe_error(self._error_formatter, exc, GENERIC_FAILURE)
                clear_preview(self, job)
                record_event(
                    self,
                    job,
                    ProgressEvent(GenerationStage.FAILED, message, percent=job.percent),
                )
                job.state = "failed"
                job.finished_at = timestamp()
            log.error("Background generation failed (%s)", exc.__class__.__name__)
        else:
            with self._lock:
                job = self._jobs.get(job_id)
                if job is None:
                    return
                clear_preview(self, job)
                record_event(
                    self,
                    job,
                    ProgressEvent(GenerationStage.COMPLETE, "Generation complete.", percent=100),
                )
                job.state = "complete"
                job.finished_at = timestamp()
        finally:
            self._release_reservation(job_id)

    def _release_reservation(self, job_id: str) -> None:
        with self._lock:
            reservation = self._reservations.pop(job_id, None)
        if reservation is not None:
            reservation.release_owned()

    def _progress(self, job_id: str, event: object) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state not in ACTIVE_STATES:
                return
            try:
                record_event(self, job, event)
            except (TypeError, ValueError):
                record_event(
                    self,
                    job,
                    ProgressEvent(
                        job.stage,
                        "Generation is in progress.",
                        percent=job.percent,
                    ),
                )
