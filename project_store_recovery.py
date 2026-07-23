"""Bounded recovery of owned project artifacts.

Recovery deletes only a marker's exact generation target.  A staging marker
must also match its directory owner token and the target generation's owner.
Mismatched markers remain for inspection instead of authorizing deletion.
"""

from __future__ import annotations

import re

from project_store_types import MalformedProjectError, UnsafeProjectPathError
from secure_storage import (
    SecureStorageError,
    StorageMissingError,
    StorageNotDirectoryError,
    UnsafeStorageError,
)
from storage_ownership import clear_owner, read_owner, read_owner_info

_STAGING_NAME = re.compile(r"\.staging-(?P<owner>[0-9a-f]{32})\Z")
_GENERATION_NAME = re.compile(r"\d{8}\Z")


def recover_project(store: object, identifier: str) -> None:
    """Remove only owned, unreferenced generations for one locked project."""

    storage = store._storage.secure
    remove_project = False
    try:
        with storage.open_directory(storage.component_dir, identifier) as project:
            active_name = _active_name(store, project)
            protected_names = _protected_names(store, project)
            project_owner = read_owner(
                storage, project, kind="project", target=identifier
            )
            if active_name is None and project_owner is not None:
                remove_project = True
            elif active_name is not None and project_owner is not None:
                clear_owner(storage, project)
            if not remove_project:
                try:
                    with storage.open_directory(
                        project, store.generations_directory
                    ) as generations:
                        names = storage.list_names(generations)
                        staging_owners: dict[str, str | None] = {}
                        for name in names:
                            if _STAGING_NAME.fullmatch(name):
                                _recover_generation(
                                    store,
                                    generations,
                                    identifier,
                                    name,
                                    active_name,
                                    protected_names,
                                    staging_owners,
                                )
                        for name in names:
                            if _GENERATION_NAME.fullmatch(name):
                                _recover_generation(
                                    store,
                                    generations,
                                    identifier,
                                    name,
                                    active_name,
                                    protected_names,
                                    staging_owners,
                                )
                except StorageMissingError:
                    return
    except StorageMissingError:
        return
    except StorageNotDirectoryError:
        raise MalformedProjectError("Project generations are not a directory")
    except UnsafeStorageError:
        raise
    except SecureStorageError as exc:
        raise MalformedProjectError("Project recovery failed") from exc
    if remove_project:
        storage.remove_tree(storage.component_dir, identifier)


def _active_name(store: object, project: object) -> str | None:
    try:
        _generation, directory = store._storage.active_generation(
            project, store.pointer_filename
        )
    except UnsafeProjectPathError:
        raise
    except MalformedProjectError:
        return None
    with directory:
        return directory.path.name


def _protected_names(store: object, project: object) -> set[str]:
    try:
        return store._storage.readable_pointer_generations(
            project, store.pointer_filename
        )
    except UnsafeProjectPathError:
        raise
    except MalformedProjectError:
        return set()


def _recover_generation(
    store: object,
    generations: object,
    identifier: str,
    name: str,
    active_name: str | None,
    protected_names: set[str],
    staging_owners: dict[str, str | None],
) -> None:
    storage = store._storage.secure
    remove = False
    abandoned_target: str | None = None
    owner: str | None = None
    try:
        with storage.open_directory(generations, name) as generation:
            info = read_owner_info(storage, generation)
            if info is None or info["kind"] != "generation":
                return
            if _STAGING_NAME.fullmatch(name):
                match = _STAGING_NAME.fullmatch(name)
                if info["owner"] != match.group("owner"):
                    return
                abandoned_target = _target_generation(identifier, info["target"])
                if abandoned_target is None:
                    return
                if abandoned_target in protected_names:
                    return
                if abandoned_target in staging_owners:
                    if staging_owners[abandoned_target] != info["owner"]:
                        staging_owners[abandoned_target] = None
                else:
                    staging_owners[abandoned_target] = info["owner"]
                target_owner = _generation_owner(
                    storage, generations, identifier, abandoned_target
                )
                if target_owner is not None and target_owner != info["owner"]:
                    return
                owner = info["owner"]
                remove = True
            elif _GENERATION_NAME.fullmatch(name):
                if info["target"] != f"{identifier}:{name}":
                    return
                if name in staging_owners and staging_owners[name] != info["owner"]:
                    return
                if name in protected_names:
                    if name == active_name:
                        storage.remove_file(generation, ".operation-owner.json")
                    return
                if name == active_name:
                    storage.remove_file(generation, ".operation-owner.json")
                else:
                    remove = True
            else:
                return
        if remove:
            storage.remove_tree(generations, name)
        if abandoned_target and abandoned_target != active_name and owner is not None:
            _remove_owned_generation(
                storage, generations, identifier, abandoned_target, owner
            )
    except StorageMissingError:
        return
    except StorageNotDirectoryError:
        return


def _target_generation(identifier: str, target: str) -> str | None:
    prefix = f"{identifier}:"
    if not target.startswith(prefix):
        return None
    name = target[len(prefix) :]
    return name if _GENERATION_NAME.fullmatch(name) else None


def _generation_owner(
    storage: object,
    generations: object,
    identifier: str,
    name: str,
) -> str | None:
    try:
        with storage.open_directory(generations, name) as generation:
            info = read_owner_info(storage, generation)
            if info is None:
                return None
            if (
                info["kind"] != "generation"
                or info["target"] != f"{identifier}:{name}"
            ):
                return ""
            return info["owner"]
    except StorageMissingError:
        return None
    except StorageNotDirectoryError:
        return ""


def _remove_owned_generation(
    storage: object,
    generations: object,
    identifier: str,
    name: str,
    owner: str,
) -> None:
    try:
        with storage.open_directory(generations, name) as generation:
            info = read_owner_info(storage, generation)
            if (
                info is None
                or info["kind"] != "generation"
                or info["owner"] != owner
                or info["target"] != f"{identifier}:{name}"
            ):
                return
        storage.remove_tree(generations, name)
    except (StorageMissingError, StorageNotDirectoryError):
        return
