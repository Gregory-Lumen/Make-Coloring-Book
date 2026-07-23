"""Windows directory anchors with no delete sharing."""

from __future__ import annotations

import os
from pathlib import Path

from secure_storage import (
    SecureDirectory,
    StorageAlreadyExistsError,
    StorageNotDirectoryError,
    UnsafeStorageError,
)
from secure_storage_windows_api import (
    DELETE,
    FILE_ATTRIBUTE_DIRECTORY,
    FILE_ATTRIBUTE_REPARSE_POINT,
    FILE_SHARE_READ,
    FILE_SHARE_WRITE,
    GENERIC_READ,
    INVALID_HANDLE_VALUE,
    OPEN_EXISTING,
    create_directory,
    identity,
    last_error,
    open_handle,
    tag_info,
)
from secure_storage_windows_ops import WindowsOperations, _mapped


class WindowsBackend(WindowsOperations):
    """Hold each pathname component without sharing directory deletion."""

    def __init__(self, owner: object, root: Path, *, create: bool, writable: bool) -> None:
        self.owner = owner
        self.writable = writable
        self._anchors: list[SecureDirectory] = []
        try:
            self.root_directory = self._anchor(root, create=create, writable=writable)
        except BaseException:
            try:
                self.close()
            except BaseException:
                pass
            raise

    def _anchor(self, path: Path, *, create: bool, writable: bool) -> SecureDirectory:
        absolute = Path(os.path.abspath(os.fspath(path)))
        current = Path(absolute.anchor)
        components = absolute.parts[1:]
        if not components:
            directory = self._open_anchor(current, writable)
            self._anchors.append(directory)
            return directory
        for index, component in enumerate(components):
            if not self._anchors:
                self._anchors.append(self._open_anchor(current, False))
            parent = self._anchors[-1]
            next_path = current / component
            if create:
                self.owner.before_sensitive(f"create-directory:{component}")
                if not create_directory(next_path):
                    code = last_error()
                    if code not in (80, 183):
                        raise _mapped(code)
            directory = self._open_directory_handle(
                parent,
                component,
                next_path,
                writable=writable and index == len(components) - 1,
            )
            self._anchors.append(directory)
            current = next_path
        return self._anchors[-1]

    def _open_anchor(self, path: Path, writable: bool) -> SecureDirectory:
        self.owner.before_sensitive("open-directory-anchor")
        handle = open_handle(
            path,
            GENERIC_READ,
            OPEN_EXISTING,
            directory=True,
            share=FILE_SHARE_READ | FILE_SHARE_WRITE,
        )
        return self._directory_from_handle(handle, path, None, writable)

    def _open_directory_handle(
        self,
        parent: SecureDirectory,
        name: str,
        path: Path,
        *,
        delete_access: bool = False,
        writable: bool | None = None,
    ) -> SecureDirectory:
        del writable
        self.owner.before_sensitive(f"open-directory:{name}")
        handle = open_handle(
            path,
            GENERIC_READ | (DELETE if delete_access else 0),
            OPEN_EXISTING,
            directory=True,
            share=FILE_SHARE_READ | FILE_SHARE_WRITE,
        )
        return self._directory_from_handle(handle, path, parent, self.writable)

    def _directory_from_handle(
        self,
        handle: object,
        path: Path,
        parent: SecureDirectory | None,
        writable: bool,
    ) -> SecureDirectory:
        if handle in (None, INVALID_HANDLE_VALUE):
            raise _mapped(last_error())
        try:
            try:
                attributes, tag = tag_info(handle)
            except OSError:
                if parent is not None or path != Path(path.anchor):
                    raise
                attributes = identity(handle)[2]
                tag = 0
            if attributes & FILE_ATTRIBUTE_REPARSE_POINT or tag:
                raise UnsafeStorageError(
                    "Storage path contains a symlink, junction, or reparse point"
                )
            if not attributes & FILE_ATTRIBUTE_DIRECTORY:
                raise StorageNotDirectoryError("Storage entry is not a directory")
            directory = SecureDirectory(self, handle, path, (), writable)
            directory.parent = parent
            directory.identity = identity(handle)
            return directory
        except BaseException:
            self._close_raw_preserving(handle)
            raise

    def open_directory(
        self,
        parent: SecureDirectory,
        name: str,
        *,
        create: bool,
        exclusive: bool = False,
        delete_access: bool = False,
    ) -> SecureDirectory:
        path = parent.path / name
        if create:
            self.owner.before_sensitive(f"create-directory:{name}")
            if not create_directory(path):
                code = last_error()
                if code in (80, 183):
                    if exclusive:
                        raise StorageAlreadyExistsError(
                            "Storage directory already exists"
                        )
                else:
                    raise _mapped(code)
        return self._open_directory_handle(
            parent, name, path, delete_access=delete_access
        )


def _invalid(handle: object) -> bool:
    return handle in (None, INVALID_HANDLE_VALUE)
