import threading
from dataclasses import replace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import Response

from project_store import ProjectRecord
from web.generation_jobs import GenerationJobManager
from web.generation_routes import register_generation_routes


def record(prompt: str, style: str, settings: dict[str, object]) -> ProjectRecord:
    return ProjectRecord(
        "0123456789abcdef",
        "keychain",
        prompt,
        style,
        settings,
        (),
        {},
        0,
        "2026-01-01T00:00:00+00:00",
        "2026-01-01T00:00:00+00:00",
    )


def form(prompt: str, style: str, width: str) -> dict[str, str]:
    return {
        "project_type": "keychain",
        "prompt": prompt,
        "style": style,
        "width_mm": width,
    }


def test_generation_reserves_before_reading_latest_inputs():
    events: list[str] = []
    captured: list[ProjectRecord] = []
    completed = threading.Event()
    committed = record("committed prompt", "committed style", {
        "width_mm": 60.0,
        "height_mm": 60.0,
        "simplify_tolerance": 0.001,
        "padding": 0.0,
        "isolation_mode": "alpha",
        "hole_diameter_mm": 5.0,
        "safe_web_mm": 2.0,
    })

    class Store:
        def __init__(self) -> None:
            self.current = record("old prompt", "old style", {
                "width_mm": 50.0,
                "height_mm": 50.0,
                "simplify_tolerance": 0.009,
                "padding": 2.0,
                "isolation_mode": "alpha",
                "hole_diameter_mm": 4.0,
                "safe_web_mm": 1.0,
            })
            self.reads = 0

        def get(self, _project_id: str) -> ProjectRecord:
            events.append("get")
            self.reads += 1
            if self.reads == 1:
                self.current = committed
            return self.current

        def save_inputs(self, _project_id: str, *, prompt, style, settings):
            events.append("save")
            self.current = replace(
                self.current,
                prompt=prompt,
                style=style,
                settings=dict(settings),
            )
            return self.current

    store = Store()
    manager = GenerationJobManager()

    class Workflow:
        def generate(self, candidate, *, progress=None):
            del progress
            captured.append(candidate)
            completed.set()
            return candidate

        regenerate = generate

    app = FastAPI()
    app.add_api_route(
        "/projects/{project_id}",
        lambda project_id: Response(project_id),
        name="project",
    )

    original_begin = manager.begin_generation

    def begin(project_id: str):
        events.append("reserve")
        return original_begin(project_id)

    manager.begin_generation = begin
    register_generation_routes(
        app,
        store=store,
        manager=manager,
        workflow_factory=Workflow,
        render_project=lambda *args, **kwargs: Response("render"),
        error_formatter=str,
    )
    client = TestClient(app)

    response = client.post(
        "/projects/0123456789abcdef/generate",
        data=form("submitted prompt", "submitted style", "70"),
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert events[:3] == ["reserve", "get", "save"]
    assert completed.wait(timeout=5)
    assert captured[0].prompt == "submitted prompt"
    assert captured[0].style == "submitted style"
    assert captured[0].settings == {
        "width_mm": 70.0,
        "height_mm": 60.0,
        "simplify_tolerance": 0.001,
        "padding": 0.0,
        "isolation_mode": "alpha",
        "hole_diameter_mm": 5.0,
        "safe_web_mm": 2.0,
    }
    manager.shutdown()
