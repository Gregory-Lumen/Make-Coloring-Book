"""Compatibility helpers for configured storage paths.

Store implementations use :mod:`secure_storage` for all actual operations.
These helpers remain for callers that imported the earlier validation API.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from secure_storage import SecureStorage, UnsafeStorageError


class LinkedStoragePathError(OSError):
    """Raised when a path contains a link-like component."""


def absolute_path(configured: Path | str) -> Path:
    return Path(os.path.abspath(os.path.expanduser(os.fspath(configured))))


def validate_components(path: Path, description: str) -> None:
    del description
    try:
        with SecureStorage.anchor_existing(path):
            return
    except UnsafeStorageError as exc:
        raise LinkedStoragePathError(
            "Storage path contains a symlink, junction, or reparse point"
        ) from exc


def canonical_path(path: Path, description: str) -> Path:
    validate_components(path, description)
    return absolute_path(path)


def is_link_like(path: Path) -> bool:
    try:
        attributes = os.lstat(path)
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(attributes.st_mode) or bool(
        getattr(attributes, "st_file_attributes", 0) & 0x400
    )
