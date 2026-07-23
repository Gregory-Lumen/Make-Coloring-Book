"""Record persistence operations for the character library."""

from __future__ import annotations

import hashlib
import json
import uuid
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

from character_library_imports import read_reference
from character_library_types import (
    CharacterAlreadyExistsError,
    CharacterImportError,
    CharacterLibraryError,
    CharacterRecord,
    MalformedCharacterMetadataError,
    clean_text,
    slug_base,
)
from character_library_recovery import recover_slug
from secure_storage import (
    SecureDirectory,
    SecureStorage,
    SecureStorageError,
    StorageNotDirectoryError,
)
from storage_ownership import clear_owner, write_owner


def atomic_json(
    storage: SecureStorage, directory: SecureDirectory, name: str, payload: dict
) -> None:
    storage.write_text_atomic(
        directory,
        name,
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
    )


class CharacterLibraryOperations:
    """Implement record validation and operation-scoped writes."""

    def _atomic_json(
        self, storage: SecureStorage, directory: SecureDirectory, name: str, payload: dict
    ) -> None:
        atomic_json(storage, directory, name, payload)

    def _validated_reference(self, reference_path: Path | str | None) -> bytes | None:
        if reference_path is None:
            return None
        try:
            return read_reference(reference_path, self._storage.operation_hook)
        except CharacterImportError as exc:
            raise CharacterLibraryError(str(exc)) from exc

    def _create_record(
        self,
        name: str,
        description: str,
        reference: bytes | None,
        enriched: str | None,
        source: str,
        existing: list[CharacterRecord],
    ) -> CharacterRecord:
        del existing
        base = slug_base(name)
        with ExitStack() as locks:
            locks.enter_context(self._character_creation_lock())
            locks.enter_context(self._character_lock(base))
            recover_slug(self, base)
            records = self._list_unlocked()
            if any(record.name.casefold() == name.casefold() for record in records):
                raise CharacterAlreadyExistsError(f"Character '{name}' already exists")
            slug = self._choose_slug(base, name, records)
            if slug != base:
                locks.enter_context(self._character_lock(slug))
                recover_slug(self, slug)
                records = self._list_unlocked()
                if any(record.name.casefold() == name.casefold() for record in records):
                    raise CharacterAlreadyExistsError(f"Character '{name}' already exists")
            record = CharacterRecord(
                id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"make-coloring-book:{name}")),
                name=name,
                description=description,
                slug=slug,
                reference_asset=self.reference_filename if reference else None,
                enriched_description=enriched,
                source=source,
                created_at=datetime.now(UTC).isoformat(),
            )
            self._write_record(record, reference)
            return record

    @staticmethod
    def _choose_slug(
        base: str, name: str, records: list[CharacterRecord]
    ) -> str:
        slugs = {record.slug for record in records}
        if base not in slugs:
            return base
        digest = hashlib.sha256(name.encode()).hexdigest()[:8]
        candidate = f"{base}-{digest}"
        suffix = 2
        while candidate in slugs:
            candidate = f"{base}-{digest}-{suffix}"
            suffix += 1
        return candidate

    def _write_record(self, record: CharacterRecord, reference: bytes | None) -> None:
        owner = uuid.uuid4().hex
        staging_name = f"{record.slug}-{owner}"
        secure = self._storage
        owned_staging = False
        owned_record = False
        try:
            with self._storage.root_directory_for((".staging",), create=True) as staging_root:
                with self._storage.ensure_directory(
                    staging_root, staging_name, exclusive=True, delete_access=True
                ) as staging:
                    owned_staging = True
                    write_owner(secure, staging, owner, "character", record.slug)
                    if secure.supports_directory_rename:
                        self._write_record_files(staging, record, reference)
                if secure.supports_directory_rename:
                    with secure.rename_directory(
                        staging_root,
                        staging_name,
                        self._storage.component_dir,
                        record.slug,
                    ):
                        pass
                    owned_staging = False
                    owned_record = True
                    with secure.open_directory(
                        self._storage.component_dir, record.slug
                    ) as directory:
                        clear_owner(secure, directory)
                else:
                    with secure.ensure_directory(
                        self._storage.component_dir,
                        record.slug,
                        exclusive=True,
                        delete_access=True,
                    ) as directory:
                        owned_record = True
                        with secure.ensure_directory(
                            directory, ".in-progress", exclusive=True
                        ) as marker:
                            write_owner(secure, marker, owner, "character", record.slug)
                        self._write_record_files(directory, record, reference)
                        secure.remove_tree(directory, ".in-progress")
                    secure.remove_tree(staging_root, staging_name)
                    owned_staging = False
        except BaseException as error:
            try:
                if owned_record:
                    secure.remove_tree(self._storage.component_dir, record.slug)
                if owned_staging:
                    with self._storage.root_directory_for((".staging",)) as staging_root:
                        secure.remove_tree(staging_root, staging_name)
            except BaseException as cleanup_error:
                error.add_note(f"Character cleanup failed: {cleanup_error}")
            raise

    def _write_record_files(
        self,
        directory: SecureDirectory,
        record: CharacterRecord,
        reference: bytes | None,
    ) -> None:
        if reference is not None:
            self._storage.write_bytes_atomic(
                directory, self.reference_filename, reference
            )
        self._atomic_json(
            self._storage,
            directory,
            self.metadata_filename,
            {
                "schema_version": self.schema_version,
                "id": record.id,
                "name": record.name,
                "description": record.description,
                "slug": record.slug,
                "reference_asset": record.reference_asset,
                "enriched_description": record.enriched_description,
                "source": record.source,
                "created_at": record.created_at,
            },
        )

    def _is_in_progress(self, directory: SecureDirectory) -> bool:
        if ".in-progress" not in self._storage.list_names(directory):
            return False
        try:
            with self._storage.open_directory(directory, ".in-progress"):
                return True
        except StorageNotDirectoryError as exc:
            raise MalformedCharacterMetadataError(
                "Invalid in-progress character marker"
            ) from exc

    def _read_record(self, directory: SecureDirectory) -> CharacterRecord:
        try:
            payload = json.loads(
                self._storage.read_text(directory, self.metadata_filename)
            )
        except (OSError, json.JSONDecodeError) as exc:
            raise MalformedCharacterMetadataError("Malformed character metadata") from exc
        required = {
            "schema_version",
            "id",
            "name",
            "description",
            "slug",
            "reference_asset",
            "source",
            "created_at",
        }
        if not isinstance(payload, dict) or not required.issubset(payload):
            raise MalformedCharacterMetadataError("Missing fields in character metadata")
        if payload["schema_version"] != self.schema_version or payload["slug"] != directory.path.name:
            raise MalformedCharacterMetadataError("Invalid character metadata identity")
        try:
            record = CharacterRecord(
                id=clean_text(payload["id"], "id"),
                name=clean_text(payload["name"], "name"),
                description=clean_text(payload["description"], "description"),
                slug=clean_text(payload["slug"], "slug"),
                reference_asset=payload["reference_asset"],
                enriched_description=payload.get("enriched_description"),
                source=clean_text(payload["source"], "source"),
                created_at=clean_text(payload["created_at"], "created_at"),
            )
        except (TypeError, CharacterLibraryError) as exc:
            raise MalformedCharacterMetadataError("Invalid character metadata") from exc
        if record.reference_asset == "":
            raise MalformedCharacterMetadataError("Empty reference asset")
        if record.reference_asset is not None and not isinstance(record.reference_asset, str):
            raise MalformedCharacterMetadataError("Invalid reference asset")
        if record.enriched_description is not None and not isinstance(
            record.enriched_description, str
        ):
            raise MalformedCharacterMetadataError("Invalid enriched description")
        if record.reference_asset:
            try:
                self._storage.validate_file(directory, record.reference_asset)
            except SecureStorageError as exc:
                raise MalformedCharacterMetadataError("Missing reference asset") from exc
        return record
