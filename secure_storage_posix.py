"""POSIX backend for :mod:`secure_storage` using directory file descriptors."""

from __future__ import annotations

import os
from pathlib import Path

from secure_storage import (
    SecureDirectory,
    StorageAlreadyExistsError,
    StorageUnsupportedError,
)
from secure_storage_posix_ops import PosixOperations, _mapped


class PosixBackend(PosixOperations):
    """Confine every operation to an opened directory descriptor."""

    supports_directory_rename = True

    def __init__(self, owner: object, root: Path, *, create: bool, writable: bool) -> None:
        self.owner = owner
        self._anchors: list[SecureDirectory] = []
        self._require_primitives()
        try:
            self.root_directory = self._anchor(root, create=create, writable=writable)
        except BaseException:
            try:
                self.close()
            except BaseException:
                pass
            raise

    @staticmethod
    def _require_primitives() -> None:
        required = ("O_NOFOLLOW", "O_DIRECTORY")
        if any(not hasattr(os, item) for item in required):
            raise StorageUnsupportedError("POSIX no-follow directory APIs are unavailable")
        required_functions = (
            os.open,
            os.mkdir,
            os.rename,
            os.replace,
            os.unlink,
            os.rmdir,
            os.stat,
        )
        if any(function not in os.supports_dir_fd for function in required_functions):
            raise StorageUnsupportedError("POSIX directory-relative APIs are unavailable")

    def _anchor(self, path: Path, *, create: bool, writable: bool) -> SecureDirectory:
        absolute = Path(os.path.abspath(os.fspath(path)))
        current = Path(absolute.anchor)
        components = absolute.parts[1:]
        if not components:
            directory = self._open_anchor(current, (), writable)
            self._anchors.append(directory)
            return directory
        for component in components:
            next_path = current / component
            parent = self._anchors[-1] if self._anchors else None
            if parent is None:
                current_directory = self._open_anchor(current, (), writable)
                self._anchors.append(current_directory)
                parent = current_directory
            try:
                if create:
                    os.mkdir(component, dir_fd=parent.native)
                    self.fsync_directory(parent)
            except FileExistsError:
                pass
            except OSError as exc:
                raise _mapped(exc) from exc
            directory = self._open_directory_handle(parent, component, next_path, writable)
            self._anchors.append(directory)
            current = next_path
        return self._anchors[-1]

    def _open_anchor(
        self, path: Path, key: tuple[str, ...], writable: bool
    ) -> SecureDirectory:
        try:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            flags |= getattr(os, "O_CLOEXEC", 0)
            fd = os.open(os.fspath(path), flags)
        except OSError as exc:
            raise _mapped(exc) from exc
        directory = SecureDirectory(self, fd, path, key, writable)
        directory.parent = None
        try:
            self._verify_directory(fd)
        except BaseException:
            os.close(fd)
            raise
        return directory

    def _open_directory_handle(
        self,
        parent: SecureDirectory,
        name: str,
        path: Path,
        writable: bool,
    ) -> SecureDirectory:
        self.owner.before_sensitive(f"open-directory:{name}")
        try:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            flags |= getattr(os, "O_CLOEXEC", 0)
            fd = os.open(name, flags, dir_fd=parent.native)
        except OSError as exc:
            raise _mapped(exc) from exc
        try:
            self._verify_directory(fd)
        except Exception:
            os.close(fd)
            raise
        directory = SecureDirectory(self, fd, path, (), parent.writable)
        directory.parent = parent
        return directory

    def open_directory(
        self,
        parent: SecureDirectory,
        name: str,
        *,
        create: bool,
        exclusive: bool = False,
        delete_access: bool = False,
    ) -> SecureDirectory:
        if create:
            self.owner.before_sensitive(f"create-directory:{name}")
            try:
                os.mkdir(name, dir_fd=parent.native)
                self.fsync_directory(parent)
            except FileExistsError as exc:
                if exclusive:
                    raise StorageAlreadyExistsError("Storage directory already exists") from exc
            except OSError as exc:
                raise _mapped(exc) from exc
        return self._open_directory_handle(parent, name, parent.path / name, parent.writable)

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
