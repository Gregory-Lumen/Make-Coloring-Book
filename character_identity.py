"""Materialize reusable character reference images and visual identities."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from inspect import Parameter, signature
from typing import Any, Callable, Protocol

from character_library_imports import validate_png_bytes
from character_library_types import CharacterLibraryError, CharacterRecord
from generation_progress import (
    GenerationStage,
    ProgressCallback,
    emit_progress,
    safe_character_name,
)
from parser import Character


DEFAULT_IDENTITY_STYLE = "bold black-and-white coloring-book line art"
log = logging.getLogger(__name__)


class ImageIdentityClient(Protocol):
    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes: ...


class VisionIdentityClient(Protocol):
    def describe_image(self, image_bytes: bytes, prompt: str) -> str: ...


class CharacterIdentityError(CharacterLibraryError):
    """Raised when one character's generated identity cannot be completed."""

    def __init__(self, name: str, reason: str) -> None:
        self.name = name
        self.reason = reason
        super().__init__(f"Character '{name}' {reason}")

    @classmethod
    def from_exception(
        cls,
        name: str,
        error: BaseException,
        operation: str = "identity materialization",
    ) -> "CharacterIdentityError":
        if isinstance(error, cls):
            return error
        log.error(
            "Character %s failed for character %s (%s)",
            operation,
            name,
            error.__class__.__name__,
        )
        return cls(name, f"{operation} failed; check server log")


IdentityMaterializationError = CharacterIdentityError


@dataclass(frozen=True)
class CharacterIdentityService:
    """Generate only the missing identity assets, then persist them safely."""

    library: Any
    image_client: ImageIdentityClient
    vision_client: VisionIdentityClient
    style: str = DEFAULT_IDENTITY_STYLE

    def materialize(
        self,
        record: CharacterRecord,
        style: str | None = None,
        progress: ProgressCallback | None = None,
    ) -> CharacterRecord:
        """Return a complete record, caching each successful identity step."""

        if not isinstance(record, CharacterRecord):
            raise CharacterIdentityError("unknown", "record is not a CharacterRecord")
        try:
            with self.library._character_lock(record.slug) as lock:
                current = self._load_current(record, lock=lock)
                if current.is_complete:
                    return current

                if current.reference_asset:
                    self._load_reference(current)
                else:
                    generated = self._generate_reference(current, style, progress)
                    self._persist_reference(
                        current,
                        generated,
                        enriched=(
                            current.enriched_description
                            if current.has_enriched_identity
                            else None
                        ),
                        lock=lock,
                    )

                current = self._load_current(record, lock=lock)
                if current.is_complete:
                    return current
                reference = self._load_reference(current)
                enriched = self._describe(current, reference, progress)
                return self._complete(current, enriched, lock)
        except CharacterIdentityError:
            raise
        except Exception as exc:
            raise CharacterIdentityError.from_exception(record.name, exc) from exc

    ensure_complete = materialize
    materialize_character = materialize

    def _load_current(
        self, record: CharacterRecord, *, lock: object | None = None
    ) -> CharacterRecord:
        try:
            current = (
                self.library._get_locked(record.slug)
                if lock is not None
                else self.library.get(record.id)
            )
        except Exception as exc:
            raise CharacterIdentityError.from_exception(
                record.name, exc, "identity lookup"
            ) from exc
        if current.id != record.id or current.slug != record.slug:
            raise CharacterIdentityError(
                record.name,
                "the stored character identity changed while it was being resolved",
            )
        return current

    def _load_reference(self, record: CharacterRecord) -> bytes:
        try:
            data = bytes(self.library.reference_bytes(record))
            validate_png_bytes(data)
            return data
        except Exception as exc:
            raise CharacterIdentityError.from_exception(
                record.name, exc, "reference loading"
            ) from exc

    def _generate_reference(
        self,
        record: CharacterRecord,
        style: str | None,
        progress: ProgressCallback | None,
    ) -> bytes:
        try:
            from prompt import build_character_ref_prompt

            emit_progress(
                progress,
                GenerationStage.GENERATING_CANONICAL_REFERENCE,
                f"Generating canonical reference for {safe_character_name(record.name)}.",
            )
            prompt = build_character_ref_prompt(
                style if style is not None else self.style,
                Character(record.name, record.description),
            )
            options = _reference_options(self.image_client.generate_image)
            data = bytes(
                self.image_client.generate_image(
                    prompt,
                    size="1024x1024",
                    **options,
                )
            )
            validate_png_bytes(data)
            return data
        except CharacterIdentityError:
            raise
        except Exception as exc:
            raise CharacterIdentityError.from_exception(
                record.name, exc, "identity generation"
            ) from exc

    def _persist_reference(
        self,
        record: CharacterRecord,
        reference: bytes,
        *,
        enriched: str | None,
        lock: object,
    ) -> CharacterRecord:
        try:
            return self.library.complete_identity_locked(
                record,
                reference=reference,
                enriched_description=enriched,
                lock=lock,
            )
        except Exception as exc:
            raise CharacterIdentityError.from_exception(
                record.name, exc, "reference publication"
            ) from exc

    def _describe(
        self,
        record: CharacterRecord,
        reference: bytes | None,
        progress: ProgressCallback | None,
    ) -> str:
        if reference is None:
            raise CharacterIdentityError(
                record.name,
                "canonical reference asset is unavailable for vision enrichment",
            )
        try:
            from prompt import DESCRIBE_CHARACTER_PROMPT

            emit_progress(
                progress,
                GenerationStage.ENRICHING_IDENTITY,
                f"Enriching identity for {safe_character_name(record.name)}.",
            )
            description = self.vision_client.describe_image(
                reference,
                DESCRIBE_CHARACTER_PROMPT,
            )
            if not isinstance(description, str) or not description.strip():
                raise ValueError("vision response did not contain an enriched description")
            return description.strip()
        except CharacterIdentityError:
            raise
        except Exception as exc:
            raise CharacterIdentityError.from_exception(
                record.name, exc, "vision description"
            ) from exc

    def _complete(
        self, record: CharacterRecord, enriched: str, lock: object
    ) -> CharacterRecord:
        try:
            return self.library.complete_identity_locked(
                record,
                enriched_description=enriched,
                lock=lock,
            )
        except Exception as exc:
            raise CharacterIdentityError.from_exception(
                record.name, exc, "identity publication"
            ) from exc


class LazyCharacterIdentityService:
    """Create production identity dependencies only when a character needs them."""

    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory
        self._service: Any | None = None

    def materialize(
        self,
        record: CharacterRecord,
        style: str | None = None,
        progress: ProgressCallback | None = None,
    ) -> CharacterRecord:
        try:
            if self._service is None:
                self._service = self._factory()
            return invoke_materializer(self._service, record, style, progress=progress)
        except CharacterIdentityError:
            raise
        except Exception as exc:
            raise CharacterIdentityError.from_exception(
                getattr(record, "name", "unknown"), exc, "identity service startup"
            ) from exc

    ensure_complete = materialize
    materialize_character = materialize


def invoke_materializer(
    service: Any,
    record: CharacterRecord,
    style: str | None = None,
    *,
    progress: ProgressCallback | None = None,
) -> CharacterRecord:
    """Invoke injected services with or without the optional style parameter."""

    materialize = getattr(service, "materialize", None)
    if materialize is None:
        materialize = getattr(service, "ensure_complete", None)
    if materialize is None:
        raise TypeError("identity service has no materialize operation")
    try:
        parameters = signature(materialize).parameters.values()
    except (TypeError, ValueError):
        parameters = ()
    accepts_style = any(
        parameter.name == "style"
        or parameter.kind is Parameter.VAR_KEYWORD
        for parameter in parameters
    )
    accepts_progress = any(
        parameter.name == "progress"
        or parameter.kind is Parameter.VAR_KEYWORD
        for parameter in parameters
    )
    kwargs = {}
    if accepts_style:
        kwargs["style"] = style
    if accepts_progress:
        kwargs["progress"] = progress
    return materialize(record, **kwargs)


def _reference_options(method: Any) -> dict[str, str]:
    try:
        parameters = signature(method).parameters.values()
    except (TypeError, ValueError):
        parameters = ()
    names = {parameter.name for parameter in parameters}
    accepts_kwargs = any(parameter.kind is Parameter.VAR_KEYWORD for parameter in parameters)
    options: dict[str, str] = {}
    if "background" in names or accepts_kwargs:
        options["background"] = "transparent"
    if "output_format" in names or accepts_kwargs:
        options["output_format"] = "png"
    return options
