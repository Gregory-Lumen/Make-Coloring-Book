import os
from pathlib import Path

import pytest

from character_library import CharacterLibrary
from contour import ContourResult
from project_store import ProjectStore, UnsafeProjectPathError
from secure_storage import SecureDirectory, UnsafeStorageError


class _FakeBackend:
    def __init__(self, *, replacement_error=None, replacement_identity=None):
        self.closed: list[object] = []
        self.replacement_error = replacement_error
        self.replacement_identity = replacement_identity

    def close_native(self, native: object) -> None:
        self.closed.append(native)


@pytest.mark.skipif(os.name != "nt", reason="Windows downgrade state")
def test_windows_downgrade_preserves_identity_error_and_closes_handles(monkeypatch):
    from secure_storage_windows import WindowsBackend

    backend = _FakeBackend()
    source = SecureDirectory(backend, 10, Path("source"), (), True)
    parent = SecureDirectory(backend, 11, Path("parent"), (), True)
    source._owned_parents.append(parent)
    source.identity = (1, 10, 0)
    replacement = SecureDirectory(backend, 12, Path("replacement"), (), True)
    replacement.identity = (1, 12, 0)
    backend.close_native = lambda native: backend.closed.append(native)
    instance = WindowsBackend.__new__(WindowsBackend)
    instance._close = backend.close_native
    instance.close_native = backend.close_native
    monkeypatch.setattr(
        instance,
        "_open_directory_handle",
        lambda *args, **kwargs: replacement,
    )

    with pytest.raises(UnsafeStorageError, match="identity"):
        instance.downgrade_directory(source, parent, "destination")

    assert source.closed
    assert source.native is None
    source.close()
    source.close()
    assert backend.closed.count(10) == 1
    assert backend.closed.count(12) == 1
    assert backend.closed.count(11) == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows downgrade state")
def test_windows_downgrade_reopen_error_keeps_original_and_closes_parent(monkeypatch):
    from secure_storage_windows import WindowsBackend

    backend = _FakeBackend()
    source = SecureDirectory(backend, 20, Path("source"), (), True)
    parent = SecureDirectory(backend, 21, Path("parent"), (), True)
    source._owned_parents.append(parent)
    source.identity = (1, 20, 0)
    instance = WindowsBackend.__new__(WindowsBackend)
    instance._close = backend.close_native
    instance.close_native = backend.close_native
    original = OSError("reopen failed")
    monkeypatch.setattr(
        instance,
        "_open_directory_handle",
        lambda *args, **kwargs: (_ for _ in ()).throw(original),
    )

    with pytest.raises(OSError, match="reopen failed"):
        instance.downgrade_directory(source, parent, "destination")

    assert source.closed
    assert source.native is None
    source.close()
    assert backend.closed == [20, 21]


def _native_handle_count() -> int:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        count = wintypes.DWORD()
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.GetProcessHandleCount.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.GetProcessHandleCount.restype = wintypes.BOOL
        if not kernel32.GetProcessHandleCount(
            kernel32.GetCurrentProcess(), ctypes.byref(count)
        ):
            raise OSError("GetProcessHandleCount failed")
        return int(count.value)
    descriptor_root = Path("/proc/self/fd")
    if descriptor_root.exists():
        return len(tuple(descriptor_root.iterdir()))
    pytest.skip("native handle count is unavailable")


@pytest.mark.skipif(os.name != "nt", reason="Windows native handle stress")
def test_many_records_and_generations_keep_handles_bounded(tmp_path):
    library = CharacterLibrary(tmp_path / "characters")
    store = ProjectStore(tmp_path / "projects")
    baseline = _native_handle_count()
    for index in range(30):
        library.create(f"Character {index}", "A reusable character")
        record = store.create("keychain", f"scene {index}")
        store.commit_generation(
            record.id,
            artwork=b"artwork",
            contour=ContourResult(
                10,
                10,
                "alpha",
                ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)),
                b"mask",
            ),
            pdf=b"pdf",
            preview_png=b"preview",
            preview_svg="<svg/>",
            resolved_characters=(),
        )
    for _ in range(10):
        library.list()
        store.list()
    assert _native_handle_count() <= baseline + 12
    library.close()
    store.close()
    assert _native_handle_count() <= baseline + 4


def test_nested_unsafe_generation_closes_partial_anchors(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "scene")
    store.close()
    outside = tmp_path / "outside"
    outside.mkdir()
    linked = (
        tmp_path
        / "projects"
        / "projects"
        / record.id
        / "generations"
        / "00000001"
    )
    try:
        linked.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")
    before = _native_handle_count()
    with pytest.raises(UnsafeProjectPathError):
        ProjectStore(tmp_path / "projects")
    assert _native_handle_count() <= before + 2
