"""Atomic identity-asset updates for existing character records."""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from dataclasses import replace

from character_library_imports import validate_png_bytes
from character_library_recovery import recover_slug
from character_library_types import (
    CharacterLibraryError,
    CharacterNotFoundError,
    CharacterRecord,
    clean_text,
)
from storage_ownership import clear_owner, write_owner
from secure_storage import StorageMissingError


def complete_identity(
    library: object,
    record: CharacterRecord,
    *,
    reference: bytes | None = None,
    enriched_description: str | None = None,
    lock: object | None = None,
) -> CharacterRecord:
    """Update one record while retaining its original portable metadata."""

    if not isinstance(record, CharacterRecord):
        raise CharacterLibraryError("Identity update requires a CharacterRecord")
    try:
        slug = clean_text(record.slug, "slug")
        stable_id = clean_text(record.id, "id")
    except CharacterLibraryError:
        raise
    if reference is not None:
        try:
            reference = bytes(reference)
            validate_png_bytes(reference)
        except Exception as exc:
            if isinstance(exc, CharacterLibraryError):
                raise
            raise CharacterLibraryError("Reference asset is not a valid PNG") from exc
    enriched = (
        clean_text(enriched_description, "enriched_description")
        if enriched_description is not None
        else None
    )
    storage = library._storage
    try:
        lock_scope = (
            nullcontext(lock) if lock is not None else library._character_lock(slug)
        )
        with lock_scope:
            recover_slug(library, slug)
            try:
                with storage.directory_for((slug,)) as directory:
                    current = library._read_record(directory)
                    if current.id != stable_id or current.slug != slug:
                        raise CharacterLibraryError(
                            f"Character '{record.name}' changed while identity was materialized"
                        )
                    if current.is_complete:
                        return current
                    current_reference = current.reference_asset
                    selected_reference = reference
                    owner = uuid.uuid4().hex
                    write_owner(storage, directory, owner, "character", slug)
                    try:
                        if not current_reference:
                            if selected_reference is None:
                                raise CharacterLibraryError(
                                    f"Character '{current.name}' has no reference asset to publish"
                                )
                            storage.write_bytes_atomic(
                                directory,
                                library.reference_filename,
                                selected_reference,
                            )
                            storage.validate_file(directory, library.reference_filename)
                            current_reference = library.reference_filename
                        selected_enriched = (
                            current.enriched_description
                            if current.has_enriched_identity
                            else enriched
                        )
                        published = replace(
                            current,
                            reference_asset=current_reference,
                            enriched_description=selected_enriched,
                        )
                        library._atomic_json(
                            storage,
                            directory,
                            library.metadata_filename,
                            _metadata_payload(library, published),
                        )
                    except BaseException as error:
                        cleanup_error = _clear_owner_if_record_is_valid(
                            library, storage, directory
                        )
                        if cleanup_error is not None:
                            error.add_note(f"Character cleanup failed: {cleanup_error}")
                        raise
                    clear_owner(storage, directory)
                    return published
            except StorageMissingError as exc:
                raise CharacterNotFoundError(
                    f"Unknown character '{record.id}'"
                ) from exc
    except CharacterLibraryError:
        raise
    except Exception as exc:
        raise CharacterLibraryError("Could not update character identity") from exc


def _metadata_payload(library: object, record: CharacterRecord) -> dict[str, object]:
    return {
        "schema_version": library.schema_version,
        "id": record.id,
        "name": record.name,
        "description": record.description,
        "slug": record.slug,
        "reference_asset": record.reference_asset,
        "enriched_description": record.enriched_description,
        "source": record.source,
        "created_at": record.created_at,
    }


def _clear_owner_if_record_is_valid(
    library: object, storage: object, directory: object
) -> BaseException | None:
    try:
        library._read_record(directory)
    except Exception:
        return None
    try:
        clear_owner(storage, directory)
    except BaseException as exc:
        return exc
    return None
