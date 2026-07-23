import json
import os
import threading

import pytest

from character_library import CharacterLibrary
from project_store import ProjectStore, ProjectStoreError
from secure_storage_test_helpers import _commit
from storage_ownership import OWNER_FILENAME


def test_concurrent_project_loser_cannot_delete_winner(tmp_path):
    first = ProjectStore(tmp_path / "projects")
    record = first.create("keychain", "a meadow")
    stores = [ProjectStore(tmp_path / "projects") for _ in range(2)]
    candidate = stores[0].get(record.id)
    barrier = threading.Barrier(2)
    successes: list[bytes] = []
    errors: list[BaseException] = []

    def run(store: ProjectStore, artwork: bytes) -> None:
        try:
            barrier.wait()
            _commit(store, record.id, artwork, candidate=candidate)
            successes.append(artwork)
        except BaseException as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=run, args=(stores[0], b"one")),
        threading.Thread(target=run, args=(stores[1], b"two")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(successes) == 1
    assert errors and all(isinstance(error, ProjectStoreError) for error in errors)
    winner = first.get(record.id)
    assert winner.generation == 1
    assert first.asset_bytes(record.id, "artwork") == successes[0]


def test_concurrent_character_loser_cannot_delete_winner(tmp_path):
    first = CharacterLibrary(tmp_path / "characters")
    libraries = [CharacterLibrary(tmp_path / "characters") for _ in range(2)]
    barrier = threading.Barrier(2)
    successes = []
    errors: list[BaseException] = []

    def run(library: CharacterLibrary, description: str) -> None:
        try:
            barrier.wait()
            successes.append(library.create("Dragon", description))
        except BaseException as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=run, args=(libraries[0], "one")),
        threading.Thread(target=run, args=(libraries[1], "two")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(successes) == 1
    assert errors
    assert first.get("dragon").description == successes[0].description


def test_character_lock_keys_are_unique_for_reserved_and_prefix_slugs(tmp_path):
    slugs = (
        "library",
        "library-card",
        "library-cardboard",
        "in-progress",
        "staging",
        "locks",
        "character-slug",
    )
    with CharacterLibrary(tmp_path / "characters") as library:
        paths = []
        with library._character_creation_lock() as lock:
            paths.append(lock.parents[0].path / "character-create.lock")
        for slug in slugs:
            with library._character_lock(slug) as lock:
                paths.append(lock.parents[0].path / f"character-slug-{slug}.lock")

    assert len(paths) == len(set(paths))


@pytest.mark.skipif(os.name != "nt", reason="Windows lock namespace regression")
def test_windows_library_character_creation_is_timeout_safe(tmp_path):
    result = []
    errors = []

    def create_library_character():
        try:
            with CharacterLibrary(tmp_path / "characters") as library:
                result.append(library.create("Library", "A shared library character"))
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=create_library_character, daemon=True)
    thread.start()
    thread.join(timeout=10)

    assert not thread.is_alive()
    assert not errors
    assert result and result[0].slug == "library"


def test_character_recovery_removes_stale_in_progress_slug(tmp_path):
    library = CharacterLibrary(tmp_path / "characters")
    record_dir = library.records_root / "dragon"
    marker = record_dir / ".in-progress"
    marker.mkdir(parents=True)
    (marker / OWNER_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "owner": "0" * 32,
                "kind": "character",
                "target": "dragon",
            }
        ),
        encoding="utf-8",
    )

    assert library.list() == []
    assert not record_dir.exists()


def test_character_recovery_removes_in_progress_record_after_asset_write(tmp_path):
    library = CharacterLibrary(tmp_path / "characters")
    record_dir = library.records_root / "dragon"
    marker = record_dir / ".in-progress"
    marker.mkdir(parents=True)
    (record_dir / "reference.png").write_bytes(b"partial")
    (marker / OWNER_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "owner": "2" * 32,
                "kind": "character",
                "target": "dragon",
            }
        ),
        encoding="utf-8",
    )

    assert library.list() == []
    assert not record_dir.exists()
