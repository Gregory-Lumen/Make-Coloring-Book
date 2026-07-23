import ctypes
import os

import pytest

from character_library import CharacterLibrary, CharacterLibraryError
from secure_storage import SecureStorage


PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc````\x00\x00\x00\x05\x00\x01"
    b"\xa5\xf6E@\x00\x00\x00\x00IEND\xaeB`\x82"
)


@pytest.mark.skipif(os.name != "nt", reason="Windows atomic replacement regression")
def test_windows_atomic_failure_before_replace_preserves_existing_bytes(tmp_path):
    with SecureStorage(tmp_path / "root", "component") as storage:
        with storage.ensure_directory(storage.component_dir, "child") as child:
            storage.write_bytes_atomic(child, "metadata.json", b"old metadata")
            events: list[str] = []

            def fail_before_replace(operation: str) -> None:
                events.append(operation)
                if operation == "replace-file:metadata.json":
                    raise RuntimeError("injected replacement failure")

            storage.set_operation_hook(fail_before_replace)
            with pytest.raises(RuntimeError):
                storage.write_bytes_atomic(child, "metadata.json", b"new metadata")
            assert events[-1] == "replace-file:metadata.json"
            assert storage.read_bytes(child, "metadata.json") == b"old metadata"

            storage.set_operation_hook(None)
            storage.write_bytes_atomic(child, "metadata.json", b"new metadata")
            assert storage.read_bytes(child, "metadata.json") == b"new metadata"


@pytest.mark.skipif(os.name != "nt", reason="Windows identity metadata regression")
def test_windows_identity_failure_preserves_prior_metadata(tmp_path):
    with CharacterLibrary(tmp_path / "characters") as library:
        record = library.create("Dragon", "A friendly dragon")
        metadata = library.records_root / record.slug / "metadata.json"
        original = metadata.read_bytes()
        events: list[str] = []

        def fail_before_replace(operation: str) -> None:
            events.append(operation)
            if operation == "replace-file:metadata.json":
                raise RuntimeError("injected metadata replacement failure")

        library._storage.set_operation_hook(fail_before_replace)
        with pytest.raises(CharacterLibraryError):
            library.complete_identity(
                record,
                reference=PNG,
                enriched_description="rich identity",
            )

        assert events.count("replace-file:metadata.json") == 1
        assert metadata.read_bytes() == original
        assert library.get(record.id) == record


@pytest.mark.skipif(os.name != "nt", reason="Windows FILE_RENAME_INFO layout")
def test_windows_rename_info_layout_matches_pointer_size():
    from secure_storage_windows_api import _RenameInfo

    pointer_size = ctypes.sizeof(ctypes.c_void_p)
    wchar_size = ctypes.sizeof(ctypes.c_wchar)
    expected_filename_offset = (2 * pointer_size) + ctypes.sizeof(ctypes.c_uint32)
    expected_size = (
        (expected_filename_offset + wchar_size + pointer_size - 1) // pointer_size
    ) * pointer_size

    assert _RenameInfo.FileName.offset == expected_filename_offset
    assert ctypes.sizeof(_RenameInfo) == expected_size
    if pointer_size == 8:
        assert _RenameInfo.FileName.offset == 20
        assert ctypes.sizeof(_RenameInfo) == 24
    else:
        assert pointer_size == 4
        assert _RenameInfo.FileName.offset == 12
        assert ctypes.sizeof(_RenameInfo) == 16


@pytest.mark.skipif(os.name != "nt", reason="Windows FILE_RENAME_INFO buffer")
@pytest.mark.parametrize("name", ["x", "n" * 200])
def test_windows_rename_info_buffer_covers_short_and_long_names(monkeypatch, name):
    import secure_storage_windows_api as api

    captured: list[tuple[int, bytes]] = []

    class _FakeNtdll:
        def NtSetInformationFile(
            self, _handle, _status_block, info, size, _info_class
        ) -> int:
            captured.append((size, ctypes.string_at(info, size)))
            return 0

    class _Directory:
        native = 1

    monkeypatch.setattr(api, "_ntdll", _FakeNtdll())
    api.rename_handle(2, _Directory(), name, True)

    encoded = name.encode("utf-16-le")
    assert len(captured) == 1
    size, raw = captured[0]
    assert size == ctypes.sizeof(api._RenameInfo) + len(encoded)
    assert raw[api._RenameInfo.FileName.offset :][: len(encoded)] == encoded
    header = api._RenameInfo.from_buffer_copy(raw[: ctypes.sizeof(api._RenameInfo)])
    assert header.FileNameLength == len(encoded)
    assert raw[api._RenameInfo.FileName.offset + len(encoded) :] == b"\0" * (
        size - api._RenameInfo.FileName.offset - len(encoded)
    )
