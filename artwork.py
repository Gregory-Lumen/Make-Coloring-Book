"""Azure-backed artwork generation for resolved library-character scenes."""

from __future__ import annotations

from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import Callable, Mapping, Protocol

from compositor import compose_reference_sheet
from character_library import CharacterRecord
from generation_progress import GenerationStage, ProgressCallback, emit_progress
from prompt import build_artwork_prompt
from prompt_resolver import ResolvedPrompt


class ArtworkPipelineError(ValueError):
    """Base error for invalid artwork requests or missing assets."""


class MissingCanonicalReferenceError(ArtworkPipelineError):
    """Raised when a resolved character has no canonical reference PNG."""


class ImageClientProtocol(Protocol):
    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes: ...

    def edit_image(
        self, image_bytes: bytes, prompt: str, size: str = "1024x1024"
    ) -> bytes: ...


ReferenceAsset = bytes | bytearray | memoryview | str | PathLike[str]
ReferenceLoader = Callable[[CharacterRecord], ReferenceAsset]


@dataclass(frozen=True)
class ArtworkRequest:
    """A complete request for one isolated scene composition."""

    resolved_prompt: ResolvedPrompt
    style: str = ""
    size: str = "1024x1024"
    characters: tuple[CharacterRecord, ...] | None = None

    @property
    def selected_characters(self) -> tuple[CharacterRecord, ...]:
        return self.resolved_prompt.characters if self.characters is None else self.characters


@dataclass(frozen=True)
class ArtworkResult:
    """Generated PNG plus the exact prompt and reference sheet used."""

    image_bytes: bytes
    prompt: str
    reference_sheet: bytes | None
    characters: tuple[CharacterRecord, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "prompt": self.prompt,
            "character_names": [record.name for record in self.characters],
            "has_reference_sheet": self.reference_sheet is not None,
        }


class ArtworkService:
    """Compose references and make exactly one Azure generation/edit request."""

    def __init__(
        self,
        image_client: ImageClientProtocol,
        reference_assets: Mapping[str, ReferenceAsset] | ReferenceLoader | None = None,
    ):
        self._image_client = image_client
        self._reference_assets = reference_assets

    def generate(
        self,
        request: ArtworkRequest,
        progress: ProgressCallback | None = None,
    ) -> ArtworkResult:
        characters = tuple(request.selected_characters)
        if tuple(record.id for record in characters) != tuple(
            record.id for record in request.resolved_prompt.characters
        ):
            raise ArtworkPipelineError(
                "Artwork characters must match the resolved prompt in first-seen order"
            )
        prompt = build_artwork_prompt(request.style, request.resolved_prompt, characters)
        if not characters:
            image = self._image_client.generate_image(prompt, size=request.size)
            emit_progress(
                progress,
                GenerationStage.ARTWORK_READY,
                "Artwork is ready for contour processing.",
                artwork_bytes=image,
            )
            return ArtworkResult(image, prompt, None, characters)

        assets = {record.name: self._load_reference(record) for record in characters}
        sheet = compose_reference_sheet([record.name for record in characters], assets)
        image = self._image_client.edit_image(sheet, prompt, size=request.size)
        emit_progress(
            progress,
            GenerationStage.ARTWORK_READY,
            "Artwork is ready for contour processing.",
            artwork_bytes=image,
        )
        return ArtworkResult(image, prompt, sheet, characters)

    def _load_reference(self, record: CharacterRecord) -> ReferenceAsset:
        if not record.reference_asset:
            raise MissingCanonicalReferenceError(
                f"Character '{record.name}' is missing its canonical reference asset"
            )
        source = self._reference_assets
        if callable(source):
            return source(record)
        if source is not None and hasattr(source, "reference_bytes"):
            return source.reference_bytes(record)
        if source is not None:
            for key in (record.name, record.id, record.slug):
                if key in source:
                    return source[key]
            raise MissingCanonicalReferenceError(
                f"Canonical reference asset for '{record.name}' is unavailable"
            )
        path = Path(record.reference_asset).expanduser()
        if path.is_file():
            return path
        raise MissingCanonicalReferenceError(
            f"Canonical reference asset for '{record.name}' is unavailable"
        )


ArtworkPipeline = ArtworkService
ArtworkGenerator = ArtworkService
