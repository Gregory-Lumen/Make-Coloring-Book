import base64

import pytest

from client import ImageClient, VisionClient


class Credential:
    token = "credential-token"

    def get_token(self, scope):
        assert scope.endswith("/.default")
        return type("Token", (), {"token": self.token})()


class Response:
    status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return {"data": [{"b64_json": base64.b64encode(b"png").decode()}]}


class HttpClient:
    def __init__(self):
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return Response()


def test_image_client_injects_transport_and_sends_explicit_png_background():
    http = HttpClient()
    credential = Credential()
    client = ImageClient(
        endpoint_base="https://example.invalid",
        credential=credential,
        http_client=http,
        background="transparent",
        output_format="png",
    )

    assert client.generate_image("draw a line") == b"png"
    request = http.calls[0][1]
    assert request["json"]["background"] == "transparent"
    assert request["json"]["output_format"] == "png"
    authorization = request["headers"]["Authorization"]
    assert authorization.startswith("Bearer ")
    assert authorization.removeprefix("Bearer ") == credential.token


def test_image_client_uses_bearer_token_for_edit_requests():
    http = HttpClient()
    credential = Credential()
    client = ImageClient(
        endpoint_base="https://example.invalid",
        credential=credential,
        http_client=http,
        background="transparent",
        output_format="png",
    )

    assert client.edit_image(b"reference", "edit the line") == b"png"
    authorization = http.calls[0][1]["headers"]["Authorization"]
    assert authorization.startswith("Bearer ")
    assert authorization.removeprefix("Bearer ") == credential.token


def test_image_client_rejects_non_png_configuration_instead_of_silent_fallback():
    with pytest.raises(ValueError, match="PNG"):
        ImageClient(endpoint_base="https://example.invalid", output_format="jpeg")


@pytest.mark.parametrize("configured_version", [None, ""])
def test_image_client_uses_safe_api_versions_when_environment_is_unset_or_blank(
    monkeypatch, configured_version
):
    for name in ("IMAGE_API_VERSION", "IMAGE_EDITS_API_VERSION"):
        if configured_version is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, configured_version)

    http = HttpClient()
    client = ImageClient(
        endpoint_base="https://example.invalid",
        credential=Credential(),
        http_client=http,
    )

    client.generate_image("draw a line")
    client.edit_image(b"reference", "edit the line")

    assert "api-version=2024-02-01" in http.calls[0][0]
    assert "api-version=2025-04-01-preview" in http.calls[1][0]


@pytest.mark.parametrize("configured_version", [None, ""])
def test_vision_client_uses_safe_api_version_when_environment_is_unset_or_blank(
    monkeypatch, configured_version
):
    if configured_version is None:
        monkeypatch.delenv("VISION_API_VERSION", raising=False)
    else:
        monkeypatch.setenv("VISION_API_VERSION", configured_version)

    captured = {}

    class FakeOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr("client.AzureOpenAI", FakeOpenAI)
    VisionClient(endpoint_base="https://example.invalid", credential=Credential())

    assert captured["api_version"] == "2024-12-01-preview"
