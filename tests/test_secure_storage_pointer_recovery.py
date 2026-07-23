import json
from pathlib import Path

import pytest

from project_store import ProjectStore, UnsafeProjectPathError
from secure_storage_test_helpers import _commit
from storage_ownership import OWNER_FILENAME


def _append(pointer: Path, payload: object, *, newline: bool = True) -> None:
    with pointer.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, separators=(",", ":")))
        if newline:
            stream.write("\n")


def test_pointer_reader_skips_torn_invalid_and_unreadable_suffixes(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    _commit(store, record.id, b"first")
    pointer = store.projects_root / record.id / "active.json"
    valid = {
        "schema_version": 2,
        "id": record.id,
        "generation": 99,
        "directory": "generations/00000099",
    }

    _append(pointer, {"schema_version": 2, "id": record.id})
    assert store.get(record.id).generation == 1
    _append(pointer, valid)
    assert store.get(record.id).generation == 1
    _append(pointer, valid, newline=False)
    assert store.get(record.id).generation == 1

    corrupt = store.projects_root / record.id / "generations" / "00000099"
    corrupt.mkdir()
    (corrupt / "state.json").write_text("{", encoding="utf-8")
    _append(pointer, valid)
    assert store.get(record.id).generation == 1


def test_pointer_reader_handles_invalid_utf8_before_and_after_valid_records(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    _commit(store, record.id, b"first")
    pointer = store.projects_root / record.id / "active.json"
    valid_records = pointer.read_bytes()

    pointer.write_bytes(b"\xff\xfe\n" + valid_records + b"\x80\n")
    assert store.get(record.id).generation == 1

    pointer.write_bytes(b"\xff\xfe\n" + valid_records + b"\x80")
    assert store.get(record.id).generation == 1


def test_multiple_complete_pointer_records_choose_newest_readable_generation(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    _commit(store, record.id, b"first")
    _commit(store, record.id, b"second")

    current = store.get(record.id)
    assert current.generation == 2
    assert store.asset_bytes(record.id, "artwork") == b"second"


def test_project_recovery_removes_owned_unreferenced_generation(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    generations = store.projects_root / record.id / "generations"
    staging = generations / (".staging-" + "0" * 32)
    staging.mkdir()
    (staging / OWNER_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "owner": "0" * 32,
                "kind": "generation",
                "target": f"{record.id}:00000001",
            }
        ),
        encoding="utf-8",
    )

    assert store.get(record.id) == record
    assert not staging.exists()
    assert (generations / "00000000").exists()


def test_project_recovery_preserves_active_owned_generation(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    generation = (
        store.projects_root / record.id / "generations" / "00000000"
    )
    (generation / OWNER_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "owner": "1" * 32,
                "kind": "generation",
                "target": f"{record.id}:00000000",
            }
        ),
        encoding="utf-8",
    )

    assert store.get(record.id) == record
    assert generation.exists()
    assert not (generation / OWNER_FILENAME).exists()


def test_project_recovery_preserves_all_readable_pointer_generations(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    _commit(store, record.id, b"newest")
    generations = store.projects_root / record.id / "generations"
    for name, owner in (("00000000", "a" * 32), ("00000001", "b" * 32)):
        (generations / name / OWNER_FILENAME).write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "owner": owner,
                    "kind": "generation",
                    "target": f"{record.id}:{name}",
                }
            ),
            encoding="utf-8",
        )

    assert store.get(record.id).generation == 1
    assert (generations / "00000000").exists()
    assert (generations / "00000001").exists()

    (generations / "00000001" / "state.json").write_text("{", encoding="utf-8")
    assert store.get(record.id).generation == 0
    assert (generations / "00000000").exists()


def test_project_recovery_aborts_on_unsafe_pointer_generation(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    _commit(store, record.id, b"newest")
    pointer = store.projects_root / record.id / "active.json"
    older_pointer = pointer.read_text(encoding="utf-8").splitlines()[0]
    generations = store.projects_root / record.id / "generations"
    older = generations / "00000000"
    newer = generations / "00000001"
    (older / OWNER_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "owner": "c" * 32,
                "kind": "generation",
                "target": f"{record.id}:00000000",
            }
        ),
        encoding="utf-8",
    )
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "artwork.png").write_bytes(b"unsafe")
    (newer / "artwork.png").unlink()
    try:
        (newer / "artwork.png").symlink_to(outside / "artwork.png")
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")

    with pytest.raises(UnsafeProjectPathError):
        store.get(record.id)

    assert older.exists()
    assert newer.exists()
    assert (older / "state.json").exists()

    pointer.write_text(older_pointer + "\n", encoding="utf-8")
    assert store.get(record.id).generation == 0
    assert newer.exists()


def test_project_recovery_removes_unreferenced_owned_generation(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    generations = store.projects_root / record.id / "generations"
    abandoned = generations / "00000001"
    abandoned.mkdir()
    (abandoned / OWNER_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "owner": "9" * 32,
                "kind": "generation",
                "target": f"{record.id}:00000001",
            }
        ),
        encoding="utf-8",
    )

    assert store.get(record.id).generation == 0
    assert not abandoned.exists()


def test_project_recovery_clears_project_owner_after_publication(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    project = store.projects_root / record.id
    (project / OWNER_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "owner": "3" * 32,
                "kind": "project",
                "target": record.id,
            }
        ),
        encoding="utf-8",
    )

    assert store.get(record.id) == record
    assert not (project / OWNER_FILENAME).exists()


def test_initial_generation_owner_is_cleared_and_recovery_preserves_generation(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    generations = store.projects_root / record.id / "generations"
    initial = generations / "00000000"
    assert not (initial / OWNER_FILENAME).exists()

    staging = generations / (".staging-" + "4" * 32)
    staging.mkdir()
    (staging / OWNER_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "owner": "4" * 32,
                "kind": "generation",
                "target": f"{record.id}:00000001",
            }
        ),
        encoding="utf-8",
    )

    assert store.get(record.id) == record
    assert initial.exists()
    assert not staging.exists()


def test_project_recovery_ignores_mismatched_numeric_target(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    _commit(store, record.id, b"first")
    fallback = store.projects_root / record.id / "generations" / "00000000"
    (fallback / OWNER_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "owner": "5" * 32,
                "kind": "generation",
                "target": f"{record.id}:00000001",
            }
        ),
        encoding="utf-8",
    )

    assert store.get(record.id).generation == 1
    assert fallback.exists()


def test_project_recovery_ignores_mismatched_staging_target(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    _commit(store, record.id, b"first")
    generations = store.projects_root / record.id / "generations"
    staging = generations / (".staging-" + "6" * 32)
    staging.mkdir()
    (staging / OWNER_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "owner": "6" * 32,
                "kind": "generation",
                "target": f"other-project:00000000",
            }
        ),
        encoding="utf-8",
    )

    assert store.get(record.id).generation == 1
    assert (generations / "00000000").exists()
    assert staging.exists()


def test_project_recovery_requires_matching_staging_owner_token(tmp_path):
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    _commit(store, record.id, b"first")
    generations = store.projects_root / record.id / "generations"
    fallback = generations / "00000000"
    (fallback / OWNER_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "owner": "8" * 32,
                "kind": "generation",
                "target": f"{record.id}:00000000",
            }
        ),
        encoding="utf-8",
    )
    staging = generations / (".staging-" + "7" * 32)
    staging.mkdir()
    (staging / OWNER_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "owner": "7" * 32,
                "kind": "generation",
                "target": f"{record.id}:00000000",
            }
        ),
        encoding="utf-8",
    )

    assert store.get(record.id).generation == 1
    assert fallback.exists()
    assert staging.exists()

