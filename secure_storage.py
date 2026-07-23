"""Handle-anchored storage primitives used by the project and character stores.

The public contract is deliberately small: a :class:`SecureStorage` owns an
absolute root and, optionally, one named child root.  Directory objects keep
the native directory handle alive.  File operations are performed relative to
those directory objects and reject reparse points/symlinks rather than
falling back to pathname checks.
"""

from __future__ import annotations

import os
from pathlib import Path
from secure_storage_types import (
    OperationHook,
    SecureDirectory,
    SecureStorageError,
    StorageAlreadyExistsError,
    StorageMissingError,
    StorageNotDirectoryError,
    StorageLockError,
    StorageUnsupportedError,
    UnsafeStorageError,
    validate_name,
)


class SecureStorage:
    """Own verified directory handles and expose confined file operations."""

    def __init__(
        self,
        root: Path | str,
        component: str | None = None,
        *,
        operation_hook: OperationHook | None = None,
        create: bool = True,
        writable: bool = True,
    ) -> None:
        self.root = Path(root).expanduser().absolute()
        self.component = component
        self._hook = operation_hook
        self._directories: dict[tuple[str, ...], SecureDirectory] = {}
        backend_type = _backend_type()
        self.component_dir: SecureDirectory | None = None
        self._backend = backend_type(self, self.root, create=create, writable=writable)
        try:
            self.root_dir = self._register(self._backend.root_directory, ())
            if component is not None:
                validate_name(component)
                self.component_dir = self.ensure_directory(
                    self.root_dir, component, exclusive=False, hold=True
                )
        except BaseException:
            try:
                self.close()
            except BaseException:
                pass
            raise

    @classmethod
    def anchor_existing(
        cls, path: Path | str, *, operation_hook: OperationHook | None = None
    ) -> "SecureStorage":
        return cls(path, None, operation_hook=operation_hook, create=False, writable=False)

    def before_sensitive(self, operation: str) -> None:
        """Invoke an optional deterministic race-test hook."""

        if self._hook is not None:
            self._hook(operation)

    def set_operation_hook(self, hook: OperationHook | None) -> None:
        self._hook = hook

    @property
    def operation_hook(self) -> OperationHook | None:
        return self._hook

    @property
    def supports_directory_rename(self) -> bool:
        return bool(getattr(self._backend, "supports_directory_rename", True))

    def _register(self, directory: SecureDirectory, key: tuple[str, ...]) -> SecureDirectory:
        existing = self._directories.get(key)
        if existing is not None and not existing.closed:
            directory.close()
            return existing
        directory.key = key
        self._directories[key] = directory
        return directory

    def _walk(
        self,
        parent: SecureDirectory,
        parts: tuple[str, ...],
        *,
        create: bool,
        exclusive: bool,
        hold: bool,
    ) -> SecureDirectory:
        current = parent
        opened: list[SecureDirectory] = []
        try:
            for index, name in enumerate(parts):
                validate_name(name)
                key = current.key + (name,)
                cached = self._directories.get(key) if hold else None
                if cached is not None and not cached.closed:
                    current = cached
                    continue
                child = self._backend.open_directory(
                    current,
                    name,
                    create=create,
                    exclusive=exclusive if index == len(parts) - 1 else False,
                )
                opened.append(child)
                current = self._register(child, key) if hold else child
                exclusive = False
            if not hold and opened:
                current._owned_parents.extend(opened[:-1])
            return current
        except BaseException:
            for directory in reversed(opened):
                if directory.closed:
                    continue
                try:
                    directory.close()
                except BaseException:
                    pass
                if self._directories.get(directory.key) is directory:
                    self._directories.pop(directory.key, None)
            raise

    def directory_for(
        self,
        parts: tuple[str, ...] | list[str] = (),
        *,
        create: bool = False,
        exclusive: bool = False,
        hold: bool = False,
    ) -> SecureDirectory:
        if self.component_dir is None:
            raise SecureStorageError("Storage has no component root")
        return self._walk(
            self.component_dir,
            tuple(parts),
            create=create,
            exclusive=exclusive,
            hold=hold,
        )

    def root_directory_for(
        self,
        parts: tuple[str, ...] | list[str],
        *,
        create: bool = False,
        exclusive: bool = False,
        hold: bool = False,
    ) -> SecureDirectory:
        return self._walk(
            self.root_dir,
            tuple(parts),
            create=create,
            exclusive=exclusive,
            hold=hold,
        )

    def ensure_directory(
        self,
        parent: SecureDirectory,
        name: str,
        *,
        exclusive: bool = False,
        delete_access: bool = False,
        hold: bool = False,
    ) -> SecureDirectory:
        validate_name(name)
        child = self._backend.open_directory(
            parent,
            name,
            create=True,
            exclusive=exclusive,
            delete_access=delete_access,
        )
        return self._register(child, parent.key + (name,)) if hold else child

    def open_directory(
        self, parent: SecureDirectory, name: str, *, hold: bool = False
    ) -> SecureDirectory:
        validate_name(name)
        child = self._backend.open_directory(parent, name, create=False)
        return self._register(child, parent.key + (name,)) if hold else child

    def list_names(self, directory: SecureDirectory) -> tuple[str, ...]:
        self._check_directory(directory)
        return self._backend.list_names(directory)

    def read_bytes(self, directory: SecureDirectory, name: str) -> bytes:
        validate_name(name)
        self._check_directory(directory)
        return self._backend.read_bytes(directory, name)

    def read_text(self, directory: SecureDirectory, name: str) -> str:
        return self.read_bytes(directory, name).decode("utf-8")

    def write_bytes_atomic(self, directory: SecureDirectory, name: str, data: bytes) -> None:
        validate_name(name)
        self._check_directory(directory)
        self._backend.write_bytes_atomic(directory, name, bytes(data))

    def write_text_atomic(self, directory: SecureDirectory, name: str, text: str) -> None:
        self.write_bytes_atomic(directory, name, text.encode("utf-8"))

    def append_text(self, directory: SecureDirectory, name: str, text: str) -> None:
        validate_name(name)
        self._check_directory(directory)
        self._backend.append_text(directory, name, text)

    def remove_file(self, directory: SecureDirectory, name: str) -> None:
        validate_name(name)
        self._check_directory(directory)
        self._backend.remove_file(directory, name)

    def fsync_directory(self, directory: SecureDirectory) -> None:
        self._check_directory(directory)
        self._backend.fsync_directory(directory)

    def acquire_lock(self, namespace: str, name: str):
        validate_name(namespace)
        validate_name(name)
        from secure_storage_locks import acquire_lock

        locks = self.ensure_directory(self.root_dir, ".locks")
        try:
            scope = self.ensure_directory(locks, namespace)
        except BaseException:
            locks.close()
            raise
        try:
            lock = acquire_lock(scope, f"{name}.lock")
        except BaseException:
            scope.close()
            locks.close()
            raise
        lock.parents = (scope, locks)
        return lock

    def validate_file(self, directory: SecureDirectory, name: str) -> None:
        validate_name(name)
        self._check_directory(directory)
        self._backend.validate_file(directory, name)

    def rename_directory(
        self,
        source_parent: SecureDirectory,
        source_name: str,
        destination_parent: SecureDirectory,
        destination_name: str,
        *,
        hold: bool = False,
    ) -> SecureDirectory:
        validate_name(source_name)
        validate_name(destination_name)
        key = source_parent.key + (source_name,)
        source = self._directories.get(key)
        cached = source is not None and not source.closed
        renamed = False
        if source is None or source.closed:
            source = self.open_directory(source_parent, source_name, hold=False)
            cached = False
        try:
            self._backend.rename_directory(source, destination_parent, destination_name)
            renamed = True
            self._backend.downgrade_directory(
                source, destination_parent, destination_name
            )
            if self._directories.get(key) is source:
                self._directories.pop(key, None)
            source.path = destination_parent.path / destination_name
            source.key = destination_parent.key + (destination_name,)
            source.parent = destination_parent
            return self._register(source, source.key) if hold else source
        except BaseException:
            if self._directories.get(key) is source and (renamed or source.closed):
                self._directories.pop(key, None)
            if not cached or renamed or source.closed:
                try:
                    source.close()
                except BaseException:
                    pass
            raise

    def remove_tree(self, parent: SecureDirectory, name: str) -> None:
        validate_name(name)
        prefix = parent.key + (name,)
        for key, directory in list(self._directories.items()):
            if key[: len(prefix)] == prefix:
                directory.close()
                self._directories.pop(key, None)
        self._backend.remove_tree(parent, name)

    def _check_directory(self, directory: SecureDirectory) -> None:
        if directory.closed:
            raise SecureStorageError("Storage directory handle is closed")

    def close(self) -> None:
        errors: list[BaseException] = []
        for directory in sorted(
            self._directories.values(), key=lambda item: len(item.key), reverse=True
        ):
            try:
                directory.close()
            except BaseException as exc:
                errors.append(exc)
        self._directories.clear()
        try:
            self._backend.close()
        except BaseException as exc:
            errors.append(exc)
        if errors:
            raise errors[0]

    def __enter__(self) -> "SecureStorage":
        return self

    def __exit__(self, _type: object, _value: object, _traceback: object) -> None:
        self.close()
def _backend_type() -> type:
    if os.name == "nt":
        from secure_storage_windows import WindowsBackend

        return WindowsBackend
    from secure_storage_posix import PosixBackend

    return PosixBackend
