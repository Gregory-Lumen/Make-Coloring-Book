"""Safe helpers for importing reference assets from an output directory."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

from PIL import Image

from character_library_types import CharacterImportError
from secure_storage import SecureStorage, SecureStorageError, UnsafeStorageError
from storage_safety import absolute_path


def import_refs(source_dir: Path | str) -> Path:
    source = absolute_path(source_dir)
    return source if source.name.casefold() == "refs" else source / "refs"


def select_reference(refs: Path, name: str | None) -> tuple[Path, str]:
    with SecureStorage.anchor_existing(refs) as source:
        images = sorted(
            (
                path for path in source.list_names(source.root_dir)
                if path.casefold().endswith(".png")
            ),
            key=str.casefold,
        )
        if name is None:
            if len(images) != 1:
                raise CharacterImportError(
                    "Import requires a name when the reference directory does not "
                    "contain exactly one PNG"
                )
            selected = images[0]
            return refs / selected, Path(selected).stem
        matches = [item for item in images if Path(item).stem.casefold() == name.casefold()]
        if len(matches) != 1:
            raise CharacterImportError("Could not find exactly one requested PNG")
        return refs / matches[0], name


def validate_png_bytes(data: bytes) -> None:
    try:
        with Image.open(BytesIO(data)) as image:
            if image.format != "PNG":
                raise CharacterImportError("Reference asset is not a PNG")
            image.verify()
    except CharacterImportError:
        raise
    except Exception as exc:
        raise CharacterImportError("Reference asset is not a valid PNG") from exc


def validate_png(path: Path) -> None:
    try:
        with SecureStorage.anchor_existing(path.parent) as source:
            data = source.read_bytes(source.root_dir, path.name)
    except SecureStorageError as exc:
        raise CharacterImportError("Reference asset is unavailable") from exc
    validate_png_bytes(data)


def enriched_description(path: Path, name: str) -> str | None:
    try:
        with SecureStorage.anchor_existing(path.parent) as source:
            if path.name not in source.list_names(source.root_dir):
                return None
            payload = json.loads(source.read_text(source.root_dir, path.name))
    except (OSError, json.JSONDecodeError, SecureStorageError) as exc:
        raise CharacterImportError("Malformed enriched descriptions") from exc
    if not isinstance(payload, dict) or any(
        not isinstance(value, str) or not value.strip() for value in payload.values()
    ):
        raise CharacterImportError("enriched_descriptions.json must map names to strings")
    matches = [value for key, value in payload.items() if str(key).casefold() == name.casefold()]
    if len(matches) > 1:
        raise CharacterImportError("Ambiguous enriched description")
    return matches[0].strip() or None if matches else None


def select_image(images: list[str], name: str | None) -> tuple[str, str]:
    if name is None:
        if len(images) != 1:
            raise CharacterImportError(
                "Import requires a name when the reference directory does not "
                "contain exactly one PNG"
            )
        selected = images[0]
        return selected, Path(selected).stem
    selected_name = name.strip()
    if not selected_name:
        raise CharacterImportError("name must be a non-empty string")
    matches = [item for item in images if Path(item).stem.casefold() == selected_name.casefold()]
    if len(matches) != 1:
        raise CharacterImportError("Could not find exactly one requested PNG")
    return matches[0], selected_name


def read_enriched(
    source: SecureStorage, names: tuple[str, ...], name: str
) -> str | None:
    if "enriched_descriptions.json" not in names:
        return None
    try:
        payload = json.loads(source.read_text(source.root_dir, "enriched_descriptions.json"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CharacterImportError("Malformed enriched descriptions") from exc
    if not isinstance(payload, dict) or any(
        not isinstance(value, str) or not value.strip() for value in payload.values()
    ):
        raise CharacterImportError("enriched_descriptions.json must map names to strings")
    matches = [value for key, value in payload.items() if str(key).casefold() == name.casefold()]
    if len(matches) > 1:
        raise CharacterImportError("Ambiguous enriched description")
    return matches[0].strip() or None if matches else None


def read_reference(
    path: Path | str, operation_hook: object = None
) -> bytes:
    absolute = absolute_path(path)
    try:
        with SecureStorage.anchor_existing(
            absolute.parent, operation_hook=operation_hook
        ) as source:
            data = source.read_bytes(source.root_dir, absolute.name)
    except UnsafeStorageError as exc:
        raise CharacterImportError(
            "Reference asset contains a symlink, junction, or reparse point"
        ) from exc
    except SecureStorageError as exc:
        raise CharacterImportError("Reference asset does not exist") from exc
    validate_png_bytes(data)
    return data
