"""Windows helpers for replacing one guarded directory's child file."""

from __future__ import annotations

from secure_storage import SecureDirectory, StorageMissingError
from secure_storage_windows_api import FILE_SHARE_READ, delete_handle


def open_verified_target(
    operations: object, directory: SecureDirectory, name: str
) -> object | None:
    try:
        return operations._open_file(
            directory,
            name,
            delete=False,
            share=FILE_SHARE_READ,
        )
    except StorageMissingError:
        return None


def remove_failed_handle(operations: object, handle: object) -> None:
    try:
        delete_handle(handle)
    finally:
        operations._close_raw_preserving(handle)


def close_detached(operations: object, native: object, auxiliary: tuple[object, ...]) -> None:
    first_error: BaseException | None = None
    for handle in (*auxiliary, native):
        try:
            operations._close(handle)
        except BaseException as exc:
            if first_error is None:
                first_error = exc
    if first_error is not None:
        raise first_error
