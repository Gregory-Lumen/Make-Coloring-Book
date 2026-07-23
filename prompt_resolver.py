"""Resolve explicit character tokens in freeform project prompts."""

from __future__ import annotations

import re
from dataclasses import dataclass

from character_library import CharacterRecord


class PromptResolutionError(ValueError):
    """Base error for invalid or unresolvable prompt tokens."""


class MalformedPromptError(PromptResolutionError):
    """Raised for empty, nested, or unclosed bracket tokens."""


class UnknownCharacterTokenError(PromptResolutionError):
    """Raised when a token does not identify a library character."""

    def __init__(self, token: str, known_names: tuple[str, ...]) -> None:
        self.token = token
        self.known_names = known_names
        known = ", ".join(known_names) or "none"
        super().__init__(f"Unknown character token '[{token}]'. Known characters: {known}")


class AmbiguousCharacterTokenError(PromptResolutionError):
    """Raised when normalization maps a token to multiple records."""

    def __init__(self, token: str, candidates: tuple[CharacterRecord, ...]) -> None:
        self.token = token
        self.candidates = candidates
        names = ", ".join(record.name for record in candidates)
        super().__init__(f"Ambiguous character token '[{token}]'; matches: {names}")


@dataclass(frozen=True)
class ResolvedPrompt:
    """Prompt text with tokens replaced by canonical names and unique records."""

    text: str
    characters: tuple[CharacterRecord, ...]

    @property
    def prompt(self) -> str:
        return self.text

    @property
    def resolved_text(self) -> str:
        return self.text

    @property
    def scene(self) -> str:
        return self.text

    @property
    def references(self) -> tuple[CharacterRecord, ...]:
        return self.characters

@dataclass(frozen=True)
class _Token:
    value: str
    start: int
    end: int


def normalize_character_name(name: str) -> str:
    """Normalize case and punctuation so spaces and hyphens are equivalent."""
    return " ".join(re.findall(r"[^\W_]+", name.casefold(), flags=re.UNICODE))


def _parse_tokens(prompt: str) -> list[_Token]:
    tokens: list[_Token] = []
    index = 0
    while index < len(prompt):
        char = prompt[index]
        if char == "]":
            raise MalformedPromptError(f"Unmatched closing bracket at position {index}")
        if char != "[":
            index += 1
            continue
        close = prompt.find("]", index + 1)
        if close < 0:
            raise MalformedPromptError(f"Unclosed character token at position {index}")
        value = prompt[index + 1 : close]
        if "[" in value:
            raise MalformedPromptError(f"Nested character token at position {index}")
        if not value.strip() or not normalize_character_name(value):
            raise MalformedPromptError(f"Empty character token at position {index}")
        tokens.append(_Token(value=value.strip(), start=index, end=close + 1))
        index = close + 1
    return tokens


class PromptResolver:
    """Resolve bracket tokens against a character library-like iterable."""

    def __init__(self, records: object) -> None:
        self._records = records

    def resolve(self, prompt: str) -> ResolvedPrompt:
        if not isinstance(prompt, str):
            raise MalformedPromptError("Prompt must be a string")
        tokens = _parse_tokens(prompt)
        records = tuple(self._records.list()) if hasattr(self._records, "list") else tuple(self._records)
        by_name: dict[str, list[CharacterRecord]] = {}
        for record in records:
            by_name.setdefault(normalize_character_name(record.name), []).append(record)
        unique: list[CharacterRecord] = []
        replacements: list[str] = []
        cursor = 0
        for token in tokens:
            matches = tuple(sorted(by_name.get(normalize_character_name(token.value), []), key=lambda item: (item.name.casefold(), item.id)))
            if not matches:
                names = tuple(record.name for record in sorted(records, key=lambda item: item.name.casefold()))
                raise UnknownCharacterTokenError(token.value, names)
            if len(matches) > 1:
                raise AmbiguousCharacterTokenError(token.value, matches)
            record = matches[0]
            if all(existing.id != record.id for existing in unique):
                unique.append(record)
            replacements.append(prompt[cursor : token.start] + record.name)
            cursor = token.end
        if not tokens:
            return ResolvedPrompt(text=prompt, characters=())
        replacements.append(prompt[cursor:])
        return ResolvedPrompt(text="".join(replacements), characters=tuple(unique))

    def resolve_prompt(self, prompt: str) -> ResolvedPrompt:
        """Explicitly named alias for callers modeling a prompt command."""
        return self.resolve(prompt)
