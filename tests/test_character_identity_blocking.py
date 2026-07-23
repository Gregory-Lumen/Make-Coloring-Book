import logging
import hashlib
import threading

import pytest
from fastapi.testclient import TestClient

from character_identity import CharacterIdentityService
from character_library import CharacterLibrary
from web.app import create_app


PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc````\x00\x00\x00\x05\x00\x01"
    b"\xa5\xf6E@\x00\x00\x00\x00IEND\xaeB`\x82"
)


class BlockingImageClient:
    def __init__(self) -> None:
        self.calls = 0
        self.started = threading.Event()
        self.release = threading.Event()
        self._guard = threading.Lock()

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        del prompt, size
        with self._guard:
            self.calls += 1
        self.started.set()
        if not self.release.wait(timeout=5):
            raise RuntimeError("test provider did not release")
        return PNG


class RecordingVisionClient:
    def __init__(self) -> None:
        self.calls: list[bytes] = []
        self._guard = threading.Lock()

    def describe_image(self, image_bytes: bytes, prompt: str) -> str:
        del prompt
        with self._guard:
            self.calls.append(image_bytes)
        return f"reference:{hashlib.sha256(image_bytes).hexdigest()}"


def test_concurrent_materialization_claims_one_reference_and_vision_call(tmp_path):
    root = tmp_path / "characters"
    with CharacterLibrary(root) as creator:
        record = creator.create("Dragon", "A friendly dragon")

    image = BlockingImageClient()
    vision = RecordingVisionClient()
    libraries = [CharacterLibrary(root), CharacterLibrary(root)]
    results: list[object] = []
    errors: list[BaseException] = []
    start = threading.Barrier(2)

    def materialize(library: CharacterLibrary) -> None:
        try:
            start.wait(timeout=5)
            results.append(CharacterIdentityService(library, image, vision).materialize(record))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=materialize, args=(library,)) for library in libraries]
    for thread in threads:
        thread.start()
    assert image.started.wait(timeout=5)
    image.release.set()
    for thread in threads:
        thread.join(timeout=10)

    try:
        assert all(not thread.is_alive() for thread in threads)
        assert not errors
        assert image.calls == 1
        assert len(vision.calls) == 1
        with CharacterLibrary(root) as reader:
            stored = reader.get(record.id)
            assert stored.is_complete
            assert vision.calls[0] == reader.reference_bytes(stored)
            assert stored.enriched_description == (
                f"reference:{hashlib.sha256(vision.calls[0]).hexdigest()}"
            )
        assert results == [stored, stored]
    finally:
        for library in libraries:
            library.close()


@pytest.mark.parametrize("provider", ["image", "vision"])
def test_identity_provider_failure_is_generic_in_html_and_logs(
    tmp_path, caplog, provider
):
    secret = (
        "Authorization: Bearer multi word token "
        "X-Api-Key: api-secret https://secret.example/v1 "
        "response-body=eyJzZWNyZXQiOiJ0cnVlIn0="
    )
    with CharacterLibrary(tmp_path / "characters") as library:
        record = library.create("Secret Dragon", "A dragon")

    class FailingImage:
        def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
            del prompt, size
            if provider == "image":
                raise RuntimeError(secret)
            return PNG

    class FailingVision:
        def describe_image(self, image_bytes: bytes, prompt: str) -> str:
            del image_bytes, prompt
            if provider == "vision":
                raise RuntimeError(secret)
            return "safe description"

    caplog.set_level(logging.ERROR, logger="character_identity")
    app = create_app(
        tmp_path / "characters",
        tmp_path / "projects",
        image_client=FailingImage(),
        vision_client=FailingVision(),
    )
    try:
        response = TestClient(app).post(
            f"/characters/{record.id}/identity",
            follow_redirects=False,
        )
        assert response.status_code == 422
        assert record.name in response.text
        operation = "identity generation" if provider == "image" else "vision description"
        assert f"{operation} failed; check server log" in response.text
        for fragment in (
            "Authorization",
            "Bearer",
            "X-Api-Key",
            "api-secret",
            "https://secret.example",
            "response-body",
            "eyJzZWNyZXQi",
        ):
            assert fragment not in response.text
            assert fragment not in caplog.text
    finally:
        app.state.character_library.close()
        app.state.project_store.close()
