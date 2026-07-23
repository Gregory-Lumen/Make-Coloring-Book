"""Windows child-file and scoped-directory operations."""

from __future__ import annotations

import os
import secrets

from secure_storage import (
    SecureDirectory,
    SecureStorageError,
    StorageAlreadyExistsError,
    StorageMissingError,
    StorageNotDirectoryError,
    UnsafeStorageError,
)
from secure_storage_windows_api import (
    CREATE_NEW,
    DELETE,
    FILE_APPEND_DATA,
    FILE_ATTRIBUTE_DIRECTORY,
    FILE_ATTRIBUTE_REPARSE_POINT,
    GENERIC_READ,
    GENERIC_WRITE,
    INVALID_HANDLE_VALUE,
    OPEN_EXISTING,
    close_handle,
    delete_handle,
    flush_handle,
    last_error,
    open_handle,
    rename_handle,
    tag_info,
    write_handle,
)
from secure_storage_windows_atomic import (
    close_detached,
    open_verified_target,
    remove_failed_handle,
)


class WindowsOperations:
    supports_directory_rename = False

    def list_names(self, directory: SecureDirectory) -> tuple[str, ...]:
        self.owner.before_sensitive("list-directory")
        try:
            with os.scandir(directory.path) as entries:
                return tuple(entry.name for entry in entries)
        except OSError as exc:
            raise SecureStorageError("Secure directory enumeration failed") from exc

    def read_bytes(self, directory: SecureDirectory, name: str) -> bytes:
        handle = self._open_file(directory, name, delete=False)
        try:
            return self._read_handle(handle)
        except OSError as exc:
            raise SecureStorageError("Secure file read failed") from exc
        finally:
            self._close_raw_preserving(handle)

    def validate_file(self, directory: SecureDirectory, name: str) -> None:
        handle = self._open_file(directory, name, delete=False)
        self._close(handle)

    def remove_file(self, directory: SecureDirectory, name: str) -> None:
        handle = self._open_file(directory, name, delete=True)
        try:
            delete_handle(handle)
        except BaseException:
            self._close_raw_preserving(handle)
            raise
        self._close(handle)

    def _open_file(
        self,
        directory: SecureDirectory,
        name: str,
        *,
        delete: bool,
        share: int | None = None,
    ) -> object:
        self.owner.before_sensitive(f"open-file:{name}")
        handle = open_handle(
            directory.path / name,
            GENERIC_READ | (DELETE if delete else 0),
            OPEN_EXISTING,
            directory=False,
            share=share,
        )
        if handle in (None, INVALID_HANDLE_VALUE):
            raise _mapped(last_error())
        try:
            self._verify_file(handle)
            return handle
        except BaseException:
            self._close_raw_preserving(handle)
            raise

    def write_bytes_atomic(self, directory: SecureDirectory, name: str, data: bytes) -> None:
        self.owner.before_sensitive(f"write-file:{name}")
        temporary = f".{name}.{secrets.token_hex(16)}.tmp"
        handle = open_handle(
            directory.path / temporary,
            GENERIC_WRITE | DELETE,
            CREATE_NEW,
            directory=False,
        )
        if handle in (None, INVALID_HANDLE_VALUE):
            raise _mapped(last_error())
        renamed = False
        target_handle = None
        try:
            self._verify_file(handle)
            write_handle(handle, data)
            flush_handle(handle)
            target_handle = open_verified_target(self, directory, name)
            if target_handle is not None:
                self._close(target_handle)
                target_handle = None
            self.owner.before_sensitive(f"replace-file:{name}")
            rename_handle(handle, directory, name, True)
            renamed = True
            self._close(handle)
        except BaseException as exc:
            if target_handle is not None:
                self._close_raw_preserving(target_handle)
            if renamed:
                self._close_raw_preserving(handle)
            else:
                remove_failed_handle(self, handle)
            if isinstance(exc, SecureStorageError):
                raise
            if isinstance(exc, OSError):
                raise _mapped(_error_code(exc)) from exc
            raise

    def append_text(self, directory: SecureDirectory, name: str, text: str) -> None:
        self.owner.before_sensitive(f"append-file:{name}")
        handle = open_handle(
            directory.path / name,
            FILE_APPEND_DATA,
            OPEN_EXISTING,
            directory=False,
        )
        if handle in (None, INVALID_HANDLE_VALUE):
            if last_error() != 2:
                raise _mapped(last_error())
            handle = open_handle(
                directory.path / name,
                FILE_APPEND_DATA,
                CREATE_NEW,
                directory=False,
            )
        if handle in (None, INVALID_HANDLE_VALUE):
            raise _mapped(last_error())
        try:
            self._verify_file(handle)
            write_handle(handle, text.encode("utf-8"))
            flush_handle(handle)
        except BaseException as exc:
            self._close_raw_preserving(handle)
            if isinstance(exc, OSError):
                raise SecureStorageError("Secure file append failed") from exc
            raise
        self._close(handle)

    def _verify_file(self, handle: object) -> None:
        attributes, tag = tag_info(handle)
        if attributes & FILE_ATTRIBUTE_REPARSE_POINT or tag:
            raise UnsafeStorageError(
                "Storage file contains a symlink, junction, or reparse point"
            )
        if attributes & FILE_ATTRIBUTE_DIRECTORY:
            raise StorageNotDirectoryError("Storage entry is not a regular file")

    def rename_directory(
        self,
        source: SecureDirectory,
        destination_parent: SecureDirectory,
        destination_name: str,
    ) -> None:
        if source.parent is None:
            raise SecureStorageError("Directory rename lost its parent anchor")
        self.owner.before_sensitive(f"rename-directory:{destination_name}")
        try:
            rename_handle(source.native, destination_parent, destination_name, False)
        except OSError as exc:
            raise SecureStorageError("Secure directory rename failed") from exc

    def downgrade_directory(
        self,
        source: SecureDirectory,
        destination_parent: SecureDirectory,
        destination_name: str,
    ) -> None:
        expected = source.identity
        old_native, old_auxiliary = source._detach_for_replacement()
        close_detached(self, old_native, old_auxiliary)
        replacement = None
        try:
            replacement = self._open_directory_handle(
                destination_parent,
                destination_name,
                destination_parent.path / destination_name,
            )
            if replacement.identity != expected:
                raise UnsafeStorageError("Committed directory identity changed")
        except BaseException:
            if replacement is not None:
                try:
                    replacement.close()
                except BaseException:
                    pass
            raise
        new_native, new_auxiliary = replacement._take_for_replacement()
        source.native = new_native
        source._auxiliary_natives.extend(new_auxiliary)
        source.identity = replacement.identity
        source.closed = False

    def remove_tree(self, parent: SecureDirectory, name: str) -> None:
        child = self.open_directory(parent, name, create=False, delete_access=True)
        try:
            with child:
                self._remove_directory(child)
                delete_handle(child.native)
        except OSError as exc:
            raise SecureStorageError("Secure directory cleanup failed") from exc

    def _remove_directory(self, directory: SecureDirectory) -> None:
        for name in self.list_names(directory):
            try:
                child = self.open_directory(
                    directory, name, create=False, delete_access=True
                )
            except StorageNotDirectoryError:
                handle = self._open_file(directory, name, delete=True)
                try:
                    delete_handle(handle)
                except BaseException:
                    self._close_raw_preserving(handle)
                    raise
                self._close(handle)
                continue
            try:
                with child:
                    self._remove_directory(child)
                    delete_handle(child.native)
            except OSError as exc:
                raise SecureStorageError("Secure directory cleanup failed") from exc

    def close_directory(self, directory: SecureDirectory) -> None:
        if directory.native is not None:
            self.close_native(directory.native)

    def close_native(self, handle: object) -> None:
        try:
            close_handle(handle)
        except OSError as exc:
            raise SecureStorageError("Failed to close storage handle") from exc

    @staticmethod
    def fsync_directory(_directory: SecureDirectory) -> None:
        return

    _close = close_native

    def _close_raw_preserving(self, handle: object) -> None:
        try:
            self._close(handle)
        except OSError:
            pass

    def _read_handle(self, handle: object) -> bytes:
        from secure_storage_windows_api import read_handle

        return read_handle(handle)

    def close(self) -> None:
        errors: list[BaseException] = []
        for directory in reversed(self._anchors):
            if not directory.closed:
                try:
                    directory.close()
                except BaseException as exc:
                    errors.append(exc)
        self._anchors.clear()
        if errors:
            raise errors[0]


def _mapped(code: int) -> SecureStorageError:
    if code in (2, 3, 267):
        return StorageMissingError("Required storage entry is missing")
    if code in (80, 183):
        return StorageAlreadyExistsError("Storage entry already exists")
    if code in (1920, 4393):
        return UnsafeStorageError(
            "Storage path contains a symlink, junction, or reparse point"
        )
    return SecureStorageError("Secure filesystem operation failed")


def _error_code(error: OSError) -> int:
    return int(getattr(error, "winerror", None) or error.errno or 0)
