import pytest

from character_library import CharacterRecord
from prompt_resolver import (
    AmbiguousCharacterTokenError,
    MalformedPromptError,
    PromptResolver,
    UnknownCharacterTokenError,
)


def record(name: str, identifier: str) -> CharacterRecord:
    return CharacterRecord(
        id=identifier,
        name=name,
        description=f"{name} description",
        slug=identifier,
    )


def test_resolves_zero_one_and_multiple_tokens_in_scene_order():
    characters = [record("Unicorn-Pegasus", "one"), record("Fairy", "two"), record("Princess", "three")]
    resolver = PromptResolver(characters)

    assert resolver.resolve("A sunny meadow.").characters == ()
    one = resolver.resolve("[fairy] reading.")
    assert one.text == "Fairy reading."
    assert [item.name for item in one.characters] == ["Fairy"]
    many = resolver.resolve("[Unicorn Pegasus], [Fairy], and [Princess] playing soccer together")
    assert many.text == "Unicorn-Pegasus, Fairy, and Princess playing soccer together"
    assert [item.name for item in many.characters] == ["Unicorn-Pegasus", "Fairy", "Princess"]


def test_repeated_tokens_are_replaced_but_deduplicated_first_seen():
    fairy = record("Fairy", "fairy")

    resolved = PromptResolver([fairy]).resolve("[FAIRY] waves while [fairy] smiles.")

    assert resolved.text == "Fairy waves while Fairy smiles."
    assert resolved.characters == (fairy,)


@pytest.mark.parametrize("prompt", ["A [Fairy", "A Fairy]", "A []", "[Fairy [Princess]]"])
def test_malformed_tokens_have_diagnostics(prompt):
    with pytest.raises(MalformedPromptError):
        PromptResolver([record("Fairy", "fairy")]).resolve(prompt)


def test_unknown_and_ambiguous_names_are_explicit():
    resolver = PromptResolver([record("Fairy", "fairy")])
    with pytest.raises(UnknownCharacterTokenError, match="Dragon"):
        resolver.resolve("[Dragon] flies.")

    ambiguous = PromptResolver([record("Sea Horse", "one"), record("Sea-Horse", "two")])
    with pytest.raises(AmbiguousCharacterTokenError, match="Sea Horse.*Sea-Horse"):
        ambiguous.resolve("[sea horse] swims.")
