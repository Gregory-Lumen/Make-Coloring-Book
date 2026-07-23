"""Public character-library records and operation errors."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


class CharacterLibraryError(ValueError):
    """Base error for invalid library operations."""


class CharacterAlreadyExistsError(CharacterLibraryError):
    """Raised when a character with the same name already exists."""


class CharacterNotFoundError(CharacterLibraryError):
    """Raised when a requested character record does not exist."""


class MalformedCharacterMetadataError(CharacterLibraryError):
    """Raised when a stored record cannot be safely loaded."""


class CharacterImportError(CharacterLibraryError):
    """Raised when an existing character output cannot be imported."""


@dataclass(frozen=True)
class CharacterRecord:
    """Portable character identity and its optional generated assets."""

    id: str
    name: str
    description: str
    slug: str
    reference_asset: str | None = None
    enriched_description: str | None = None
    source: str = "created"
    created_at: str = ""

    @property
    def has_reference(self) -> bool:
        return isinstance(self.reference_asset, str) and bool(self.reference_asset.strip())

    @property
    def has_enriched_identity(self) -> bool:
        return (
            isinstance(self.enriched_description, str)
            and bool(self.enriched_description.strip())
        )

    @property
    def is_complete(self) -> bool:
        return self.has_reference and self.has_enriched_identity

    @property
    def identity_status(self) -> str:
        if not self.has_reference:
            return "Missing reference"
        if not self.has_enriched_identity:
            return "Missing enriched description"
        return "Ready"


def clean_text(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CharacterLibraryError(f"{field} must be a non-empty string")
    return value.strip()


def slug_base(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.casefold()).strip("-")
    return slug or "character"
