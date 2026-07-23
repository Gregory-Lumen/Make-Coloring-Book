"""Bounded recovery for owned character staging and in-progress records."""

from __future__ import annotations

import re

from character_library_types import MalformedCharacterMetadataError
from secure_storage import (
    StorageMissingError,
    StorageNotDirectoryError,
)
from storage_ownership import read_owner

_STAGING = re.compile(r"(?P<slug>.+)-[0-9a-f]{32}\Z")
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")


def recover_slug(library: object, slug: str) -> None:
    """Recover one slug while its per-slug lock is held."""

    storage = library._storage
    _recover_staging(library, slug)
    remove_record = False
    try:
        with storage.directory_for((slug,)) as directory:
            names = storage.list_names(directory)
            if ".in-progress" not in names:
                owner = read_owner(
                    storage,
                    directory,
                    kind="character",
                    target=slug,
                )
                if owner is not None:
                    try:
                        library._read_record(directory)
                    except MalformedCharacterMetadataError:
                        remove_record = True
                    else:
                        _clear_record_owner(storage, directory)
            else:
                with storage.open_directory(directory, ".in-progress"):
                    pass
                try:
                    library._read_record(directory)
                except MalformedCharacterMetadataError:
                    remove_record = True
                else:
                    storage.remove_tree(directory, ".in-progress")
    except StorageMissingError:
        return
    except StorageNotDirectoryError as exc:
        raise MalformedCharacterMetadataError(
            "Invalid in-progress character marker"
        ) from exc
    if remove_record:
        storage.remove_tree(storage.component_dir, slug)


def recover_all(library: object) -> None:
    """Recover only slugs discoverable in bounded record/staging names."""

    storage = library._storage
    names = storage.list_names(storage.component_dir)
    slugs = {name for name in names if _SLUG.fullmatch(name)}
    try:
        with storage.root_directory_for((".staging",)) as staging:
            for name in storage.list_names(staging):
                match = _STAGING.fullmatch(name)
                if match and _SLUG.fullmatch(match.group("slug")):
                    slugs.add(match.group("slug"))
    except StorageMissingError:
        pass
    for slug in sorted(slugs):
        with library._character_lock(slug):
            recover_slug(library, slug)


def _recover_staging(library: object, slug: str) -> None:
    storage = library._storage
    owned = False
    try:
        with storage.root_directory_for((".staging",)) as staging:
            for name in storage.list_names(staging):
                match = _STAGING.fullmatch(name)
                if not match or match.group("slug") != slug:
                    continue
                with storage.open_directory(staging, name) as candidate:
                    owner = read_owner(
                        storage,
                        candidate,
                        kind="character",
                        target=slug,
                    )
                    if owner is None:
                        continue
                    owned = True
                storage.remove_tree(staging, name)
    except StorageMissingError:
        return
    if owned:
        _discard_incomplete_record(library, slug)


def _discard_incomplete_record(library: object, slug: str) -> None:
    storage = library._storage
    remove = False
    try:
        with storage.directory_for((slug,)) as directory:
            try:
                library._read_record(directory)
            except MalformedCharacterMetadataError:
                remove = True
    except StorageMissingError:
        return
    if remove:
        storage.remove_tree(storage.component_dir, slug)


def _clear_record_owner(storage: object, directory: object) -> None:
    from storage_ownership import clear_owner

    clear_owner(storage, directory)
