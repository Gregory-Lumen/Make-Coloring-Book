from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pypdf import PdfReader

from character_library import CharacterLibrary
from contour import ContourResult
from contour import ContourError
from project_store import ProjectStore
from project_store import MalformedProjectError, ProjectStore, ProjectStoreError, UnsafeProjectPathError
from web.app import create_app


def artwork() -> bytes:
    output = BytesIO()
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    ImageDraw.Draw(image).ellipse((8, 8, 56, 56), fill=(0, 0, 0, 255))
    image.save(output, "PNG")
    return output.getvalue()


def wide_artwork() -> bytes:
    output = BytesIO()
    image = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((20, 30, 79, 69), fill=(0, 0, 0, 255))
    image.save(output, "PNG")
    return output.getvalue()


def extra_wide_artwork() -> bytes:
    output = BytesIO()
    image = Image.new("RGBA", (240, 100), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((20, 25, 219, 74), fill=(0, 0, 0, 255))
    image.save(output, "PNG")
    return output.getvalue()


class FakeArtworkClient:
    def __init__(self, *, fail: bool = False):
        self.calls = 0
        self.fail = fail

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        self.calls += 1
        if self.fail:
            raise RuntimeError("provider failed")
        return artwork()

    def edit_image(self, image_bytes: bytes, prompt: str, size: str = "1024x1024") -> bytes:
        self.calls += 1
        return artwork()


def create_project(client: TestClient, project_type: str, prompt: str) -> str:
    response = client.post(
        "/projects/new",
        data={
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
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    return response.headers["location"].rsplit("/", 1)[1]


def generation_form(project_type: str, prompt: str) -> dict[str, str]:
    return {
        "prompt": prompt,
        "style": "simple line art",
        "width_mm": "50" if project_type == "keychain" else "100",
        "height_mm": "50" if project_type == "keychain" else "100",
        "simplify_tolerance": "0.002",
        "padding": "0",
        "hole_diameter_mm": "6",
        "thickness_mm": "3",
        "fit_allowance_mm": "1",
        "stand_count": "auto",
    }


def wait_for_generation(client: TestClient, project_id: str) -> dict[str, object]:
    for _ in range(1000):
        status = client.get(f"/projects/{project_id}/generation-status").json()
        if status["state"] not in {"queued", "running"}:
            return status
    raise AssertionError("generation did not reach a terminal state")


def test_zero_character_keychain_persists_and_reopens_with_print_pdf(tmp_path):
    fake = FakeArtworkClient()
    client = TestClient(create_app(tmp_path / "characters", tmp_path / "projects", artwork_client=fake))
    project_id = create_project(client, "keychain", "a sunny meadow")

    response = client.post(
        f"/projects/{project_id}/generate",
        data=generation_form("keychain", "a sunny meadow"),
    )

    assert response.status_code == 200
    wait_for_generation(client, project_id)
    assert fake.calls == 1
    reopened = client.get(f"/projects/{project_id}?step=2")
    assert "zero-character scene" in reopened.text
    pdf = client.get(f"/projects/{project_id}/download.pdf")
    assert pdf.status_code == 200
    assert len(PdfReader(BytesIO(pdf.content)).pages) == 1
    assert b"20 mm calibration" in pdf.content


def test_saved_projects_combine_for_printing_and_can_be_deleted(tmp_path):
    project_root = tmp_path / "projects"
    client = TestClient(
        create_app(
            tmp_path / "characters",
            project_root,
            artwork_client=FakeArtworkClient(),
        )
    )
    project_ids = [
        create_project(client, "keychain", prompt)
        for prompt in ("a sunny meadow", "a friendly moon")
    ]
    for project_id in project_ids:
        assert client.post(
            f"/projects/{project_id}/generate",
            data=generation_form("keychain", "a simple scene"),
        ).status_code == 200
        assert wait_for_generation(client, project_id)["state"] == "complete"

    home = client.get("/")
    combined = client.post(
        "/projects/combined.pdf",
        data={"project_ids": project_ids},
    )
    deleted = client.post(
        f"/projects/{project_ids[0]}/delete",
        follow_redirects=False,
    )

    assert 'data-confirm="Delete this saved project?' in home.text
    assert "Download selected projects as one PDF" in home.text
    assert combined.status_code == 200
    combined_pdf = PdfReader(BytesIO(combined.content))
    assert len(combined_pdf.pages) == 1
    assert not (combined_pdf.pages[0].extract_text() or "").strip()
    assert deleted.status_code == 303
    assert client.get(f"/projects/{project_ids[0]}").status_code == 404
    assert ProjectStore(project_root).get(project_ids[1]).id == project_ids[1]


def test_keychain_safe_web_is_validated_persisted_and_reopened(tmp_path):
    client = TestClient(
        create_app(tmp_path / "characters", tmp_path / "projects", artwork_client=FakeArtworkClient())
    )
    project_id = create_project(client, "keychain", "a meadow")
    response = client.post(
        f"/projects/{project_id}/generate",
        data={**generation_form("keychain", "a meadow"), "safe_web_mm": "4.5"},
    )

    assert response.status_code == 200
    wait_for_generation(client, project_id)
    record = ProjectStore(tmp_path / "projects").get(project_id)
    assert record.settings["safe_web_mm"] == 4.5
    reopened = client.get(f"/projects/{project_id}?step=3")
    assert 'name="safe_web_mm"' in reopened.text
    assert 'value="4.5"' in reopened.text


def test_uploaded_artwork_survives_geometry_change_without_generation(tmp_path):
    fake = FakeArtworkClient()
    app = create_app(
        tmp_path / "characters",
        tmp_path / "projects",
        artwork_client=fake,
    )
    client = TestClient(app)
    project_id = create_project(client, "keychain", "uploaded subject")

    uploaded = client.post(
        f"/projects/{project_id}/artwork/upload",
        files={"artwork": ("subject.png", artwork(), "image/png")},
        follow_redirects=False,
    )
    before = app.state.project_store.asset_bytes(project_id, "artwork")
    resized = client.post(
        f"/projects/{project_id}/keychain-geometry",
        data={
            "width_mm": "75",
            "height_mm": "75",
            "hole_diameter_mm": "6",
            "safe_web_mm": "2",
        },
        follow_redirects=False,
    )

    assert uploaded.status_code == 303
    assert uploaded.headers["location"].endswith("?step=3")
    assert resized.status_code == 303
    assert resized.headers["location"].endswith("?step=4")
    assert fake.calls == 0
    assert app.state.project_store.asset_bytes(project_id, "artwork") == before
    assert app.state.project_store.get(project_id).settings["width_mm"] == 75


def test_standee_geometry_change_preserves_artwork_without_generation(tmp_path):
    fake = FakeArtworkClient()
    app = create_app(
        tmp_path / "characters",
        tmp_path / "projects",
        artwork_client=fake,
    )
    client = TestClient(app)
    project_id = create_project(client, "standee", "uploaded person")
    uploaded = client.post(
        f"/projects/{project_id}/artwork/upload",
        files={"artwork": ("person.png", artwork(), "image/png")},
        follow_redirects=False,
    )
    before = app.state.project_store.asset_bytes(project_id, "artwork")

    rebuilt = client.post(
        f"/projects/{project_id}/standee-geometry",
        data={
            "width_mm": "120",
            "height_mm": "160",
            "thickness_mm": "3",
            "fit_allowance_mm": "1",
            "stand_depth_mm": "45",
            "forward_depth_mm": "8",
            "strip_height_mm": "20",
            "anchor_span_mm": "30",
            "rear_overhang_mm": "5",
            "border_margin_mm": "9",
            "lock_aspect_ratio": "false",
            "stand_count": "auto",
        },
        follow_redirects=False,
    )

    assert uploaded.status_code == 303
    assert rebuilt.status_code == 303
    assert rebuilt.headers["location"].endswith("?step=4")
    assert fake.calls == 0
    assert app.state.project_store.asset_bytes(project_id, "artwork") == before
    record = app.state.project_store.get(project_id)
    assert record.settings["stand_depth_mm"] == 45
    assert record.settings["width_mm"] == 120
    assert record.settings["border_margin_mm"] == 9
    assert record.settings["lock_aspect_ratio"] is False


def test_standee_locked_aspect_ratio_derives_width_from_edited_height(tmp_path):
    app = create_app(tmp_path / "characters", tmp_path / "projects")
    client = TestClient(app)
    project_id = create_project(client, "standee", "wide uploaded person")
    uploaded = client.post(
        f"/projects/{project_id}/artwork/upload",
        files={"artwork": ("wide.png", wide_artwork(), "image/png")},
        follow_redirects=False,
    )
    uploaded_record = app.state.project_store.get(project_id)

    rebuilt = client.post(
        f"/projects/{project_id}/standee-geometry",
        data={
            "width_mm": "40",
            "height_mm": "50",
            "lock_aspect_ratio": "true",
            "aspect_ratio_driver": "height",
            "border_margin_mm": "7",
            "thickness_mm": "3",
            "fit_allowance_mm": "1",
            "stand_depth_mm": "35",
            "forward_depth_mm": "10",
            "strip_height_mm": "20",
            "anchor_span_mm": "30",
            "rear_overhang_mm": "5",
            "stand_count": "auto",
        },
        follow_redirects=False,
    )

    record = app.state.project_store.get(project_id)
    assert uploaded.status_code == 303
    assert uploaded_record.settings["height_mm"] == 100
    assert uploaded_record.settings["width_mm"] == pytest.approx(150)
    assert rebuilt.status_code == 303
    assert record.settings["height_mm"] == 50
    assert record.settings["width_mm"] == pytest.approx(75)
    assert record.settings["lock_aspect_ratio"] is True


def test_initial_standee_size_is_rounded_and_fitted_to_a4(tmp_path):
    app = create_app(tmp_path / "characters", tmp_path / "projects")
    client = TestClient(app)
    project_id = create_project(client, "standee", "extra wide uploaded person")

    uploaded = client.post(
        f"/projects/{project_id}/artwork/upload",
        files={"artwork": ("extra-wide.png", extra_wide_artwork(), "image/png")},
        follow_redirects=False,
    )

    record = app.state.project_store.get(project_id)
    width = record.settings["width_mm"]
    height = record.settings["height_mm"]
    assert uploaded.status_code == 303
    assert width == round(width, 1)
    assert height == round(height, 1)
    assert width <= 262.5
    assert height <= 175.5
    assert width / height == pytest.approx(4, abs=0.01)
    assert client.get(f"/projects/{project_id}/preview.png").status_code == 200


def test_multi_character_standee_uses_edit_and_contour_rebuild_makes_no_call(tmp_path):
    # Importing inherited output gives records with both required generation assets.
    refs = tmp_path / "book" / "refs"
    refs.mkdir(parents=True)
    for name in ("Fairy", "Dragon"):
        (refs / f"{name}.png").write_bytes(artwork())
    (refs / "enriched_descriptions.json").write_text(
        '{"Fairy":"small wings","Dragon":"friendly scales"}', encoding="utf-8"
    )
    library = CharacterLibrary(tmp_path / "characters-imported")
    library.import_existing(tmp_path / "book", name="Fairy", description="fairy")
    library.import_existing(tmp_path / "book", name="Dragon", description="dragon")
    fake = FakeArtworkClient()
    client = TestClient(create_app(library.root, tmp_path / "projects", artwork_client=fake))
    project_id = create_project(client, "standee", "[Fairy] and [Dragon] waving")

    response = client.post(
        f"/projects/{project_id}/generate",
        data=generation_form("standee", "[Fairy] and [Dragon] waving"),
    )
    assert response.status_code == 200
    wait_for_generation(client, project_id)
    assert fake.calls == 1
    geometry_page = client.get(f"/projects/{project_id}?step=3")
    assert "Automatic mode uses" in geometry_page.text

    rebuilt = client.post(f"/projects/{project_id}/adjust-contour", data={"padding": "0.01"})
    assert rebuilt.status_code == 200
    assert fake.calls == 1


def test_unknown_prompt_and_failed_generation_are_explicit_and_atomic(tmp_path):
    fake = FakeArtworkClient()
    client = TestClient(create_app(tmp_path / "characters", tmp_path / "projects", artwork_client=fake))
    project_id = create_project(client, "keychain", "[Unknown] waves")
    response = client.post(
        f"/projects/{project_id}/generate",
        data=generation_form("keychain", "[Unknown] waves"),
        follow_redirects=False,
    )
    assert response.status_code == 303
    failed = wait_for_generation(client, project_id)
    assert failed["state"] == "failed"
    assert "Unknown character token" in failed["message"]
    assert fake.calls == 0

    failing = TestClient(
        create_app(tmp_path / "characters", tmp_path / "projects-2", artwork_client=FakeArtworkClient(fail=True))
    )
    project_id = create_project(failing, "keychain", "a meadow")
    response = failing.post(
        f"/projects/{project_id}/generate",
        data=generation_form("keychain", "a meadow"),
        follow_redirects=False,
    )
    assert response.status_code == 303
    failed = wait_for_generation(failing, project_id)
    assert failed["state"] == "failed"
    assert "Azure artwork generation failed" in failed["message"]
    assert not ProjectStore(tmp_path / "projects-2").get(project_id).assets


def test_project_store_rejects_unsafe_ids_and_malformed_state(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    with pytest.raises(ProjectStoreError):
        store.get("../secrets")
    malformed = store.projects_root / "abcdef0123456789"
    malformed.mkdir(parents=True)
    (malformed / "state.json").write_text("{}", encoding="utf-8")
    with pytest.raises(MalformedProjectError):
        store.list()


def test_failed_candidate_keeps_inputs_and_assets_published_as_one_generation(tmp_path):
    fake = FakeArtworkClient()
    client = TestClient(create_app(tmp_path / "characters", tmp_path / "projects", artwork_client=fake))
    project_id = create_project(client, "keychain", "a meadow")
    assert client.post(
        f"/projects/{project_id}/generate",
        data=generation_form("keychain", "a meadow"),
    ).status_code == 200
    wait_for_generation(client, project_id)
    before = ProjectStore(tmp_path / "projects").get(project_id)
    fake.fail = True

    response = client.post(
        f"/projects/{project_id}/generate",
        data={**generation_form("keychain", "a changed meadow"), "safe_web_mm": "5"},
    )
    failed = wait_for_generation(client, project_id)

    after = ProjectStore(tmp_path / "projects").get(project_id)
    assert response.status_code == 200
    assert failed["state"] == "failed"
    assert "Azure artwork generation failed" in failed["message"]
    assert after == before
    assert client.get(f"/projects/{project_id}/preview.png").content


def test_failed_contour_rebuild_keeps_the_previous_generation_current(tmp_path, monkeypatch):
    fake = FakeArtworkClient()
    client = TestClient(create_app(tmp_path / "characters", tmp_path / "projects", artwork_client=fake))
    project_id = create_project(client, "keychain", "a meadow")
    assert client.post(
        f"/projects/{project_id}/generate",
        data=generation_form("keychain", "a meadow"),
    ).status_code == 200
    wait_for_generation(client, project_id)
    before = ProjectStore(tmp_path / "projects").get(project_id)

    class FailingExtractor:
        def extract(self, *args, **kwargs):
            raise ContourError("candidate contour is invalid")

    monkeypatch.setattr("web.app.ContourExtractor", FailingExtractor)
    response = client.post(
        f"/projects/{project_id}/adjust-contour",
        data={"padding": "0.01"},
    )

    after = ProjectStore(tmp_path / "projects").get(project_id)
    assert response.status_code == 422
    assert "candidate contour is invalid" in response.text
    assert after == before


def test_generation_leftovers_are_not_projects_and_old_pointer_remains_readable(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    project_dir = store.projects_root / record.id
    (store.projects_root / ".staging-crash").mkdir(parents=True)
    (project_dir / "generations" / ".staging-crash").mkdir()
    (project_dir / "generations" / "00000001").mkdir()

    assert [item.id for item in store.list()] == [record.id]
    assert store.get(record.id) == record


def test_project_store_rejects_linked_project_and_asset_paths_when_supported(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    project_dir = store.projects_root / record.id
    outside = tmp_path / "outside"
    outside.mkdir()

    try:
        linked_project = store.projects_root / ("a" * 16)
        linked_project.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")
    with pytest.raises(UnsafeProjectPathError):
        store.list()

    linked_project.unlink()
    store.commit_generation(
        record.id,
        artwork=b"artwork",
        contour=ContourResult(10, 10, "alpha", ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)), b""),
        pdf=b"pdf",
        preview_png=b"preview",
        preview_svg="<svg/>",
        resolved_characters=(),
    )
    generation = project_dir / "generations" / "00000001"
    asset = generation / "artwork.png"
    asset.unlink()
    asset.symlink_to(outside / "artwork.png")
    with pytest.raises(UnsafeProjectPathError):
        store.get(record.id)


def test_project_store_get_rejects_replaced_linked_projects_root_when_supported(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    real_root = tmp_path / "projects-real"
    try:
        store.projects_root.rename(real_root)
    except PermissionError:
        return
    try:
        store.projects_root.symlink_to(real_root, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        real_root.rename(store.projects_root)
        pytest.skip(f"symlink creation unavailable: {exc}")

    try:
        with pytest.raises(UnsafeProjectPathError):
            store.get(record.id)
    finally:
        store.projects_root.unlink()
        real_root.rename(store.projects_root)


def test_project_and_asset_routes_reject_replaced_linked_projects_root_when_supported(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    client = TestClient(create_app(project_store=store))
    real_root = tmp_path / "projects-real"
    try:
        store.projects_root.rename(real_root)
    except PermissionError:
        return
    try:
        store.projects_root.symlink_to(real_root, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        real_root.rename(store.projects_root)
        pytest.skip(f"symlink creation unavailable: {exc}")

    try:
        assert client.get(f"/projects/{record.id}").status_code == 404
        assert client.get(f"/projects/{record.id}/preview.png").status_code == 404
    finally:
        store.projects_root.unlink()
        real_root.rename(store.projects_root)
