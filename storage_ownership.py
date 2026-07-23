"""Explicit operation ownership markers for bounded crash recovery."""

from __future__ import annotations

import json
import re
from typing import Any

from secure_storage import (
    SecureDirectory,
    SecureStorage,
    SecureStorageError,
    StorageMissingError,
)

OWNER_FILENAME = ".operation-owner.json"
OWNER_SCHEMA_VERSION = 1
_OWNER_TOKEN = re.compile(r"[0-9a-f]{32}\Z")


def write_owner(
    storage: SecureStorage,
    directory: SecureDirectory,
    owner: str,
    kind: str,
    target: str,
) -> None:
    if not _OWNER_TOKEN.fullmatch(owner):
        raise SecureStorageError("Invalid storage operation owner")
    storage.write_text_atomic(
        directory,
        OWNER_FILENAME,
        json.dumps(
            {
                "schema_version": OWNER_SCHEMA_VERSION,
                "owner": owner,
                "kind": kind,
                "target": target,
            },
            separators=(",", ":"),
        )
        + "\n",
    )


def read_owner(
    storage: SecureStorage,
    directory: SecureDirectory,
    *,
    kind: str,
    target: str,
) -> str | None:
    payload = read_owner_info(storage, directory)
    if payload is None or payload["kind"] != kind or payload["target"] != target:
        return None
    return payload["owner"]


def read_owner_info(
    storage: SecureStorage, directory: SecureDirectory
) -> dict[str, str] | None:
    try:
        payload: Any = json.loads(storage.read_text(directory, OWNER_FILENAME))
    except (StorageMissingError, UnicodeDecodeError, ValueError):
        return None
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") != OWNER_SCHEMA_VERSION
        or not isinstance(payload.get("owner"), str)
        or not _OWNER_TOKEN.fullmatch(payload["owner"])
    ):
        return None
    if not isinstance(payload.get("kind"), str) or not isinstance(
        payload.get("target"), str
    ):
        return None
    return {
        "owner": payload["owner"],
        "kind": payload["kind"],
        "target": payload["target"],
    }


def clear_owner(storage: SecureStorage, directory: SecureDirectory) -> None:
    try:
        storage.remove_file(directory, OWNER_FILENAME)
    except StorageMissingError:
        return
