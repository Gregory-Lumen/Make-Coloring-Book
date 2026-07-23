import pytest

from character_library import CharacterLibrary, CharacterLibraryError
from project_store import ProjectStore, UnsafeProjectPathError
from web.app import create_app


def _make_link(link, target):
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")


@pytest.mark.parametrize(
    ("factory", "error_type"),
    [
        (CharacterLibrary, CharacterLibraryError),
        (ProjectStore, UnsafeProjectPathError),
    ],
)
def test_configured_storage_root_rejects_symlink(factory, error_type, tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    linked = tmp_path / "linked-root"
    _make_link(linked, target)

    with pytest.raises(error_type, match="symlink|junction|reparse"):
        factory(linked)


def test_existing_character_records_component_link_is_rejected(tmp_path):
    target = tmp_path / "characters-target"
    target.mkdir()
    root = tmp_path / "characters"
    root.mkdir()
    _make_link(root / "characters", target)

    with pytest.raises(CharacterLibraryError, match="symlink|junction|reparse"):
        CharacterLibrary(root)


def test_existing_project_component_link_is_rejected(tmp_path):
    target = tmp_path / "projects-target"
    target.mkdir()
    root = tmp_path / "projects"
    root.mkdir()
    _make_link(root / "projects", target)

    with pytest.raises(UnsafeProjectPathError, match="symlink|junction|reparse"):
        ProjectStore(root)


def test_app_creation_rejects_linked_character_root(tmp_path):
    target = tmp_path / "characters-target"
    target.mkdir()
    linked = tmp_path / "characters"
    _make_link(linked, target)

    with pytest.raises(CharacterLibraryError, match="symlink|junction|reparse"):
        create_app(linked, tmp_path / "projects")


def test_app_creation_rejects_linked_project_root(tmp_path):
    target = tmp_path / "projects-target"
    target.mkdir()
    linked = tmp_path / "projects"
    _make_link(linked, target)

    with pytest.raises(UnsafeProjectPathError, match="symlink|junction|reparse"):
        create_app(tmp_path / "characters", linked)
