"""Validated, transport-safe observations for long-running workflows."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Callable

MAX_PROGRESS_MESSAGE_LENGTH = 500
MAX_PROGRESS_TIMESTAMP_LENGTH = 64
GENERIC_PROGRESS_MESSAGE = "Generation is in progress."
PROVIDER_PROGRESS_MESSAGE = "The provider is preparing the generation."
_SENSITIVE_MESSAGE = re.compile(
    r"(?i)(authorization|bearer|api[-_ ]?key|secret|password|cookie|"
    r"response[-_ ]?body|https?://|eyJ[A-Za-z0-9_-]{8,})"
)


class GenerationStage(str, Enum):
    QUEUED = "queued"
    RESOLVING_PROMPT = "resolving prompt"
    PREPARING_CHARACTER_IDENTITY = "preparing character identity"
    PREPARING_CHARACTER_IDENTITIES = "preparing character identities"
    GENERATING_CANONICAL_REFERENCE = "generating canonical reference"
    ENRICHING_IDENTITY = "enriching identity"
    GENERATING_COMPOSITION = "generating composition"
    ARTWORK_READY = "artwork ready"
    EXTRACTING_CONTOUR = "extracting contour"
    BUILDING_GEOMETRY = "building keychain/standee geometry"
    LAYOUT_A4_PAGES = "laying out A4 pages"
    EXPORTING = "exporting PDF/preview"
    COMMITTING = "committing project"
    COMPLETE = "complete"
    FAILED = "failed"


STAGE_PERCENT: dict[GenerationStage, int] = {
    GenerationStage.QUEUED: 0,
    GenerationStage.RESOLVING_PROMPT: 5,
    GenerationStage.PREPARING_CHARACTER_IDENTITY: 10,
    GenerationStage.PREPARING_CHARACTER_IDENTITIES: 10,
    GenerationStage.GENERATING_CANONICAL_REFERENCE: 15,
    GenerationStage.ENRICHING_IDENTITY: 25,
    GenerationStage.GENERATING_COMPOSITION: 40,
    GenerationStage.ARTWORK_READY: 50,
    GenerationStage.EXTRACTING_CONTOUR: 60,
    GenerationStage.BUILDING_GEOMETRY: 70,
    GenerationStage.LAYOUT_A4_PAGES: 80,
    GenerationStage.EXPORTING: 90,
    GenerationStage.COMMITTING: 95,
    GenerationStage.COMPLETE: 100,
    GenerationStage.FAILED: 100,
}

STAGE_ORDER: dict[GenerationStage, int] = {
    GenerationStage.QUEUED: 0,
    GenerationStage.RESOLVING_PROMPT: 1,
    GenerationStage.PREPARING_CHARACTER_IDENTITY: 2,
    GenerationStage.PREPARING_CHARACTER_IDENTITIES: 2,
    GenerationStage.GENERATING_CANONICAL_REFERENCE: 3,
    GenerationStage.ENRICHING_IDENTITY: 4,
    GenerationStage.GENERATING_COMPOSITION: 5,
    GenerationStage.ARTWORK_READY: 6,
    GenerationStage.EXTRACTING_CONTOUR: 7,
    GenerationStage.BUILDING_GEOMETRY: 8,
    GenerationStage.LAYOUT_A4_PAGES: 9,
    GenerationStage.EXPORTING: 10,
    GenerationStage.COMMITTING: 11,
    GenerationStage.COMPLETE: 12,
    GenerationStage.FAILED: 12,
}


@dataclass(frozen=True)
class ProgressEvent:
    """A validated observation whose binary preview is intentionally transient."""

    stage: GenerationStage | str
    message: str
    percent: int | None = None
    artwork_bytes: bytes | None = field(default=None, repr=False, compare=False)
    occurred_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    provider_derived: bool = field(default=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        validated_stage = GenerationStage(stage_value(self.stage))
        object.__setattr__(self, "stage", validated_stage)
        if not isinstance(self.message, str):
            raise TypeError("Progress message must be a string")
        message = normalize_message(self.message, GENERIC_PROGRESS_MESSAGE)
        if self.provider_derived:
            message = approved_provider_message(validated_stage)
        object.__setattr__(self, "message", message)
        if self.percent is not None and (
            isinstance(self.percent, bool)
            or not isinstance(self.percent, int)
            or not 0 <= self.percent <= 100
        ):
            raise ValueError("Progress percent must be an integer from 0 through 100")
        if self.artwork_bytes is not None:
            if not isinstance(self.artwork_bytes, (bytes, bytearray, memoryview)):
                raise TypeError("Artwork preview must be bytes")
            object.__setattr__(self, "artwork_bytes", bytes(self.artwork_bytes))
        if not isinstance(self.occurred_at, str) or not self.occurred_at:
            raise TypeError("Progress timestamp must be a string")
        if len(self.occurred_at) > MAX_PROGRESS_TIMESTAMP_LENGTH:
            raise ValueError("Progress timestamp is too long")
        try:
            datetime.fromisoformat(self.occurred_at)
        except ValueError as exc:
            raise ValueError("Progress timestamp must be ISO-8601") from exc
        if not isinstance(self.provider_derived, bool):
            raise TypeError("Provider-derived flag must be boolean")

    def to_dict(self) -> dict[str, str | int]:
        """Return only JSON-safe public fields; never include preview bytes."""

        return {
            "stage": self.stage.value,
            "percent": self.percent if self.percent is not None else default_percent(self.stage),
            "message": self.message,
            "timestamp": self.occurred_at,
        }


ProgressCallback = Callable[[ProgressEvent], None]


def emit_progress(
    callback: ProgressCallback | None,
    stage: GenerationStage | str,
    message: str,
    *,
    percent: int | None = None,
    artwork_bytes: bytes | None = None,
    provider_derived: bool = False,
) -> None:
    """Send one validated event without introducing an HTTP dependency."""

    if callback is not None:
        callback(
            ProgressEvent(
                stage,
                message,
                percent,
                artwork_bytes,
                provider_derived=provider_derived,
            )
        )


def stage_value(stage: GenerationStage | str) -> str:
    if isinstance(stage, GenerationStage):
        return stage.value
    if not isinstance(stage, str):
        raise TypeError("Progress stage must be a known GenerationStage")
    try:
        return GenerationStage(stage).value
    except ValueError as exc:
        raise ValueError("Progress stage is not recognized") from exc


def stage_rank(stage: GenerationStage | str) -> int:
    return STAGE_ORDER[GenerationStage(stage_value(stage))]


def default_percent(stage: GenerationStage | str) -> int | None:
    try:
        return STAGE_PERCENT[GenerationStage(stage_value(stage))]
    except (KeyError, TypeError, ValueError):
        return None


def normalize_message(message: str, fallback: str) -> str:
    """Keep status text bounded and replace unsafe or provider-derived values."""

    if not isinstance(message, str):
        raise TypeError("Progress message must be a string")
    if len(message) > MAX_PROGRESS_MESSAGE_LENGTH:
        return fallback
    value = " ".join(message.split()).strip()
    if len(value) > MAX_PROGRESS_MESSAGE_LENGTH:
        return fallback
    if not value or _SENSITIVE_MESSAGE.search(value):
        return fallback
    return value


def approved_provider_message(stage: GenerationStage | str) -> str:
    """Return a fixed message for callbacks originating in a provider."""

    validated = GenerationStage(stage_value(stage))
    if validated is GenerationStage.ARTWORK_READY:
        return "Artwork is ready for contour processing."
    return PROVIDER_PROGRESS_MESSAGE


def safe_character_name(name: object) -> str:
    """Keep validated library names bounded and harmless in status messages."""

    if not isinstance(name, str):
        return "character"
    value = re.sub(r"[^A-Za-z0-9 .,'()_-]", "", name).strip()
    return value[:80] or "character"
