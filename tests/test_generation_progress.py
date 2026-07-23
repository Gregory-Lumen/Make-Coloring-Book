from io import BytesIO
import threading

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from contour import ContourExtractor
from project_store import ProjectStore
from web.app import create_app
from web.generation_jobs import GenerationJobManager


def png() -> bytes:
    output = BytesIO()
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    ImageDraw.Draw(image).ellipse((8, 8, 56, 56), fill=(0, 0, 0, 255))
    image.save(output, "PNG")
    return output.getvalue()


class BlockingImage:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = 0
        self._lock = threading.Lock()

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        del prompt, size
        with self._lock:
            self.calls += 1
        self.started.set()
        assert self.release.wait(timeout=10)
        return png()

    def edit_image(self, image_bytes: bytes, prompt: str, size: str = "1024x1024") -> bytes:
        del image_bytes, prompt, size
        return self.generate_image("", "")


class ImmediateImage:
    def __init__(self) -> None:
        self.fail = False

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        del prompt, size
        if self.fail:
            raise RuntimeError("provider secret should not reach the user")
        return png()

    def edit_image(self, image_bytes: bytes, prompt: str, size: str = "1024x1024") -> bytes:
        return self.generate_image(prompt, size)


def form(project_type: str, prompt: str) -> dict[str, str]:
    return {
        "project_type": project_type,
        "prompt": prompt,
        "style": "simple line art",
        "width_mm": "50" if project_type == "keychain" else "100",
        "height_mm": "50" if project_type == "keychain" else "100",
        "simplify_tolerance": "0.002",
        "padding": "0",
        "hole_diameter_mm": "6",
        "safe_web_mm": "2",
        "thickness_mm": "3",
        "fit_allowance_mm": "1",
        "stand_count": "auto",
    }


def create_project(client: TestClient, project_type: str = "keychain") -> str:
    response = client.post(
        "/projects/new",
        data=form(project_type, "a sunny meadow"),
        follow_redirects=False,
    )
    assert response.status_code == 303
    return response.headers["location"].rsplit("/", 1)[1]


def start(client: TestClient, project_id: str, project_type: str = "keychain"):
    response = client.post(
        f"/projects/{project_id}/generate",
        data=form(project_type, "a sunny meadow"),
        follow_redirects=False,
    )
    return response


def test_start_is_promptly_non_blocking_and_health_remains_responsive(tmp_path):
    provider = BlockingImage()
    app = create_app(tmp_path / "characters", tmp_path / "projects", artwork_client=provider)
    client = TestClient(app)
    project_id = create_project(client)

    response = start(client, project_id)

    assert response.status_code == 303
    assert provider.started.wait(timeout=5)
    assert client.get("/health").json()["status"] == "ok"
    status = client.get(f"/projects/{project_id}/generation-status").json()
    assert status["state"] in {"queued", "running"}
    provider.release.set()
    app.state.generation_manager.wait(status["job_id"], timeout=10)
    app.state.generation_manager.shutdown()


def test_stage_order_and_percentages_are_monotonic(tmp_path):
    app = create_app(
        tmp_path / "characters",
        tmp_path / "projects",
        artwork_client=ImmediateImage(),
    )
    client = TestClient(app)
    project_id = create_project(client)

    response = start(client, project_id)
    assert response.status_code == 303
    status = client.get(f"/projects/{project_id}/generation-status").json()
    app.state.generation_manager.wait(status["job_id"], timeout=10)
    status = client.get(f"/projects/{project_id}/status").json()
    stages = [event["stage"] for event in status["events"]]
    assert stages == [
        "queued",
        "resolving prompt",
        "preparing character identity",
        "generating canonical reference",
        "enriching identity",
        "generating composition",
        "artwork ready",
        "extracting contour",
        "building keychain/standee geometry",
        "laying out A4 pages",
        "exporting PDF/preview",
        "committing project",
        "complete",
    ]
    assert [event["percent"] for event in status["events"]] == sorted(
        event["percent"] for event in status["events"]
    )
    assert status["state"] == "complete"
    assert client.get(f"/projects/{project_id}/download.pdf").status_code == 200
    app.state.generation_manager.shutdown()


def test_multi_character_events_include_safe_ordinals(tmp_path):
    source = tmp_path / "book" / "refs"
    source.mkdir(parents=True)
    source.joinpath("Fairy.png").write_bytes(png())
    source.joinpath("Dragon.png").write_bytes(png())
    source.joinpath("enriched_descriptions.json").write_text(
        '{"Fairy":"small wings","Dragon":"friendly scales"}',
        encoding="utf-8",
    )
    from character_library import CharacterLibrary

    library = CharacterLibrary(tmp_path / "characters")
    library.import_existing(tmp_path / "book", name="Fairy", description="small wings")
    library.import_existing(tmp_path / "book", name="Dragon", description="friendly scales")
    app = create_app(library.root, tmp_path / "projects", artwork_client=ImmediateImage())
    client = TestClient(app)
    project_id = create_project(client, "standee")
    response = client.post(
        f"/projects/{project_id}/generate",
        data=form("standee", "[Fairy] and [Dragon] waving"),
        follow_redirects=False,
    )
    assert response.status_code == 303
    status = client.get(f"/projects/{project_id}/status").json()
    app.state.generation_manager.wait(status["job_id"], timeout=10)
    messages = [event["message"] for event in client.get(
        f"/projects/{project_id}/status"
    ).json()["events"]]
    assert any("Fairy (1 of 2)" in message for message in messages)
    assert any("Dragon (2 of 2)" in message for message in messages)
    app.state.generation_manager.shutdown()


def test_artwork_preview_is_available_before_atomic_commit(tmp_path, monkeypatch):
    contour_started = threading.Event()
    contour_release = threading.Event()
    real_extractor = ContourExtractor

    class BlockingContour:
        def extract(self, *args, **kwargs):
            contour_started.set()
            assert contour_release.wait(timeout=10)
            return real_extractor().extract(*args, **kwargs)

    monkeypatch.setattr("web.app.ContourExtractor", BlockingContour)
    app = create_app(
        tmp_path / "characters",
        tmp_path / "projects",
        artwork_client=ImmediateImage(),
    )
    client = TestClient(app)
    project_id = create_project(client)

    assert start(client, project_id).status_code == 303
    assert contour_started.wait(timeout=5)
    status = client.get(f"/projects/{project_id}/status").json()
    assert any(event["stage"] == "artwork ready" for event in status["events"])
    assert status["preview_available"] is True
    assert client.get(f"/projects/{project_id}/generation-preview.png").status_code == 200
    assert ProjectStore(tmp_path / "projects").get(project_id).assets == {}
    contour_release.set()
    app.state.generation_manager.wait(status["job_id"], timeout=10)
    assert client.get(f"/projects/{project_id}/status").json()["state"] == "complete"
    app.state.generation_manager.shutdown()


def test_duplicate_project_start_is_rejected(tmp_path):
    provider = BlockingImage()
    app = create_app(tmp_path / "characters", tmp_path / "projects", artwork_client=provider)
    client = TestClient(app)
    project_id = create_project(client)
    assert start(client, project_id).status_code == 303
    assert provider.started.wait(timeout=5)
    duplicate = start(client, project_id)
    assert duplicate.status_code == 409
    provider.release.set()
    app.state.generation_manager.shutdown()


def test_generation_reservation_rejects_old_save_inputs_commit_race(tmp_path, monkeypatch):
    provider = BlockingImage()
    app = create_app(tmp_path / "characters", tmp_path / "projects", artwork_client=provider)
    client = TestClient(app)
    project_id = create_project(client)
    assert start(client, project_id).status_code == 303
    assert provider.started.wait(timeout=5)

    save_inputs_reached = threading.Event()

    def old_boundary(*args, **kwargs):
        save_inputs_reached.set()
        raise AssertionError("stale candidate preparation must not cross the reservation")

    monkeypatch.setattr(app.state.project_store, "save_inputs", old_boundary)
    rejected = start(client, project_id)

    assert rejected.status_code == 409
    assert not save_inputs_reached.is_set()
    assert provider.calls == 1
    provider.release.set()
    first = client.get(f"/projects/{project_id}/status").json()
    app.state.generation_manager.wait(first["job_id"], timeout=10)
    app.state.generation_manager.shutdown()


def test_failed_job_is_sanitized_and_previous_generation_remains(tmp_path):
    provider = ImmediateImage()
    app = create_app(tmp_path / "characters", tmp_path / "projects", artwork_client=provider)
    client = TestClient(app)
    project_id = create_project(client)
    assert start(client, project_id).status_code == 303
    first = client.get(f"/projects/{project_id}/status").json()
    app.state.generation_manager.wait(first["job_id"], timeout=10)
    before = ProjectStore(tmp_path / "projects").get(project_id)
    provider.fail = True
    assert start(client, project_id).status_code == 303
    second = client.get(f"/projects/{project_id}/status").json()
    app.state.generation_manager.wait(second["job_id"], timeout=10)
    failed = client.get(f"/projects/{project_id}/status").json()
    assert failed["state"] == "failed"
    assert "secret" not in failed["message"]
    assert ProjectStore(tmp_path / "projects").get(project_id) == before
    assert client.get(f"/projects/{project_id}/preview.png").status_code == 200
    app.state.generation_manager.shutdown()


def test_completed_jobs_and_preview_memory_are_bounded():
    manager = GenerationJobManager(
        max_workers=1,
        max_retained_jobs=2,
        max_preview_bytes=8,
    )
    for project_id in ("one", "two", "three", "four"):
        snapshot = manager.start(
            project_id,
            lambda callback: callback(
                __import__("generation_progress").ProgressEvent(
                    "artwork ready", "ready", artwork_bytes=b"123456"
                )
            ),
        )
        manager.wait(snapshot.job_id, timeout=10)
    assert manager.retained_job_count <= 2
    assert manager.retained_preview_bytes <= 8
    manager.shutdown()


def test_no_js_project_response_has_refresh_fallback(tmp_path):
    provider = BlockingImage()
    app = create_app(tmp_path / "characters", tmp_path / "projects", artwork_client=provider)
    client = TestClient(app)
    project_id = create_project(client)
    assert start(client, project_id).status_code == 303
    assert provider.started.wait(timeout=5)
    page = client.get(f"/projects/{project_id}")
    assert 'http-equiv="refresh"' in page.text
    assert "JavaScript is disabled" in page.text
    provider.release.set()
    app.state.generation_manager.shutdown()


def test_manager_cancels_queued_jobs_and_waits_for_running_job():
    manager = GenerationJobManager(max_workers=1)
    started = threading.Event()
    release = threading.Event()

    first = manager.start("one", lambda _callback: (started.set(), release.wait(10)))
    second = manager.start("two", lambda _callback: None)
    assert started.wait(timeout=5)
    manager.shutdown(wait=False)
    assert manager.snapshot("two").state == "cancelled"
    release.set()
    manager.shutdown(wait=True)
    assert manager.snapshot("one").state == "complete"
    assert first.job_id != second.job_id
