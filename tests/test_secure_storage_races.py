import os
from pathlib import Path

import pytest

from character_library import CharacterImportError, CharacterLibrary, CharacterLibraryError
from contour import ContourResult
from project_store import ProjectStore, UnsafeProjectPathError
from secure_storage import SecureStorage, SecureStorageError, UnsafeStorageError


PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc````\x00\x00\x00\x05\x00\x01"
    b"\xa5\xf6E@\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _dir_link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")


def _file_link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")


def _contour() -> ContourResult:
    return ContourResult(
        10, 10, "alpha", ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)), b"mask"
    )


def test_project_asset_read_rejects_swap_after_validation(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    store.commit_generation(
        record.id,
        artwork=b"inside",
        contour=_contour(),
        pdf=b"pdf",
        preview_png=b"preview",
        preview_svg="<svg/>",
        resolved_characters=(),
    )
    asset = (
        store.projects_root / record.id / "generations" / "00000001" / "artwork.png"
    )
    outside = tmp_path / "outside-artwork"
    outside.write_bytes(b"outside")
    calls = 0

    def swap_after_validation(operation: str) -> None:
        nonlocal calls
        if operation == "open-file:artwork.png":
            calls += 1
            if calls == 2:
                asset.unlink()
                _file_link(asset, outside)

    store._storage.secure.set_operation_hook(swap_after_validation)
    with pytest.raises(UnsafeProjectPathError):
        store.asset_bytes(record.id, "artwork")
    assert outside.read_bytes() == b"outside"


def test_project_generation_rejects_staging_link_injection(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    outside = tmp_path / "outside-generation"
    outside.mkdir()
    (outside / "sentinel").write_bytes(b"unchanged")
    fired = False

    def inject_staging_link(operation: str) -> None:
        nonlocal fired
        if operation.startswith("create-directory:.staging-") and not fired:
            fired = True
            name = operation.split(":", 1)[1]
            _dir_link(
                store.projects_root / record.id / "generations" / name,
                outside,
            )

    store._storage.secure.set_operation_hook(inject_staging_link)
    with pytest.raises(SecureStorageError):
        store.commit_generation(
            record.id,
            artwork=b"artwork",
            contour=_contour(),
            pdf=b"pdf",
            preview_png=b"preview",
            preview_svg="<svg/>",
            resolved_characters=(),
        )
    assert (outside / "sentinel").read_bytes() == b"unchanged"


def test_character_write_rejects_staging_link_injection(tmp_path):
    library = CharacterLibrary(tmp_path / "characters")
    outside = tmp_path / "outside-character"
    outside.mkdir()
    (outside / "sentinel").write_bytes(b"unchanged")
    fired = False

    def inject_staging_link(operation: str) -> None:
        nonlocal fired
        if operation.startswith("create-directory:dragon-") and not fired:
            fired = True
            name = operation.split(":", 1)[1]
            _dir_link(library.root / ".staging" / name, outside)

    library._storage.set_operation_hook(inject_staging_link)
    with pytest.raises(SecureStorageError):
        library.create("Dragon", "Friendly dragon")
    assert not list(library.records_root.iterdir())
    assert (outside / "sentinel").read_bytes() == b"unchanged"


def test_character_import_and_reference_reads_reject_swaps(tmp_path):
    library = CharacterLibrary(tmp_path / "characters")
    refs = tmp_path / "output" / "refs"
    refs.mkdir(parents=True)
    source = refs / "Dragon.png"
    source.write_bytes(PNG)
    outside = tmp_path / "outside-reference"
    outside.write_bytes(b"outside")
    fired = False

    def swap_import_source(operation: str) -> None:
        nonlocal fired
        if operation == "open-file:Dragon.png" and not fired:
            fired = True
            source.unlink()
            _file_link(source, outside)

    library._storage.set_operation_hook(swap_import_source)
    with pytest.raises(CharacterImportError):
        library.import_existing(tmp_path / "output", description="Dragon")
    assert library.list() == []
    assert outside.read_bytes() == b"outside"

    source.unlink()
    source.write_bytes(PNG)
    library._storage.set_operation_hook(None)
    record = library.create("Dragon", "Friendly dragon", reference_path=source)
    fired = False

    def swap_stored_reference(operation: str) -> None:
        nonlocal fired
        if operation == "open-file:reference.png":
            fired += 1
            if fired == 1:
                stored = library.records_root / record.slug / "reference.png"
                stored.unlink()
                _file_link(stored, outside)

    library._storage.set_operation_hook(swap_stored_reference)
    with pytest.raises(CharacterLibraryError):
        library.reference_bytes(record)
    assert outside.read_bytes() == b"outside"


@pytest.mark.parametrize("factory", [ProjectStore, CharacterLibrary])
@pytest.mark.parametrize("attribute", ["root", "component"])
def test_root_and_component_replacement_cannot_redirect_live_store(
    factory, attribute, tmp_path
):
    store = factory(tmp_path / "storage")
    component = store.projects_root if factory is ProjectStore else store.records_root
    watched = store.root if attribute == "root" else component
    outside = tmp_path / "outside"
    outside.mkdir()
    moved = watched.with_name(watched.name + "-real")
    try:
        watched.rename(moved)
    except PermissionError:
        return
    try:
        _dir_link(watched, outside)
        if factory is ProjectStore:
            assert store.list() == []
        else:
            assert store.list() == []
    finally:
        watched.unlink()
        moved.rename(watched)


@pytest.mark.skipif(os.name != "nt", reason="Windows share-mode attack")
def test_windows_no_write_delete_guard_allows_child_file_io(tmp_path):
    with SecureStorage(tmp_path / "root", "component") as storage:
        with storage.ensure_directory(storage.component_dir, "child") as child:
            storage.write_text_atomic(child, "file.txt", "inside")
            assert storage.read_text(child, "file.txt") == "inside"


@pytest.mark.skipif(os.name == "nt", reason="POSIX descriptor enumeration")
def test_posix_list_names_reopens_dot_for_each_enumeration(tmp_path):
    with SecureStorage(tmp_path / "root", "component") as storage:
        with storage.ensure_directory(storage.component_dir, "child"):
            pass
        expected = ("child",)
        for _ in range(100):
            assert storage.list_names(storage.component_dir) == expected
