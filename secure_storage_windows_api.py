"""Small ctypes declarations for Win32 and native NT handle APIs."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes


GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_APPEND_DATA = 0x00000004
DELETE = 0x00010000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
FILE_SHARE_DELETE = 0x00000004
FILE_SHARE_NONE = 0
CREATE_NEW = 1
OPEN_EXISTING = 3
OPEN_ALWAYS = 4
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_ATTRIBUTE_DIRECTORY = 0x00000010
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
FILE_INFO_BY_HANDLE_CLASS_RENAME = 3
FILE_INFO_BY_HANDLE_CLASS_DISPOSITION = 4
FILE_INFO_BY_HANDLE_CLASS_TAG = 9
FILE_INFORMATION_CLASS_RENAME = 10
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_ntdll = ctypes.WinDLL("ntdll")


class _TagInfo(ctypes.Structure):
    _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]


class _ByHandleInfo(ctypes.Structure):
    _fields_ = [
        ("FileAttributes", wintypes.DWORD),
        ("CreationTime", wintypes.FILETIME),
        ("LastAccessTime", wintypes.FILETIME),
        ("LastWriteTime", wintypes.FILETIME),
        ("VolumeSerialNumber", wintypes.DWORD),
        ("FileSizeHigh", wintypes.DWORD),
        ("FileSizeLow", wintypes.DWORD),
        ("NumberOfLinks", wintypes.DWORD),
        ("FileIndexHigh", wintypes.DWORD),
        ("FileIndexLow", wintypes.DWORD),
    ]


class _RenameInfo(ctypes.Structure):
    _fields_ = [
        ("ReplaceIfExists", ctypes.c_ubyte),
        ("RootDirectory", wintypes.HANDLE),
        ("FileNameLength", wintypes.DWORD),
        ("FileName", wintypes.WCHAR * 1),
    ]


class _DispositionInfo(ctypes.Structure):
    _fields_ = [("DeleteFile", wintypes.BOOL)]


class _IoStatusBlock(ctypes.Structure):
    _fields_ = [
        ("Status", ctypes.c_void_p),
        ("Information", ctypes.c_void_p),
    ]


_kernel32.CreateFileW.restype = wintypes.HANDLE
_kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CreateDirectoryW.restype = wintypes.BOOL
_kernel32.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, wintypes.LPVOID]
_kernel32.GetFileInformationByHandleEx.restype = wintypes.BOOL
_kernel32.GetFileInformationByHandleEx.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    wintypes.LPVOID,
    wintypes.DWORD,
]
_kernel32.GetFileInformationByHandle.restype = wintypes.BOOL
_kernel32.GetFileInformationByHandle.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_ByHandleInfo),
]
_kernel32.GetFileSizeEx.restype = wintypes.BOOL
_kernel32.GetFileSizeEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_longlong)]
_kernel32.ReadFile.restype = wintypes.BOOL
_kernel32.ReadFile.argtypes = [
    wintypes.HANDLE,
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPVOID,
]
_kernel32.WriteFile.restype = wintypes.BOOL
_kernel32.WriteFile.argtypes = [
    wintypes.HANDLE,
    wintypes.LPCVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPVOID,
]
_kernel32.FlushFileBuffers.restype = wintypes.BOOL
_kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
_kernel32.SetFileInformationByHandle.restype = wintypes.BOOL
_kernel32.SetFileInformationByHandle.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    wintypes.LPVOID,
    wintypes.DWORD,
]
_ntdll.NtSetInformationFile.restype = ctypes.c_long
_ntdll.NtSetInformationFile.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_IoStatusBlock),
    wintypes.LPVOID,
    wintypes.ULONG,
    ctypes.c_int,
]
_ntdll.RtlNtStatusToDosError.restype = wintypes.ULONG
_ntdll.RtlNtStatusToDosError.argtypes = [ctypes.c_long]


def open_handle(
    path: object,
    access: int,
    creation: int,
    *,
    directory: bool,
    share: int | None = None,
) -> object:
    if share is None:
        share = (
            FILE_SHARE_READ
            if directory
            else FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE
        )
    flags = FILE_FLAG_OPEN_REPARSE_POINT
    if directory:
        flags |= FILE_FLAG_BACKUP_SEMANTICS
    return _kernel32.CreateFileW(
        os.fspath(path),
        access,
        share,
        None,
        creation,
        flags,
        None,
    )


def create_directory(path: object) -> bool:
    return bool(_kernel32.CreateDirectoryW(os.fspath(path), None))


def close_handle(handle: object) -> None:
    if not _kernel32.CloseHandle(handle):
        raise OSError(ctypes.get_last_error(), "CloseHandle failed")


def tag_info(handle: object) -> tuple[int, int]:
    info = _TagInfo()
    if not _kernel32.GetFileInformationByHandleEx(
        handle, FILE_INFO_BY_HANDLE_CLASS_TAG, ctypes.byref(info), ctypes.sizeof(info)
    ):
        raise OSError(ctypes.get_last_error(), "GetFileInformationByHandleEx failed")
    return int(info.FileAttributes), int(info.ReparseTag)


def identity(handle: object) -> tuple[int, int, int]:
    info = _ByHandleInfo()
    if not _kernel32.GetFileInformationByHandle(handle, ctypes.byref(info)):
        raise OSError(ctypes.get_last_error(), "GetFileInformationByHandle failed")
    index = (int(info.FileIndexHigh) << 32) | int(info.FileIndexLow)
    return int(info.VolumeSerialNumber), index, int(info.FileAttributes)


def read_handle(handle: object) -> bytes:
    size = ctypes.c_longlong()
    if not _kernel32.GetFileSizeEx(handle, ctypes.byref(size)):
        raise OSError(ctypes.get_last_error(), "GetFileSizeEx failed")
    remaining = max(0, int(size.value))
    chunks: list[bytes] = []
    while remaining:
        amount = min(remaining, 1024 * 1024)
        buffer = ctypes.create_string_buffer(amount)
        transferred = wintypes.DWORD()
        if not _kernel32.ReadFile(
            handle, buffer, amount, ctypes.byref(transferred), None
        ):
            raise OSError(ctypes.get_last_error(), "ReadFile failed")
        if not transferred.value:
            break
        chunks.append(buffer.raw[: transferred.value])
        remaining -= transferred.value
    return b"".join(chunks)


def write_handle(handle: object, data: bytes) -> None:
    offset = 0
    while offset < len(data):
        chunk = data[offset : offset + 1024 * 1024]
        buffer = ctypes.create_string_buffer(chunk)
        transferred = wintypes.DWORD()
        if not _kernel32.WriteFile(
            handle, buffer, len(chunk), ctypes.byref(transferred), None
        ):
            raise OSError(ctypes.get_last_error(), "WriteFile failed")
        if not transferred.value:
            raise OSError("WriteFile made no progress")
        offset += transferred.value


def flush_handle(handle: object) -> None:
    if not _kernel32.FlushFileBuffers(handle):
        raise OSError(ctypes.get_last_error(), "FlushFileBuffers failed")


def rename_handle(
    handle: object, directory: object, name: str, replace: bool
) -> None:
    root = getattr(directory, "rename_native", None)
    if root is None:
        root = getattr(directory, "native", None)
    if root in (None, INVALID_HANDLE_VALUE):
        raise _win32_error(6, "Handle-relative rename")
    encoded = name.encode("utf-16-le")
    info = _RenameInfo()
    info.ReplaceIfExists = int(replace)
    info.RootDirectory = root
    info.FileNameLength = len(encoded)
    size = ctypes.sizeof(_RenameInfo) + len(encoded)
    buffer = (ctypes.c_ubyte * size)()
    ctypes.memmove(buffer, ctypes.byref(info), ctypes.sizeof(info))
    ctypes.memmove(
        ctypes.addressof(buffer) + _RenameInfo.FileName.offset,
        encoded,
        len(encoded),
    )
    status_block = _IoStatusBlock()
    status = _ntdll.NtSetInformationFile(
        handle,
        ctypes.byref(status_block),
        ctypes.byref(buffer),
        size,
        FILE_INFORMATION_CLASS_RENAME,
    )
    if status < 0:
        code = int(_ntdll.RtlNtStatusToDosError(status))
        raise _win32_error(code, "NtSetInformationFile rename")


def delete_handle(handle: object) -> None:
    info = _DispositionInfo(True)
    if not _kernel32.SetFileInformationByHandle(
        handle,
        FILE_INFO_BY_HANDLE_CLASS_DISPOSITION,
        ctypes.byref(info),
        ctypes.sizeof(info),
    ):
        raise OSError(ctypes.get_last_error(), "SetFileInformationByHandle delete failed")


def last_error() -> int:
    return ctypes.get_last_error()


def _win32_error(code: int, operation: str) -> OSError:
    return OSError(None, f"{operation} failed", None, int(code))
