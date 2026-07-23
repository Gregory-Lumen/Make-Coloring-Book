"""Handle-anchored reusable character records."""

from __future__ import annotations

import shutil
import os
from pathlib import Path

from character_library_imports import (
    import_refs,
    read_enriched,
    select_image,
    validate_png_bytes,
)
from character_library_types import (
    CharacterAlreadyExistsError,
    CharacterImportError,
    CharacterLibraryError,
    CharacterNotFoundError,
    CharacterRecord,
    MalformedCharacterMetadataError,
    clean_text,
)
from character_library_ops import (
    CharacterLibraryOperations,
    atomic_json as _atomic_json_impl,
)
from character_library_identity import complete_identity as _complete_identity
from character_library_recovery import recover_all, recover_slug
from secure_storage import (
    SecureDirectory,
    SecureStorage,
    SecureStorageError,
    StorageMissingError,
    StorageNotDirectoryError,
    UnsafeStorageError,
)
from storage_safety import absolute_path

_CHARACTER_CREATION_LOCK = ("character-creation", "character-create")
_CHARACTER_SLUG_LOCK_NAMESPACE = "character-slug"
_CHARACTER_SLUG_LOCK_PREFIX = "character-slug-"


def atomic_json(
    storage: SecureStorage, directory: SecureDirectory, name: str, payload: dict
) -> None:
    _atomic_json_impl(storage, directory, name, payload)


class CharacterLibrary(CharacterLibraryOperations):
    """Store one inspectable directory per reusable character."""

    metadata_filename = "metadata.json"
    reference_filename = "reference.png"
    schema_version = 1
    def __init__(
        self,
        root: Path | str | None = None,
        *,
        operation_hook: object = None,
    ) -> None:
        configured = root or os.environ.get(
            "CHARACTER_LIBRARY_ROOT",
            str(Path.home() / ".make-coloring-book" / "characters"),
        )
        self.root = absolute_path(configured)
        self._operation_hook = operation_hook
        try:
            self._storage = SecureStorage(
                self.root,
                "characters",
                operation_hook=operation_hook,
            )
        except UnsafeStorageError as exc:
            raise CharacterLibraryError(str(exc)) from exc
        except SecureStorageError as exc:
            raise CharacterLibraryError("Character storage is unavailable") from exc
        self.records_root = self._storage.component_dir.path
    def close(self) -> None:
        self._storage.close()

    def __enter__(self) -> "CharacterLibrary":
        return self

    def __exit__(self, _type: object, _value: object, _traceback: object) -> None:
        self.close()

    def _atomic_json(
        self, storage: SecureStorage, directory: SecureDirectory, name: str, payload: dict
    ) -> None:
        atomic_json(storage, directory, name, payload)

    def _character_lock(self, slug: str):
        try:
            return self._storage.acquire_lock(
                _CHARACTER_SLUG_LOCK_NAMESPACE,
                f"{_CHARACTER_SLUG_LOCK_PREFIX}{slug}",
            )
        except SecureStorageError as exc:
            raise CharacterLibraryError("Could not lock character storage") from exc

    def _character_creation_lock(self):
        try:
            return self._storage.acquire_lock(*_CHARACTER_CREATION_LOCK)
        except SecureStorageError as exc:
            raise CharacterLibraryError("Could not lock character storage") from exc

    def list(self) -> list[CharacterRecord]:
        try:
            recover_all(self)
        except UnsafeStorageError as exc:
            raise CharacterLibraryError(str(exc)) from exc
        except SecureStorageError as exc:
            raise CharacterLibraryError("Character recovery failed") from exc
        return self._list_unlocked()

    def _list_unlocked(self) -> list[CharacterRecord]:
        records = []
        for name in self._storage.list_names(self._storage.component_dir):
            if name == ".locks":
                continue
            try:
                with self._storage.directory_for((name,)) as directory:
                    if self._is_in_progress(directory):
                        continue
                    records.append(self._read_record(directory))
            except StorageNotDirectoryError as exc:
                raise MalformedCharacterMetadataError(
                    "Unexpected file in character library"
                ) from exc
            except UnsafeStorageError as exc:
                raise CharacterLibraryError(str(exc)) from exc
        return sorted(records, key=lambda record: (record.name.casefold(), record.id))

    def _get_locked(self, slug: str) -> CharacterRecord:
        """Read one record while its caller owns the stable-slug lock."""

        slug = clean_text(slug, "slug")
        recover_slug(self, slug)
        try:
            with self._storage.directory_for((slug,)) as directory:
                return self._read_record(directory)
        except StorageMissingError as exc:
            raise CharacterNotFoundError(f"Unknown character '{slug}'") from exc

    def get(self, identifier: str) -> CharacterRecord:
        identifier = clean_text(identifier, "identifier")
        matches = [record for record in self.list() if identifier in (record.id, record.slug)]
        if not matches:
            raise CharacterNotFoundError(f"Unknown character '{identifier}'")
        if len(matches) > 1:
            raise MalformedCharacterMetadataError(
                f"Multiple records use identifier '{identifier}'"
            )
        return matches[0]

    def delete(self, identifier: str) -> None:
        record = self.get(identifier)
        with self._character_creation_lock(), self._character_lock(record.slug):
            try:
                current = self._get_locked(record.slug)
                self._storage.remove_tree(
                    self._storage.component_dir,
                    current.slug,
                )
            except StorageMissingError as exc:
                raise CharacterNotFoundError(
                    f"Unknown character '{identifier}'"
                ) from exc

    def reference_bytes(self, record: CharacterRecord) -> bytes:
        if not record.reference_asset:
            raise CharacterLibraryError(
                f"Character '{record.name}' has no canonical reference asset"
            )
        try:
            with self._storage.directory_for((record.slug,)) as directory:
                return self._storage.read_bytes(directory, record.reference_asset)
        except UnsafeStorageError as exc:
            raise CharacterLibraryError(str(exc)) from exc
        except SecureStorageError as exc:
            raise CharacterLibraryError(
                f"Canonical reference asset is unavailable for '{record.name}'"
            ) from exc

    def complete_identity(
        self,
        record: CharacterRecord,
        *,
        reference: bytes | None = None,
        enriched_description: str | None = None,
        reference_bytes: bytes | None = None,
        enriched: str | None = None,
    ) -> CharacterRecord:
        """Atomically publish missing identity fields for one stable record."""

        if reference is not None and reference_bytes is not None:
            raise CharacterLibraryError("Provide only one reference asset")
        if enriched_description is not None and enriched is not None:
            raise CharacterLibraryError("Provide only one enriched description")
        return _complete_identity(
            self,
            record,
            reference=reference if reference is not None else reference_bytes,
            enriched_description=(
                enriched_description if enriched_description is not None else enriched
            ),
        )

    def complete_identity_locked(
        self,
        record: CharacterRecord,
        *,
        lock: object,
        reference: bytes | None = None,
        enriched_description: str | None = None,
    ) -> CharacterRecord:
        """Publish identity fields using a lock already held by the caller."""

        return _complete_identity(
            self,
            record,
            reference=reference,
            enriched_description=enriched_description,
            lock=lock,
        )

    update_identity = complete_identity
    complete_character_identity = complete_identity
    complete = complete_identity
    def create(
        self,
        name: str,
        description: str,
        *,
        reference_path: Path | str | None = None,
        enriched_description: str | None = None,
        source: str = "created",
    ) -> CharacterRecord:
        name = clean_text(name, "name")
        description = clean_text(description, "description")
        source = clean_text(source, "source")
        enriched = (
            clean_text(enriched_description, "enriched_description")
            if enriched_description is not None
            else None
        )
        existing = self.list()
        if any(record.name.casefold() == name.casefold() for record in existing):
            raise CharacterAlreadyExistsError(f"Character '{name}' already exists")
        reference = self._validated_reference(reference_path)
        return self._create_record(name, description, reference, enriched, source, existing)
    create_character = create

    def import_existing(
        self,
        source_dir: Path | str,
        *,
        description: str | None = None,
        name: str | None = None,
    ) -> CharacterRecord:
        refs_path = import_refs(source_dir)
        description = clean_text(description or "", "description")
        try:
            source = SecureStorage.anchor_existing(
                refs_path, operation_hook=self._storage.operation_hook
            )
        except StorageMissingError as exc:
            raise CharacterImportError(
                "Import source must be an output folder containing 'refs/'"
            ) from exc
        with source:
            names = source.list_names(source.root_dir)
            images = sorted(
                (
                    item for item in names
                    if item.casefold().endswith(".png")
                ),
                key=str.casefold,
            )
            selected, selected_name = select_image(images, name)
            try:
                image_bytes = source.read_bytes(source.root_dir, selected)
            except SecureStorageError as exc:
                raise CharacterImportError(
                    "Reference asset is unavailable"
                ) from exc
            try:
                validate_png_bytes(image_bytes)
            except CharacterImportError:
                raise
            except Exception as exc:
                raise CharacterImportError("Reference asset is not a valid PNG") from exc
            enriched = read_enriched(source, names, selected_name)
        existing = self.list()
        if any(record.name.casefold() == selected_name.casefold() for record in existing):
            raise CharacterAlreadyExistsError(
                f"Character '{selected_name}' already exists"
            )
        return self._create_record(
            selected_name,
            description,
            image_bytes,
            enriched,
            "imported",
            existing,
        )

    import_character = import_existing
