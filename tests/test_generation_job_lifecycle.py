import threading

import pytest

from web.generation_job_models import (
    GenerationJobCapacityError,
    GenerationJobError,
)
from web.generation_jobs import GenerationJobManager


def finish(manager: GenerationJobManager, project_id: str) -> None:
    lease = manager.begin_generation(project_id)
    snapshot = manager.start(project_id, lambda _progress: None, reservation=lease)
    manager.wait(snapshot.job_id, timeout=10)


def test_non_callable_start_releases_its_reservation():
    manager = GenerationJobManager()
    lease = manager.begin_generation("project")

    with pytest.raises(TypeError):
        manager.start("project", object(), reservation=lease)

    finish(manager, "project")
    manager.shutdown()


def test_invalid_project_start_releases_its_reservation():
    manager = GenerationJobManager()
    lease = manager.begin_generation("project")

    with pytest.raises(TypeError):
        manager.start("", lambda _progress: None, reservation=lease)

    finish(manager, "project")
    manager.shutdown()


def test_wrong_project_start_releases_only_its_manager_owned_lease():
    manager = GenerationJobManager()
    lease = manager.begin_generation("project")

    with pytest.raises(GenerationJobError):
        manager.start("other", lambda _progress: None, reservation=lease)

    finish(manager, "project")
    manager.shutdown()


def test_foreign_lease_is_not_released_by_the_receiving_manager():
    owner = GenerationJobManager()
    receiver = GenerationJobManager()
    lease = owner.begin_generation("project")

    with pytest.raises(GenerationJobError):
        receiver.start("project", lambda _progress: None, reservation=lease)

    with pytest.raises(GenerationJobError):
        owner.begin_generation("project")
    lease.release()
    receiver.shutdown()
    owner.shutdown()


def test_job_record_failure_releases_its_reservation(monkeypatch):
    manager = GenerationJobManager()
    lease = manager.begin_generation("project")

    def fail(*_args, **_kwargs):
        raise RuntimeError("record construction failed")

    monkeypatch.setattr("web.generation_job_lifecycle.JobRecord", fail)
    with pytest.raises(RuntimeError):
        manager.start("project", lambda _progress: None, reservation=lease)

    monkeypatch.undo()
    finish(manager, "project")
    manager.shutdown()


def test_executor_submit_failure_releases_its_reservation(monkeypatch):
    manager = GenerationJobManager()
    lease = manager.begin_generation("project")

    def fail(*_args, **_kwargs):
        raise RuntimeError("submit failed")

    monkeypatch.setattr(manager.executor, "submit", fail)
    with pytest.raises(RuntimeError):
        manager.start("project", lambda _progress: None, reservation=lease)

    monkeypatch.undo()
    finish(manager, "project")
    manager.shutdown()


def test_capacity_failure_releases_its_reservation():
    manager = GenerationJobManager(max_workers=1, max_retained_jobs=1)
    started = threading.Event()
    release = threading.Event()
    blocker = manager.begin_generation("first")
    manager.start(
        "first",
        lambda _progress: (started.set(), release.wait(timeout=10)),
        reservation=blocker,
    )
    assert started.wait(timeout=5)
    lease = manager.begin_generation("second")

    with pytest.raises(GenerationJobCapacityError):
        manager.start("second", lambda _progress: None, reservation=lease)

    release.set()
    manager.shutdown()
