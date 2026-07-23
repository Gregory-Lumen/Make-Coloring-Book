"""Crash-releasing interprocess locks for secure storage operations."""

from __future__ import annotations

import os
import time

from secure_storage_types import (
    SecureDirectory,
    StorageLockError,
    StorageUnsupportedError,
)

if os.name != "nt":
    import fcntl


class StorageLock:
    """Own one native lock handle until the operation scope exits."""

    def __init__(
        self,
        native: object,
        *,
        windows: bool = False,
        parents: tuple[SecureDirectory, ...] = (),
    ) -> None:
        self.native = native
        self.windows = windows
        self.parents = parents
        self.closed = False

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        first_error: BaseException | None = None
        try:
            if self.windows:
                from secure_storage_windows_api import close_handle

                close_handle(self.native)
            else:
                try:
                    fcntl.flock(self.native, fcntl.LOCK_UN)
                finally:
                    os.close(self.native)
        except BaseException as exc:
            first_error = exc
        for parent in reversed(self.parents):
            try:
                parent.close()
            except BaseException as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error

    def __enter__(self) -> "StorageLock":
        if self.closed:
            raise StorageLockError("Storage lock handle is closed")
        return self

    def __exit__(self, _type: object, _value: object, _traceback: object) -> None:
        self.close()


def acquire_lock(directory: SecureDirectory, name: str) -> StorageLock:
    """Open a no-follow lock file and acquire its crash-releasing lock."""

    if os.name == "nt":
        return _acquire_windows(directory, name)
    return _acquire_posix(directory, name)


def _acquire_posix(directory: SecureDirectory, name: str) -> StorageLock:
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(name, flags, 0o600, dir_fd=directory.native)
    except OSError as exc:
        raise StorageLockError("Could not open storage lock") from exc
    try:
        if not _regular_fd(fd):
            raise StorageLockError("Storage lock is not a regular file")
        fcntl.flock(fd, fcntl.LOCK_EX)
        return StorageLock(fd)
    except BaseException:
        os.close(fd)
        raise


def _regular_fd(fd: int) -> bool:
    import stat

    try:
        return stat.S_ISREG(os.fstat(fd).st_mode)
    except OSError as exc:
        raise StorageLockError("Could not inspect storage lock") from exc


def _acquire_windows(directory: SecureDirectory, name: str) -> StorageLock:
    if not hasattr(directory, "path"):
        raise StorageUnsupportedError("Windows lock path is unavailable")
    from secure_storage_windows_api import (
        FILE_SHARE_NONE,
        GENERIC_READ,
        GENERIC_WRITE,
        INVALID_HANDLE_VALUE,
        OPEN_ALWAYS,
        close_handle,
        last_error,
        open_handle,
        tag_info,
        FILE_ATTRIBUTE_DIRECTORY,
        FILE_ATTRIBUTE_REPARSE_POINT,
    )

    while True:
        handle = open_handle(
            directory.path / name,
            GENERIC_READ | GENERIC_WRITE,
            OPEN_ALWAYS,
            directory=False,
            share=FILE_SHARE_NONE,
        )
        if handle not in (None, INVALID_HANDLE_VALUE):
            break
        code = last_error()
        if code != 32:
            raise StorageLockError("Could not open storage lock")
        time.sleep(0.01)
    try:
        attributes, tag = tag_info(handle)
        if attributes & FILE_ATTRIBUTE_REPARSE_POINT or tag:
            raise StorageLockError("Storage lock contains a reparse point")
        if attributes & FILE_ATTRIBUTE_DIRECTORY:
            raise StorageLockError("Storage lock is not a regular file")
        return StorageLock(handle, windows=True)
    except BaseException:
        close_handle(handle)
        raise
