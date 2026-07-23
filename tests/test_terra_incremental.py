import json
from dataclasses import dataclass
from io import BytesIO
from threading import Event

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from character_library import CharacterLibrary
from generation_progress import GenerationStage, ProgressEvent
from prompt_resolver import ResolvedPrompt
from project_store import ProjectStore
from web.app import create_app
from web.generation_jobs import GenerationJobManager
from web.workflow_steps import materialize_characters


def png() -> bytes:
    output = BytesIO()
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    ImageDraw.Draw(image).ellipse((8, 8, 56, 56), fill=(0, 0, 0, 255))
    image.save(output, "PNG")
    return output.getvalue()


class ImmediateImage:
    def __init__(self) -> None:
        self.block = False
        self.started = Event()
        self.release = Event()
        self.finished = Event()

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        del prompt, size
        if self.block:
            self.started.set()
            assert self.release.wait(timeout=10)
        self.finished.set()
        return png()

    def edit_image(self, image_bytes: bytes, prompt: str, size: str = "1024x1024") -> bytes:
        del image_bytes
        return self.generate_image(prompt, size)


def project_form(prompt: str = "a meadow") -> dict[str, str]:
    return {
        "project_type": "keychain",
        "prompt": prompt,
        "style": "simple line art",
        "width_mm": "50",
        "height_mm": "50",
        "simplify_tolerance": "0.002",
        "padding": "0",
        "hole_diameter_mm": "6",
        "safe_web_mm": "2",
    }


def make_project(client: TestClient) -> str:
    response = client.post("/projects/new", data=project_form(), follow_redirects=False)
    assert response.status_code == 303
    return response.headers["location"].rsplit("/", 1)[1]


def start(client: TestClient, project_id: str):
    return client.post(
        f"/projects/{project_id}/generate",
        data={key: value for key, value in project_form().items() if key != "project_type"},
        follow_redirects=False,
    )


def test_untrusted_progress_never_reaches_status_json():
    secret = "Authorization: Bearer private-token https://private.example"
    manager = GenerationJobManager(max_workers=1)

    def operation(callback):
        callback(b"raw-preview-secret")
        callback({"stage": "unknown", "message": secret})
        callback(
            ProgressEvent(
                GenerationStage.ARTWORK_READY,
                "safe",
                artwork_bytes=b"preview-bytes",
            )
        )
        callback(ProgressEvent(GenerationStage.GENERATING_COMPOSITION, secret))

    snapshot = manager.start("project", operation)
    manager.wait(snapshot.job_id, timeout=10)
    status = manager.snapshot("project").to_dict()

    serialized = json.dumps(status)
    assert "raw-preview-secret" not in serialized
    assert "preview-bytes" not in serialized
    assert secret not in serialized
    assert "unknown" not in serialized
    assert all(isinstance(event["message"], str) for event in status["events"])
    manager.shutdown()


def test_active_project_page_avoids_character_lock_work(tmp_path, monkeypatch):
    library = CharacterLibrary(tmp_path / "characters")
    record = library.create("Fairy", "A tiny fairy")
    entered = Event()
    release = Event()

    class GatedIdentity:
        def __init__(self, owned_library):
            self.library = owned_library

        def materialize(self, current, style=None, progress=None):
            del style, progress
            with self.library._character_lock(current.slug):
                entered.set()
                assert release.wait(timeout=10)
            return self.library.complete_identity(
                current,
                reference=png(),
                enriched_description="safe identity",
            )

    app = create_app(
        character_library=library,
        project_root=tmp_path / "projects",
        artwork_client=ImmediateImage(),
        identity_service_factory=lambda owned: GatedIdentity(owned),
    )
    client = TestClient(app)
    project_id = make_project(client)
    project = project_form("[Fairy] waves")
    del project["project_type"]
    assert client.post(
        f"/projects/{project_id}/generate",
        data=project,
        follow_redirects=False,
    ).status_code == 303
    assert entered.wait(timeout=10)

    def forbidden_list():
        raise AssertionError("active project page must not list characters")

    monkeypatch.setattr(library, "list", forbidden_list)
    assert client.get(f"/projects/{project_id}").status_code == 200
    assert client.get(f"/projects/{project_id}/status").status_code == 200
    assert client.get("/health").status_code == 200

    release.set()
    status = app.state.generation_manager.snapshot(project_id)
    app.state.generation_manager.wait(status.job_id, timeout=10)
    app.state.generation_manager.shutdown()
    app.state.project_store.close()
    library.close()


def test_rebuild_is_rejected_before_active_job_can_commit(tmp_path):
    provider = ImmediateImage()
    app = create_app(tmp_path / "characters", tmp_path / "projects", artwork_client=provider)
    client = TestClient(app)
    project_id = make_project(client)
    assert start(client, project_id).status_code == 303
    first = app.state.generation_manager.snapshot(project_id)
    app.state.generation_manager.wait(first.job_id, timeout=10)

    provider.block = True
    provider.started.clear()
    provider.release.clear()
    assert start(client, project_id).status_code == 303
    assert provider.started.wait(timeout=10)

    rejected = client.post(
        f"/projects/{project_id}/rebuild",
        data={"padding": "0.01"},
        follow_redirects=False,
    )
    assert rejected.status_code == 409
    assert 'data-rebuild-submit' in rejected.text
    assert 'data-rebuild-submit disabled' in rejected.text

    provider.release.set()
    second = app.state.generation_manager.snapshot(project_id)
    app.state.generation_manager.wait(second.job_id, timeout=10)
    with ProjectStore(tmp_path / "projects") as store:
        assert store.get(project_id).generation == 2
    app.state.generation_manager.shutdown()


def test_lifespan_drains_provider_before_closing_owned_stores(tmp_path):
    provider = ImmediateImage()
    provider.block = True
    app = create_app(tmp_path / "characters", tmp_path / "projects", artwork_client=provider)

    with TestClient(app) as client:
        project_id = make_project(client)
        assert start(client, project_id).status_code == 303
        assert provider.started.wait(timeout=10)
        provider.release.set()

    assert provider.finished.is_set()
    assert app.state.generation_manager.executor._shutdown
    assert app.state.character_library._storage._directories == {}
    assert app.state.project_store._storage.secure._directories == {}


@dataclass(frozen=True)
class _Record:
    id: str
    name: str
    slug: str
    is_complete: bool = True


def test_multi_character_preparation_events_are_exact_and_monotonic():
    records = (
        _Record("one", "Fairy", "fairy"),
        _Record("two", "Dragon", "dragon"),
    )

    class Identity:
        def materialize(self, record, style=None, progress=None):
            del style
            progress(
                ProgressEvent(
                    GenerationStage.GENERATING_CANONICAL_REFERENCE,
                    "provider detail is discarded",
                )
            )
            progress(
                ProgressEvent(
                    GenerationStage.ENRICHING_IDENTITY,
                    "provider detail is discarded",
                )
            )
            return record

    events: list[ProgressEvent] = []
    materialize_characters(
        ResolvedPrompt("scene", records),
        "line art",
        Identity(),
        events.append,
    )

    assert [event.stage for event in events] == [
        GenerationStage.PREPARING_CHARACTER_IDENTITIES
    ] * 6
    assert [event.percent for event in events] == [10, 14, 18, 22, 26, 30]
    assert [event.message for event in events] == [
        "Preparing character Fairy (1 of 2).",
        "Fairy (1 of 2): Generating canonical reference.",
        "Fairy (1 of 2): Enriching identity.",
        "Preparing character Dragon (2 of 2).",
        "Dragon (2 of 2): Generating canonical reference.",
        "Dragon (2 of 2): Enriching identity.",
    ]
