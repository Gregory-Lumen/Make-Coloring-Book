"""Descriptor-relative POSIX storage operations."""

from __future__ import annotations

import errno
import os
import secrets
import stat

from secure_storage import (
    SecureDirectory,
    SecureStorageError,
    StorageMissingError,
    StorageNotDirectoryError,
    UnsafeStorageError,
)


class PosixOperations:
    supports_directory_rename = True

    def list_names(self, directory: SecureDirectory) -> tuple[str, ...]:
        self.owner.before_sensitive("list-directory")
        flags = os.O_RDONLY | os.O_DIRECTORY
        flags |= getattr(os, "O_CLOEXEC", 0)
        try:
            fd = os.open(".", flags, dir_fd=directory.native)
            try:
                with os.scandir(fd) as entries:
                    return tuple(entry.name for entry in entries)
            except BaseException:
                self._close_fd_preserving(fd)
                raise
            else:
                self.close_native(fd)
        except OSError as exc:
            raise _mapped(exc) from exc

    def read_bytes(self, directory: SecureDirectory, name: str) -> bytes:
        fd = self._open_file(directory, name, os.O_RDONLY)
        try:
            with os.fdopen(fd, "rb", closefd=True) as stream:
                return stream.read()
        except OSError as exc:
            raise _mapped(exc) from exc

    def validate_file(self, directory: SecureDirectory, name: str) -> None:
        fd = self._open_file(directory, name, os.O_RDONLY)
        os.close(fd)

    def _open_file(self, directory: SecureDirectory, name: str, access: int) -> int:
        self.owner.before_sensitive(f"open-file:{name}")
        flags = access | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
        try:
            fd = os.open(name, flags, dir_fd=directory.native)
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                os.close(fd)
                raise StorageNotDirectoryError("Storage entry is not a regular file")
            return fd
        except StorageNotDirectoryError:
            raise
        except OSError as exc:
            raise _mapped(exc) from exc

    def write_bytes_atomic(self, directory: SecureDirectory, name: str, data: bytes) -> None:
        self.owner.before_sensitive(f"write-file:{name}")
        temporary = f".{name}.{secrets.token_hex(16)}.tmp"
        fd = None
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            flags |= getattr(os, "O_CLOEXEC", 0)
            fd = os.open(temporary, flags, 0o600, dir_fd=directory.native)
            self.fsync_directory(directory)
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise SecureStorageError("Secure file write made no progress")
                view = view[written:]
            os.fsync(fd)
            os.close(fd)
            fd = None
            self.owner.before_sensitive(f"replace-file:{name}")
            os.replace(
                temporary,
                name,
                src_dir_fd=directory.native,
                dst_dir_fd=directory.native,
            )
            self.fsync_directory(directory)
        except Exception:
            if fd is not None:
                self._close_fd_preserving(fd)
            try:
                os.unlink(temporary, dir_fd=directory.native)
            except FileNotFoundError:
                pass
            except OSError as cleanup_error:
                raise SecureStorageError(
                    "Failed to clean secure temporary file"
                ) from cleanup_error
            try:
                self.fsync_directory(directory)
            except BaseException:
                raise
            raise

    def append_text(self, directory: SecureDirectory, name: str, text: str) -> None:
        self.owner.before_sensitive(f"append-file:{name}")
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_EXCL | os.O_NOFOLLOW
        flags |= getattr(os, "O_CLOEXEC", 0)
        try:
            fd = os.open(name, flags, 0o600, dir_fd=directory.native)
            self.fsync_directory(directory)
        except FileExistsError:
            try:
                fd = os.open(
                    name,
                    os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
                    dir_fd=directory.native,
                )
            except OSError as exc:
                raise _mapped(exc) from exc
        except OSError as exc:
            raise _mapped(exc) from exc
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise StorageNotDirectoryError("Storage entry is not a regular file")
            view = memoryview(text.encode("utf-8"))
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise SecureStorageError("Secure file append made no progress")
                view = view[written:]
            os.fsync(fd)
        except OSError as exc:
            raise _mapped(exc) from exc
        finally:
            self.close_native(fd)
        self.fsync_directory(directory)

    def rename_directory(
        self,
        source: SecureDirectory,
        destination_parent: SecureDirectory,
        destination_name: str,
    ) -> None:
        self.owner.before_sensitive(f"rename-directory:{destination_name}")
        source_parent = source.parent
        if source_parent is None:
            raise SecureStorageError("Directory rename lost its parent anchor")
        try:
            os.rename(
                source.path.name,
                destination_name,
                src_dir_fd=source_parent.native,
                dst_dir_fd=destination_parent.native,
            )
        except OSError as exc:
            raise _mapped(exc) from exc
        self._fsync_parents(source_parent, destination_parent)

    def _fsync_parents(
        self, source_parent: SecureDirectory, destination_parent: SecureDirectory
    ) -> None:
        self.fsync_directory(source_parent)
        if source_parent.native != destination_parent.native:
            self.fsync_directory(destination_parent)

    def downgrade_directory(
        self,
        source: SecureDirectory,
        destination_parent: SecureDirectory,
        destination_name: str,
    ) -> None:
        expected = os.fstat(source.native)
        old_native, old_auxiliary = source._detach_for_replacement()
        self._close_detached(old_native, old_auxiliary)
        replacement = None
        try:
            replacement = self._open_directory_handle(
                destination_parent,
                destination_name,
                destination_parent.path / destination_name,
                destination_parent.writable,
            )
            actual = os.fstat(replacement.native)
            if (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino):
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
        source.closed = False

    def remove_tree(self, parent: SecureDirectory, name: str) -> None:
        child = self.open_directory(parent, name, create=False)
        with child:
            self._remove_directory(child)
            try:
                os.rmdir(name, dir_fd=parent.native)
            except OSError as exc:
                raise _mapped(exc) from exc
        self.fsync_directory(parent)

    def remove_file(self, directory: SecureDirectory, name: str) -> None:
        self.owner.before_sensitive(f"unlink-file:{name}")
        try:
            os.unlink(name, dir_fd=directory.native)
        except OSError as exc:
            raise _mapped(exc) from exc
        self.fsync_directory(directory)

    def _remove_directory(self, directory: SecureDirectory) -> None:
        for name in self.list_names(directory):
            try:
                entry = os.stat(
                    name,
                    dir_fd=directory.native,
                    follow_symlinks=False,
                )
            except OSError as exc:
                raise _mapped(exc) from exc
            if not stat.S_ISDIR(entry.st_mode) or stat.S_ISLNK(entry.st_mode):
                self.owner.before_sensitive(f"unlink-file:{name}")
                try:
                    os.unlink(name, dir_fd=directory.native)
                except OSError as exc:
                    raise _mapped(exc) from exc
                continue
            child = self.open_directory(directory, name, create=False)
            with child:
                self._remove_directory(child)
            try:
                os.rmdir(name, dir_fd=directory.native)
            except OSError as exc:
                raise _mapped(exc) from exc

    @staticmethod
    def _verify_directory(fd: int) -> None:
        try:
            if not stat.S_ISDIR(os.fstat(fd).st_mode):
                raise StorageNotDirectoryError("Storage entry is not a directory")
        except OSError as exc:
            raise _mapped(exc) from exc

    @staticmethod
    def close_native(native: object) -> None:
        try:
            os.close(native)
        except OSError as exc:
            if exc.errno != errno.EBADF:
                raise SecureStorageError("Failed to close storage directory") from exc

    @staticmethod
    def fsync_directory(directory: SecureDirectory) -> None:
        try:
            os.fsync(directory.native)
        except OSError as exc:
            raise SecureStorageError("Failed to synchronize storage directory") from exc

    def _close_fd_preserving(self, fd: int) -> None:
        try:
            self.close_native(fd)
        except BaseException:
            pass

    def _close_detached(
        self, native: object, auxiliary: tuple[object, ...]
    ) -> None:
        first_error: BaseException | None = None
        for handle in (*auxiliary, native):
            try:
                self.close_native(handle)
            except BaseException as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error

    @classmethod
    def close_directory(cls, directory: SecureDirectory) -> None:
        if directory.native is not None:
            cls.close_native(directory.native)


def _mapped(exc: OSError) -> SecureStorageError:
    if exc.errno == errno.ELOOP:
        return UnsafeStorageError(
            "Storage path contains a symlink, junction, or reparse point"
        )
    if exc.errno in (errno.ENOENT, errno.ENOTDIR):
        return StorageMissingError("Required storage entry is missing")
    if exc.errno == errno.EEXIST:
        return StorageAlreadyExistsError("Storage entry already exists")
    if exc.errno == errno.EISDIR:
        return StorageNotDirectoryError("Storage entry is not a regular file")
    return SecureStorageError("Secure filesystem operation failed")
