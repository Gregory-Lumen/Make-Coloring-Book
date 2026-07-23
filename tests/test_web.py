import asyncio
from fastapi.testclient import TestClient
from io import BytesIO
from PIL import Image, ImageDraw
import pytest
from starlette.formparsers import MultiPartParser

from character_library import CharacterLibrary
from web.app import MAX_CONTOUR_REQUEST_BYTES, MAX_CONTOUR_UPLOAD_BYTES, create_app


PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc````\x00\x00\x00\x05\x00\x01"
    b"\xa5\xf6E@\x00\x00\x00\x00IEND\xaeB`\x82"
)


class FakeIdentityImageClient:
    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        return PNG


class FakeIdentityVisionClient:
    def describe_image(self, image_bytes: bytes, prompt: str) -> str:
        return "generated visual identity"


def _run_chunked_request(app, body: bytes) -> list[dict[str, object]]:
    chunks = [
        {"type": "http.request", "body": body, "more_body": True},
        {"type": "http.request", "body": b"", "more_body": False},
    ]
    messages: list[dict[str, object]] = []

    async def receive():
        return chunks.pop(0) if chunks else {"type": "http.disconnect"}

    async def send(message):
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/contour-preview",
        "raw_path": b"/api/contour-preview",
        "query_string": b"",
        "headers": [(b"content-type", b"multipart/form-data; boundary=chunked")],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))
    return messages


def test_home_page_renders_the_pattern_generator_shell():
    # Arrange
    client = TestClient(create_app())

    # Act
    response = client.get("/")

    # Assert
    assert response.status_code == 200
    assert "ChompSaw Pattern Generator" in response.text
    assert "Web foundation is running" in response.text


def test_keychain_dimensions_endpoint_and_new_workflow_use_nominal_defaults():
    client = TestClient(create_app())

    dimensions = client.get(
        "/api/keychain-dimensions",
        params={
            "width_mm": 50,
            "height_mm": 50,
            "hole_diameter_mm": 6,
            "safe_web_mm": 2,
        },
    )
    page = client.get("/projects/new")

    assert dimensions.json() == {
        "finished_width_mm": 50.0,
        "finished_height_mm": 66.0,
        "tab_extension_mm": 16.0,
    }
    assert 'name="width_mm" value="50"' in page.text
    assert 'name="height_mm" value="50"' in page.text
    assert 'name="border_margin_mm" value="7"' in page.text
    assert 'name="lock_aspect_ratio" value="true"' in page.text
    assert "Start keychain workflow" in page.text


def test_health_reports_service_status():
    # Arrange
    client = TestClient(create_app())

    # Act
    response = client.get("/health")

    # Assert
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "chompsaw"}


def test_static_stylesheet_is_available():
    # Arrange
    client = TestClient(create_app())

    # Act
    response = client.get("/static/styles.css")

    # Assert
    assert response.status_code == 200
    assert "background" in response.text


def test_character_library_page_can_create_a_character(tmp_path):
    client = TestClient(
        create_app(
            tmp_path / "characters",
            image_client=FakeIdentityImageClient(),
            vision_client=FakeIdentityVisionClient(),
        )
    )

    response = client.post(
        "/characters",
        data={"name": "Fairy", "description": "A tiny fairy with wings."},
        follow_redirects=False,
    )

    assert response.status_code == 303
    page = client.get("/characters")
    assert page.status_code == 200
    assert "Fairy" in page.text
    assert "A tiny fairy with wings." in page.text
    assert "Ready" in page.text


def test_character_library_page_can_import_an_existing_output(tmp_path):
    refs = tmp_path / "book" / "refs"
    refs.mkdir(parents=True)
    refs.joinpath("Dragon.png").write_bytes(PNG)
    client = TestClient(
        create_app(
            tmp_path / "characters",
            image_client=FakeIdentityImageClient(),
            vision_client=FakeIdentityVisionClient(),
        )
    )

    response = client.post(
        "/characters/import",
        data={
            "source_dir": str(tmp_path / "book"),
            "description": "A friendly dragon.",
            "name": "",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert [item.name for item in CharacterLibrary(tmp_path / "characters").list()] == ["Dragon"]
    assert "Ready" in client.get("/characters").text


def test_contour_preview_api_returns_serializable_path():
    image = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((6, 6, 25, 25), fill=(0, 0, 0, 255))
    output = BytesIO()
    image.save(output, format="PNG")

    response = TestClient(create_app()).post(
        "/api/contour-preview",
        files={"image": ("art.png", output.getvalue(), "image/png")},
    )

    assert response.status_code == 200
    assert response.json()["path"][0] == response.json()["path"][-1]


@pytest.mark.parametrize(
    "form_data",
    [
        {"isolation_mode": ""},
        {"isolation_mode": "invalid"},
        {"simplify_tolerance": "-0.1"},
        {"simplify_tolerance": "1.1"},
        {"padding": "-0.1"},
        {"padding": "1.1"},
    ],
)
def test_contour_preview_rejects_invalid_controls_with_unprocessable_entity(form_data):
    image = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((6, 6, 25, 25), fill=(0, 0, 0, 255))
    output = BytesIO()
    image.save(output, format="PNG")

    response = TestClient(create_app()).post(
        "/api/contour-preview",
        files={"image": ("art.png", output.getvalue(), "image/png")},
        data=form_data,
    )

    assert response.status_code == 422


def test_contour_preview_rejects_compressed_uploads_over_the_limit():
    response = TestClient(create_app()).post(
        "/api/contour-preview",
        files={"image": ("art.png", b"x" * (MAX_CONTOUR_UPLOAD_BYTES + 1), "image/png")},
    )

    assert response.status_code == 413


def test_contour_preview_rejects_chunked_body_before_multipart_parser(monkeypatch):
    def parser_reached(*args, **kwargs):
        raise AssertionError("multipart parser must not receive an over-limit body")

    monkeypatch.setattr(MultiPartParser, "parse", parser_reached)

    messages = _run_chunked_request(
        create_app(),
        b"x" * (MAX_CONTOUR_REQUEST_BYTES + 1),
    )

    assert messages[0]["type"] == "http.response.start"
    assert messages[0]["status"] == 413
    assert [message["type"] for message in messages] == [
        "http.response.start",
        "http.response.body",
    ]


def test_contour_preview_rejects_excessive_dimensions_and_decoded_pixels():
    wide = BytesIO()
    Image.new("RGBA", (9000, 1), (0, 0, 0, 0)).save(wide, format="PNG")
    response = TestClient(create_app()).post(
        "/api/contour-preview",
        files={"image": ("wide.png", wide.getvalue(), "image/png")},
    )
    assert response.status_code == 422

    huge = BytesIO()
    Image.new("RGBA", (5000, 3000), (0, 0, 0, 0)).save(huge, format="PNG")
    response = TestClient(create_app()).post(
        "/api/contour-preview",
        files={"image": ("huge.png", huge.getvalue(), "image/png")},
    )
    assert response.status_code == 422
