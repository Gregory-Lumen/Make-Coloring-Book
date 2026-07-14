"""Deterministic generation and validation for birthday lock puzzles."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
import random
from types import MappingProxyType
from typing import Final

from .catalog import CATALOG_DIGEST, CATALOG_IDS


GENERATOR_VERSION: Final[str] = "1"
MAX_CANDIDATE_ATTEMPTS: Final[int] = 1024


class PuzzleInvariantError(ValueError):
    """Raised when a puzzle does not satisfy every puzzle invariant."""


class PuzzleGenerationError(RuntimeError):
    """Raised when bounded deterministic generation cannot find a solution."""


@dataclass(frozen=True, slots=True)
class Lock:
    """One lock, with symbols and its three-digit code in display order."""

    symbols: tuple[str, str, str]
    code: str

    @property
    def ordered_symbols(self) -> tuple[str, str, str]:
        return self.symbols

    @property
    def symbol_ids(self) -> tuple[str, str, str]:
        return self.symbols


@dataclass(frozen=True, slots=True)
class Puzzle:
    """The complete immutable puzzle model."""

    seed: int
    locks: tuple[Lock, ...]
    symbol_digits: Mapping[str, int]
    catalog_digest: str = CATALOG_DIGEST
    generator_version: str = GENERATOR_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "locks", tuple(self.locks))
        object.__setattr__(self, "symbol_digits", MappingProxyType(dict(self.symbol_digits)))

    @property
    def ordered_locks(self) -> tuple[Lock, ...]:
        return self.locks

    @property
    def symbol_digit_map(self) -> Mapping[str, int]:
        return self.symbol_digits

    @property
    def derived_codes(self) -> tuple[str, ...]:
        return tuple(lock.code for lock in self.locks)

    @property
    def codes(self) -> tuple[str, ...]:
        return self.derived_codes

    @property
    def digit_map(self) -> Mapping[str, int]:
        return self.symbol_digits

    def validate(self) -> None:
        validate_puzzle(self)


def _lock_symbols(permutation: list[str]) -> tuple[tuple[str, str, str], ...]:
    count = len(permutation)
    return tuple(
        (
            permutation[index],
            permutation[(index + 1) % count],
            permutation[(index + 3) % count],
        )
        for index in range(count)
    )


def _codes(
    locks: tuple[tuple[str, str, str], ...], digits: Mapping[str, int]
) -> tuple[str, ...]:
    return tuple("".join(str(digits[symbol]) for symbol in lock) for lock in locks)


def _find_digits(
    locks: tuple[tuple[str, str, str], ...], rng: random.Random
) -> dict[str, int]:
    if MAX_CANDIDATE_ATTEMPTS <= 0:
        raise PuzzleGenerationError("digit candidate search has no allowed attempts")

    values = [digit for digit in range(10) for _ in range(3)]
    for _ in range(MAX_CANDIDATE_ATTEMPTS):
        rng.shuffle(values)
        digits = dict(zip(CATALOG_IDS, values))
        codes = _codes(locks, digits)
        if len(set(codes)) == len(codes):
            return digits
    raise PuzzleGenerationError(
        f"no unique digit assignment found in {MAX_CANDIDATE_ATTEMPTS} attempts"
    )


def build_puzzle(seed: int) -> Puzzle:
    """Build a deterministic puzzle with no repeated unordered symbol pair."""

    if isinstance(seed, bool) or not isinstance(seed, int):
        raise TypeError("puzzle seed must be an integer")

    rng = random.Random(seed)
    permutation = list(CATALOG_IDS)
    rng.shuffle(permutation)
    ordered_symbols = _lock_symbols(permutation)
    digits = _find_digits(ordered_symbols, rng)
    locks = tuple(
        Lock(symbols=symbols, code="".join(str(digits[item]) for item in symbols))
        for symbols in ordered_symbols
    )
    puzzle = Puzzle(
        seed=seed,
        locks=locks,
        symbol_digits=digits,
        catalog_digest=CATALOG_DIGEST,
        generator_version=GENERATOR_VERSION,
    )
    validate_puzzle(puzzle)
    return puzzle


generate_puzzle = build_puzzle
create_puzzle = build_puzzle


def validate_puzzle(puzzle: Puzzle) -> None:
    """Raise PuzzleInvariantError unless all public puzzle invariants hold."""

    if not isinstance(puzzle, Puzzle):
        raise PuzzleInvariantError("value is not a Puzzle")
    if isinstance(puzzle.seed, bool) or not isinstance(puzzle.seed, int):
        raise PuzzleInvariantError("seed must be an integer")
    if puzzle.catalog_digest != CATALOG_DIGEST:
        raise PuzzleInvariantError("puzzle catalog digest does not match the catalog")
    if puzzle.generator_version != GENERATOR_VERSION:
        raise PuzzleInvariantError("unsupported puzzle generator version")
    if len(puzzle.locks) != len(CATALOG_IDS):
        raise PuzzleInvariantError("puzzle must contain exactly 30 locks")

    expected_symbols = set(CATALOG_IDS)
    occurrences: Counter[str] = Counter()
    pairs: set[frozenset[str]] = set()
    for lock in puzzle.locks:
        if not isinstance(lock, Lock) or len(lock.symbols) != 3:
            raise PuzzleInvariantError("every lock must contain three symbols")
        if any(
            not isinstance(symbol, str) or symbol not in expected_symbols
            for symbol in lock.symbols
        ):
            raise PuzzleInvariantError("lock contains an unknown symbol")
        if len(set(lock.symbols)) != 3:
            raise PuzzleInvariantError("a lock cannot repeat a symbol")
        occurrences.update(lock.symbols)
        for left_index in range(3):
            for right_index in range(left_index + 1, 3):
                pair = frozenset((lock.symbols[left_index], lock.symbols[right_index]))
                if pair in pairs:
                    raise PuzzleInvariantError("an unordered symbol pair repeats")
                pairs.add(pair)

    if occurrences != Counter({symbol: 3 for symbol in CATALOG_IDS}):
        raise PuzzleInvariantError("each symbol must occur in exactly three locks")
    if len(pairs) != 90:
        raise PuzzleInvariantError("the lock pair design is incomplete")

    if set(puzzle.symbol_digits) != expected_symbols:
        raise PuzzleInvariantError("digit map must contain exactly the catalog symbols")
    if any(
        isinstance(digit, bool) or not isinstance(digit, int) or not 0 <= digit <= 9
        for digit in puzzle.symbol_digits.values()
    ):
        raise PuzzleInvariantError("symbol digits must be integers from 0 through 9")
    if Counter(puzzle.symbol_digits.values()) != Counter({digit: 3 for digit in range(10)}):
        raise PuzzleInvariantError("each digit must be assigned to exactly three symbols")

    codes = puzzle.derived_codes
    for lock, code in zip(puzzle.locks, codes):
        if code != "".join(str(puzzle.symbol_digits[symbol]) for symbol in lock.symbols):
            raise PuzzleInvariantError("a lock code does not match its symbols")
        if len(code) != 3 or not code.isascii() or not code.isdigit():
            raise PuzzleInvariantError("every lock code must be a three-digit ASCII code")
    if len(set(codes)) != len(codes):
        raise PuzzleInvariantError("ordered lock codes must be unique")
