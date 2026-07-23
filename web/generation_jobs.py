"""Thread-safe public manager for non-blocking project generation."""

from __future__ import annotations

import threading
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

from generation_progress import ProgressCallback
from web.generation_job_lifecycle import (
    ACTIVE_STATES,
    GENERIC_FAILURE,
    GenerationJobLifecycle,
    _ProjectOperationLease,
)
from web.generation_job_models import (
    DuplicateGenerationJobError,
    GenerationJobCapacityError,
    GenerationJobError,
    GenerationManagerShutdownError,
    JobRecord,
    JobSnapshot,
)
from web.generation_job_state import snapshot


class GenerationJobManager(GenerationJobLifecycle):
    """Own a bounded worker pool and thread-safe observable generation state."""

    def __init__(
        self,
        *,
        max_workers: int = 2,
        max_retained_jobs: int = 32,
        max_preview_bytes: int = 8 * 1024 * 1024,
        max_events_per_job: int = 128,
        error_formatter: Callable[[Exception], str] | None = None,
    ) -> None:
        if min(
            max_workers, max_retained_jobs, max_preview_bytes, max_events_per_job
        ) < 1:
            raise ValueError("Generation job limits must be positive")
        self.max_workers = max_workers
        self.max_retained_jobs = max_retained_jobs
        self.max_preview_bytes = max_preview_bytes
        self.max_events_per_job = max_events_per_job
        self._error_formatter = error_formatter or (lambda _error: GENERIC_FAILURE)
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="chompsaw-generation",
        )
        self._lock = threading.RLock()
        self._jobs: OrderedDict[str, JobRecord] = OrderedDict()
        self._latest_by_project: dict[str, str] = {}
        self._exclusive_projects: set[str] = set()
        self._reservations: dict[str, _ProjectOperationLease] = {}
        self._preview_bytes = 0
        self._shutting_down = False

    @property
    def executor(self) -> ThreadPoolExecutor:
        """Expose the executor for lifecycle tests without exposing job internals."""

        return self._executor

    @property
    def retained_job_count(self) -> int:
        with self._lock:
            return len(self._jobs)

    @property
    def retained_preview_bytes(self) -> int:
        with self._lock:
            return self._preview_bytes

    def wait(self, job_id: str, timeout: float | None = None) -> Any:
        """Wait for one job from a worker/test caller, never from an HTTP route."""

        with self._lock:
            job = self._jobs.get(job_id)
            future: Future[Any] | None = job.future if job is not None else None
        if future is None:
            raise GenerationJobError("Unknown generation job")
        return future.result(timeout=timeout)

    def is_active(self, project_id: str) -> bool:
        with self._lock:
            identifier = self._latest_by_project.get(project_id)
            job = self._jobs.get(identifier) if identifier else None
            return job is not None and job.state in ACTIVE_STATES

    def snapshot(self, project_id: str, job_id: str | None = None) -> JobSnapshot:
        with self._lock:
            identifier = job_id or self._latest_by_project.get(project_id)
            job = self._jobs.get(identifier) if identifier else None
            if job is None or job.project_id != project_id:
                return JobSnapshot(
                    None,
                    project_id,
                    "idle",
                    "idle",
                    0,
                    "No generation job has been started.",
                    None,
                    None,
                    None,
                    None,
                    False,
                )
            return snapshot(job)

    get_status = snapshot

    def preview(self, project_id: str, job_id: str | None = None) -> bytes | None:
        """Return only the latest job's transient in-memory artwork preview."""

        with self._lock:
            identifier = job_id or self._latest_by_project.get(project_id)
            job = self._jobs.get(identifier) if identifier else None
            if (
                job is None
                or job.project_id != project_id
                or job.state not in ACTIVE_STATES
                or job.preview is None
            ):
                return None
            return bytes(job.preview)
