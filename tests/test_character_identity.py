from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from character_identity import CharacterIdentityService
from character_library import CharacterLibrary
from project_store import ProjectStore
from web.app import create_app


def png_bytes() -> bytes:
    output = BytesIO()
    Image.new("RGBA", (64, 64), (0, 0, 0, 0)).save(output, format="PNG")
    return output.getvalue()


class FakeImageClient:
    def __init__(self, image: bytes | None = None, error: Exception | None = None):
        self.image = image or png_bytes()
        self.error = error
        self.calls: list[str] = []

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        self.calls.append(prompt)
        if self.error:
            raise self.error
        return self.image


class FakeVisionClient:
    def __init__(self, description: str = "precise visual identity", error=None):
        self.description = description
        self.error = error
        self.calls: list[bytes] = []

    def describe_image(self, image_bytes: bytes, prompt: str) -> str:
        self.calls.append(image_bytes)
        if self.error:
            raise self.error
        return self.description


class FakeArtworkClient:
    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        return self._artwork()

    def edit_image(self, image_bytes: bytes, prompt: str, size: str = "1024x1024") -> bytes:
        return self._artwork()

    @staticmethod
    def _artwork() -> bytes:
        output = BytesIO()
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        ImageDraw.Draw(image).ellipse((8, 8, 56, 56), fill=(0, 0, 0, 255))
        image.save(output, format="PNG")
        return output.getvalue()


def close_app(app) -> None:
    app.state.generation_manager.shutdown()
    app.state.character_library.close()
    app.state.project_store.close()


def wait_generation(client: TestClient, project_id: str) -> dict[str, object]:
    for _ in range(1000):
        status = client.get(f"/projects/{project_id}/generation-status").json()
        if status["state"] not in {"queued", "running"}:
            return status
    raise AssertionError("generation did not reach a terminal state")


def test_materializes_missing_reference_and_enriched_description(tmp_path):
    image = FakeImageClient()
    vision = FakeVisionClient()
    with CharacterLibrary(tmp_path / "characters") as library:
        record = library.create("UnicornPegasus", "A winged unicorn")
        result = CharacterIdentityService(library, image, vision).materialize(record)

        assert result.is_complete
        assert result.reference_asset == "reference.png"
        assert result.enriched_description == "precise visual identity"
        assert len(image.calls) == 1
        assert len(vision.calls) == 1
        assert (library.records_root / result.slug / "reference.png").read_bytes() == image.image


def test_materialization_only_generates_missing_reference(tmp_path):
    image = FakeImageClient()
    vision = FakeVisionClient()
    with CharacterLibrary(tmp_path / "characters") as library:
        record = library.create(
            "Fairy",
            "A tiny fairy",
            enriched_description="cached identity",
        )
        record = CharacterIdentityService(library, image, vision).materialize(record)

        assert record.is_complete
        assert len(image.calls) == 1
        assert len(vision.calls) == 0


def test_materialization_only_enriches_missing_description(tmp_path):
    source = tmp_path / "source.png"
    source.write_bytes(png_bytes())
    image = FakeImageClient()
    vision = FakeVisionClient()
    with CharacterLibrary(tmp_path / "characters") as library:
        record = library.create("Dragon", "A friendly dragon", reference_path=source)
        record = CharacterIdentityService(library, image, vision).materialize(record)

        assert record.enriched_description == "precise visual identity"
        assert len(image.calls) == 0
        assert len(vision.calls) == 1


def test_complete_identity_is_idempotent_and_makes_no_provider_calls(tmp_path):
    source = tmp_path / "source.png"
    source.write_bytes(png_bytes())
    image = FakeImageClient(error=RuntimeError("must not call image"))
    vision = FakeVisionClient(error=RuntimeError("must not call vision"))
    with CharacterLibrary(tmp_path / "characters") as library:
        record = library.create(
            "Princess",
            "A princess",
            reference_path=source,
            enriched_description="complete identity",
        )
        result = CharacterIdentityService(library, image, vision).materialize(record)

        assert result == record
        assert image.calls == []
        assert vision.calls == []


def test_character_page_repairs_an_incomplete_record_and_shows_status(tmp_path):
    library = CharacterLibrary(tmp_path / "characters")
    record = library.create("Fairy", "A tiny fairy")
    image = FakeImageClient()
    vision = FakeVisionClient()
    app = create_app(
        library.root,
        tmp_path / "projects",
        artwork_client=FakeArtworkClient(),
        image_client=image,
        vision_client=vision,
    )
    try:
        page = TestClient(app).get("/characters")
        assert "Missing reference" in page.text
        repair = TestClient(app).post(
            f"/characters/{record.id}/identity",
            follow_redirects=False,
        )
        assert repair.status_code == 303
        assert "Ready" in TestClient(app).get("/characters").text
        assert len(image.calls) == 1
        assert len(vision.calls) == 1
    finally:
        close_app(app)


def test_generation_repairs_existing_identity_in_first_seen_order(tmp_path):
    library = CharacterLibrary(tmp_path / "characters")
    fairy = library.create("Fairy", "A tiny fairy")
    dragon = library.create("Dragon", "A friendly dragon")
    image = FakeImageClient()
    vision = FakeVisionClient()
    app = create_app(
        library.root,
        tmp_path / "projects",
        artwork_client=FakeArtworkClient(),
        image_client=image,
        vision_client=vision,
    )
    client = TestClient(app)
    try:
        project = client.post(
            "/projects/new",
            data={
                "project_type": "keychain",
                "prompt": "[Dragon] and [Fairy] waving",
                "style": "simple",
                "width_mm": "50",
                "height_mm": "50",
                "simplify_tolerance": "0.002",
                "padding": "0",
                "hole_diameter_mm": "6",
                "safe_web_mm": "2",
            },
            follow_redirects=False,
        )
        project_id = project.headers["location"].rsplit("/", 1)[1]
        response = client.post(
            f"/projects/{project_id}/generate",
            data={
                "prompt": "[Dragon] and [Fairy] waving",
                "style": "simple",
                "width_mm": "50",
                "height_mm": "50",
                "simplify_tolerance": "0.002",
                "padding": "0",
                "hole_diameter_mm": "6",
                "safe_web_mm": "2",
            },
        )

        assert response.status_code == 200
        wait_generation(client, project_id)
        stored = ProjectStore(tmp_path / "projects").get(project_id)
        assert [item["name"] for item in stored.resolved_characters] == ["Dragon", "Fairy"]
        assert library.get(fairy.id).is_complete
        assert library.get(dragon.id).is_complete
    finally:
        close_app(app)


def test_identity_failure_returns_422_without_project_generation_commit(tmp_path):
    library = CharacterLibrary(tmp_path / "characters")
    library.create("UnicornPegasus", "A winged unicorn")
    image = FakeImageClient()
    vision = FakeVisionClient(error=RuntimeError("vision service unavailable"))
    app = create_app(
        library.root,
        tmp_path / "projects",
        artwork_client=FakeArtworkClient(),
        image_client=image,
        vision_client=vision,
    )
    client = TestClient(app)
    try:
        project = client.post(
            "/projects/new",
            data={
                "project_type": "keychain",
                "prompt": "[UnicornPegasus] waves",
                "style": "simple",
                "width_mm": "50",
                "height_mm": "50",
                "simplify_tolerance": "0.002",
                "padding": "0",
                "hole_diameter_mm": "6",
                "safe_web_mm": "2",
            },
            follow_redirects=False,
        )
        project_id = project.headers["location"].rsplit("/", 1)[1]
        response = client.post(
            f"/projects/{project_id}/generate",
            data={
                "prompt": "[UnicornPegasus] waves",
                "style": "simple",
                "width_mm": "50",
                "height_mm": "50",
                "simplify_tolerance": "0.002",
                "padding": "0",
                "hole_diameter_mm": "6",
                "safe_web_mm": "2",
            },
            follow_redirects=False,
        )

        assert response.status_code == 303
        failed = wait_generation(client, project_id)
        assert failed["state"] == "failed"
        assert "UnicornPegasus" in failed["message"]
        assert "vision description failed; check server log" in failed["message"]
        assert not ProjectStore(tmp_path / "projects").get(project_id).assets
    finally:
        close_app(app)
