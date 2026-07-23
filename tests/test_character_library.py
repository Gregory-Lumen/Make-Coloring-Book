import json

import pytest

import character_library as character_library_module
from character_library import (
    CharacterAlreadyExistsError,
    CharacterImportError,
    CharacterLibraryError,
    CharacterLibrary,
    MalformedCharacterMetadataError,
)


PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc````\x00\x00\x00\x05\x00\x01"
    b"\xa5\xf6E@\x00\x00\x00\x00IEND\xaeB`\x82"
)


def test_create_persists_a_portable_record_and_reference(tmp_path):
    source = tmp_path / "source.png"
    source.write_bytes(PNG)
    library = CharacterLibrary(tmp_path / "library")

    record = library.create("Unicorn-Pegasus", "A small winged unicorn.", reference_path=source)

    assert library.get(record.id) == record
    assert record.reference_asset == "reference.png"
    stored = tmp_path / "library" / "characters" / record.slug
    assert (stored / "reference.png").read_bytes() == PNG
    metadata = json.loads((stored / "metadata.json").read_text())
    assert metadata["description"] == "A small winged unicorn."
    assert metadata["id"] == record.id


def test_duplicate_name_is_rejected_without_replacing_existing_record(tmp_path):
    library = CharacterLibrary(tmp_path / "library")
    original = library.create("Fairy", "Original description")

    with pytest.raises(CharacterAlreadyExistsError):
        library.create("fairy", "Different description")

    assert library.list() == [original]


def test_imports_inherited_refs_output_and_requires_original_description(tmp_path):
    output = tmp_path / "book"
    refs = output / "refs"
    refs.mkdir(parents=True)
    (refs / "Princess.png").write_bytes(PNG)
    (refs / "enriched_descriptions.json").write_text(
        json.dumps({"Princess": "Detailed generated description"})
    )
    library = CharacterLibrary(tmp_path / "library")

    with pytest.raises(CharacterLibraryError, match="description"):
        library.import_existing(output)

    record = library.import_existing(
        output,
        description="A princess with a crown and a poofy dress.",
    )

    assert record.source == "imported"
    assert record.enriched_description == "Detailed generated description"
    assert (tmp_path / "library" / "characters" / record.slug / "reference.png").exists()


def test_import_rejects_an_output_without_refs_instead_of_importing_page_png(tmp_path):
    output = tmp_path / "book"
    output.mkdir()
    (output / "page-01.png").write_bytes(PNG)
    library = CharacterLibrary(tmp_path / "library")

    with pytest.raises(CharacterImportError, match="refs"):
        library.import_existing(output, description="A page, not a character.")

    assert library.list() == []


def test_import_rejects_a_truncated_png(tmp_path):
    refs = tmp_path / "refs"
    refs.mkdir()
    (refs / "Dragon.png").write_bytes(PNG[:8])
    library = CharacterLibrary(tmp_path / "library")

    with pytest.raises(CharacterImportError, match="valid PNG"):
        library.import_existing(refs, description="Friendly dragon")

    assert library.list() == []


def test_readers_do_not_load_a_record_before_create_finishes(tmp_path, monkeypatch):
    library = CharacterLibrary(tmp_path / "library")
    original_copy2 = character_library_module.shutil.copy2

    def copy_and_read(source, destination):
        assert library.list() == []
        return original_copy2(source, destination)

    monkeypatch.setattr(character_library_module.shutil, "copy2", copy_and_read)
    source = tmp_path / "source.png"
    source.write_bytes(PNG)

    record = library.create("Dragon", "A friendly dragon.", reference_path=source)

    assert library.list() == [record]
    assert [path.name for path in (library.records_root).iterdir()] == [record.slug]


def test_failed_create_cleans_up_staging_record(tmp_path, monkeypatch):
    library = CharacterLibrary(tmp_path / "library")

    def fail_json(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(character_library_module, "atomic_json", fail_json)

    with pytest.raises(OSError, match="disk full"):
        library.create("Dragon", "A friendly dragon.")

    assert library.list() == []
    staging_root = library.root / ".staging"
    assert not list(staging_root.iterdir())


def test_malformed_import_does_not_create_partial_record(tmp_path):
    refs = tmp_path / "refs"
    refs.mkdir()
    (refs / "Dragon.png").write_bytes(PNG)
    (refs / "enriched_descriptions.json").write_text("{not-json")
    library = CharacterLibrary(tmp_path / "library")

    with pytest.raises(CharacterImportError):
        library.import_existing(refs, description="Friendly dragon")

    assert library.list() == []


def test_malformed_stored_metadata_is_not_ignored(tmp_path):
    directory = tmp_path / "library" / "characters" / "bad"
    directory.mkdir(parents=True)
    (directory / "metadata.json").write_text("{}")

    with pytest.raises(MalformedCharacterMetadataError):
        CharacterLibrary(tmp_path / "library").list()
