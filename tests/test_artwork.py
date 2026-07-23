from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from artwork import (
    ArtworkRequest,
    ArtworkService,
    MissingCanonicalReferenceError,
)
from character_library import CharacterRecord
from compositor import MissingReferenceAssetError, compose_reference_sheet
from prompt import PromptAssemblyError, build_artwork_prompt
from prompt_resolver import PromptResolver


def png(fill: str) -> bytes:
    image = Image.new("RGBA", (32, 24), (255, 255, 255, 0))
    ImageDraw.Draw(image).rectangle((5, 4, 26, 19), fill=fill)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def record(name: str, identifier: str, *, enriched: str | None = "identity") -> CharacterRecord:
    return CharacterRecord(
        id=identifier,
        name=name,
        description=f"{name} brief",
        slug=name.casefold(),
        reference_asset="reference.png",
        enriched_description=enriched,
    )


class FakeImageClient:
    def __init__(self):
        self.calls: list[tuple[str, str, str]] = []

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        self.calls.append(("generate", prompt, size))
        return b"generated"

    def edit_image(self, image_bytes: bytes, prompt: str, size: str = "1024x1024") -> bytes:
        self.calls.append(("edit", prompt, size))
        assert image_bytes.startswith(b"\x89PNG")
        return b"edited"


def resolved(*characters: CharacterRecord, scene: str = "playing soccer") :
    resolver = PromptResolver(characters)
    return resolver.resolve(scene if not characters else " and ".join(f"[{c.name}]" for c in characters) + " " + scene)


def test_prompt_contains_scene_and_all_enriched_identities_in_first_seen_order():
    fairy = record("Fairy", "fairy")
    princess = record("Princess", "princess")
    prompt = build_artwork_prompt("cute", resolved(fairy, princess))

    assert "Fairy and Princess playing soccer" in prompt
    assert prompt.index("Fairy") < prompt.index("Princess")
    assert "identity" in prompt
    assert "one isolated black-and-white composition" in prompt


def test_zero_character_request_uses_generation_endpoint():
    client = FakeImageClient()
    result = ArtworkService(client).generate(ArtworkRequest(resolved_prompt=resolved(scene="a sunny meadow")))

    assert result.image_bytes == b"generated"
    assert result.reference_sheet is None
    assert client.calls[0][0] == "generate"


def test_multi_character_request_uses_one_deterministic_reference_sheet_edit():
    fairy = record("Fairy", "fairy")
    princess = record("Princess", "princess")
    client = FakeImageClient()
    result = ArtworkService(
        client, {"Fairy": png("red"), "Princess": png("blue")}
    ).generate(ArtworkRequest(resolved(fairy, princess)))

    assert result.image_bytes == b"edited"
    assert result.reference_sheet == compose_reference_sheet(
        ["Fairy", "Princess"], {"Fairy": png("red"), "Princess": png("blue")}
    )
    assert [call[0] for call in client.calls] == ["edit"]


def test_missing_reference_and_enriched_identity_are_explicit():
    fairy = record("Fairy", "fairy")
    with pytest.raises(MissingCanonicalReferenceError):
        ArtworkService(FakeImageClient(), {}).generate(ArtworkRequest(resolved(fairy)))

    incomplete = record("Fairy", "fairy", enriched=None)
    with pytest.raises(PromptAssemblyError, match="enriched"):
        ArtworkService(FakeImageClient(), {"Fairy": png("red")}).generate(
            ArtworkRequest(resolved(incomplete))
        )


def test_reference_sheet_reports_missing_or_corrupt_assets():
    with pytest.raises(MissingReferenceAssetError):
        compose_reference_sheet(["Fairy"], {})
    with pytest.raises(ValueError):
        compose_reference_sheet(["Fairy"], {"Fairy": b"not png"})
