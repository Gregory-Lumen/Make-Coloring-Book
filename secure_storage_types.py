"""Shared secure-storage errors and scoped directory handles."""

from __future__ import annotations

from pathlib import Path
from typing import Callable


class SecureStorageError(OSError):
    """Base error for an unsafe or failed filesystem operation."""


class UnsafeStorageError(SecureStorageError):
    """Raised when a symlink, junction, or unsupported reparse point is found."""


class StorageMissingError(SecureStorageError):
    """Raised when a required directory or file does not exist."""


class StorageAlreadyExistsError(SecureStorageError):
    """Raised when an exclusive creation finds an existing entry."""


class StorageNotDirectoryError(SecureStorageError):
    """Raised when a directory operation encounters a non-directory entry."""


class StorageUnsupportedError(SecureStorageError):
    """Raised when the host lacks a required safe filesystem primitive."""


class StorageLockError(SecureStorageError):
    """Raised when an interprocess storage lock cannot be acquired."""


OperationHook = Callable[[str], None]


class SecureDirectory:
    """A native directory handle with a deterministic scoped lifetime."""

    def __init__(
        self,
        backend: object,
        native: object,
        path: Path,
        key: tuple[str, ...],
        writable: bool,
    ) -> None:
        self.backend = backend
        self.native = native
        self.path = path
        self.key = key
        self.writable = writable
        self.parent: SecureDirectory | None = None
        self.closed = False
        self._owned_parents: list[SecureDirectory] = []
        self._auxiliary_natives: list[object] = []

    def close(self) -> None:
        errors: list[BaseException] = []
        if not self.closed:
            native = self.native
            auxiliary = tuple(self._auxiliary_natives)
            self.closed = True
            self.native = None
            self._auxiliary_natives.clear()
            close_native = getattr(self.backend, "close_native", None)
            for handle in auxiliary:
                try:
                    if close_native is None:
                        self.backend.close_directory(_DirectoryView(handle))
                    else:
                        close_native(handle)
                except BaseException as exc:
                    errors.append(exc)
            try:
                if native is not None:
                    if close_native is None:
                        self.backend.close_directory(_DirectoryView(native))
                    else:
                        close_native(native)
            except BaseException as exc:
                errors.append(exc)
        for parent in reversed(self._owned_parents):
            try:
                parent.close()
            except BaseException as exc:
                errors.append(exc)
        self._owned_parents.clear()
        if errors:
            raise errors[0]

    def _detach_for_replacement(self) -> tuple[object, tuple[object, ...]]:
        if self.closed or self.native is None:
            raise SecureStorageError("Storage directory handle is closed")
        native = self.native
        auxiliary = tuple(self._auxiliary_natives)
        self.closed = True
        self.native = None
        self._auxiliary_natives.clear()
        return native, auxiliary

    _take_for_replacement = _detach_for_replacement

    @property
    def rename_native(self) -> object:
        if self._auxiliary_natives:
            return self._auxiliary_natives[0]
        return self.native

    def __enter__(self) -> "SecureDirectory":
        if self.closed:
            raise SecureStorageError("Storage directory handle is closed")
        return self

    def __exit__(self, _type: object, value: object, _traceback: object) -> None:
        try:
            self.close()
        except BaseException:
            if value is None:
                raise


class _DirectoryView:
    def __init__(self, native: object) -> None:
        self.native = native


def validate_name(name: str) -> None:
    if (
        not isinstance(name, str)
        or not name
        or name in {".", ".."}
        or "/" in name
        or "\\" in name
        or ":" in name
        or any(ord(character) < 32 for character in name)
    ):
        raise SecureStorageError("Storage entry name is unsafe")
