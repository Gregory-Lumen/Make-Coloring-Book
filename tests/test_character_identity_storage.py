import json
from threading import Barrier, Thread

import pytest

import character_library as character_library_module
from character_library import CharacterLibrary, CharacterLibraryError


PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc````\x00\x00\x00\x05\x00\x01"
    b"\xa5\xf6E@\x00\x00\x00\x00IEND\xaeB`\x82"
)


def test_identity_update_preserves_portable_record_fields(tmp_path):
    with CharacterLibrary(tmp_path / "characters") as library:
        original = library.create("Dragon", "brief", source="imported")
        completed = library.complete_identity(
            original,
            reference=PNG,
            enriched_description="rich identity",
        )

        assert completed.id == original.id
        assert completed.slug == original.slug
        assert completed.name == original.name
        assert completed.description == original.description
        assert completed.source == original.source
        assert completed.created_at == original.created_at
        assert completed.is_complete


def test_identity_update_failure_leaves_prior_metadata_valid_and_retryable(
    tmp_path, monkeypatch
):
    with CharacterLibrary(tmp_path / "characters") as library:
        original = library.create("Dragon", "brief")

        def fail_metadata(*args, **kwargs):
            raise OSError("metadata publication failed")

        monkeypatch.setattr(character_library_module, "atomic_json", fail_metadata)
        with pytest.raises(CharacterLibraryError, match="Could not update character identity"):
            library.complete_identity(
                original,
                reference=PNG,
                enriched_description="rich identity",
            )

        current = library.get(original.id)
        assert current == original
        assert current.identity_status == "Missing reference"
        metadata = json.loads(
            (library.records_root / original.slug / "metadata.json").read_text()
        )
        assert metadata["reference_asset"] is None


def test_concurrent_identity_updates_leave_one_complete_record(tmp_path):
    root = tmp_path / "characters"
    with CharacterLibrary(root) as creator:
        record = creator.create("Dragon", "brief")
    libraries = [CharacterLibrary(root), CharacterLibrary(root)]
    barrier = Barrier(2)
    results = []
    errors = []

    def complete(library):
        try:
            barrier.wait()
            results.append(
                library.complete_identity(
                    record,
                    reference=PNG,
                    enriched_description="rich identity",
                )
            )
        except BaseException as exc:
            errors.append(exc)

    threads = [Thread(target=complete, args=(library,)) for library in libraries]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    try:
        assert results
        assert all(item.is_complete for item in results)
        assert all(isinstance(error, CharacterLibraryError) for error in errors)
        with CharacterLibrary(root) as reader:
            assert reader.get(record.id).is_complete
    finally:
        for library in libraries:
            library.close()
