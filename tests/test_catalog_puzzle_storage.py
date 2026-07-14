import json
from dataclasses import FrozenInstanceError, replace
from itertools import combinations
from pathlib import Path
import tempfile
import unittest

from birthday_lock_puzzle.catalog import CATALOG, CATALOG_DIGEST, CATALOG_IDS, catalog_digest
from birthday_lock_puzzle.puzzle import (
    GENERATOR_VERSION,
    Lock,
    Puzzle,
    PuzzleInvariantError,
    build_puzzle,
    validate_puzzle,
)
from birthday_lock_puzzle.storage import (
    CatalogMismatchError,
    IncompatiblePuzzleError,
    IntegrityError,
    deserialize_puzzle,
    load_puzzle,
    save_puzzle,
    serialize_puzzle,
)


class CatalogTests(unittest.TestCase):
    def test_catalog_is_exact_and_stable(self) -> None:
        expected = (
            "heart", "handshake", "smiley_face", "star", "flower", "cake", "balloon",
            "party_hat", "present_box", "candle", "sun", "rainbow", "ice_cream",
            "popsicle", "watermelon_slice", "cloud", "tree", "butterfly", "ladybug",
            "bike", "book", "lego_piece", "unicorn", "mermaid", "axolotl", "pencil",
            "paper", "rock", "scissors", "gem",
        )
        self.assertEqual(CATALOG_IDS, expected)
        self.assertEqual(len(CATALOG), 30)
        self.assertEqual(CATALOG_DIGEST, catalog_digest())
        prompts = {item.id: item.icon_prompt for item in CATALOG}
        self.assertIn("friendly dragon", prompts["paper"])
        self.assertIn("exactly eight visible round studs", prompts["lego_piece"])
        self.assertIn("two rows of four", prompts["lego_piece"])
        self.assertIn("kid-sized hands", prompts["handshake"])
        self.assertIn("five-point star", prompts["star"])
        self.assertIn("surrounding sparkle marks", prompts["star"])
        self.assertIn("No eyes, mouth, smile, face, expression", prompts["sun"])
        self.assertIn("clearly drawn rays", prompts["sun"])
        self.assertIn("double or inner contour", prompts["heart"])
        self.assertIn("shine or decorative accent lines", prompts["heart"])
        self.assertIn("multiple rounded lobes", prompts["cloud"])
        self.assertIn("interior black-outline contour or curl lines", prompts["cloud"])
        with self.assertRaises(FrozenInstanceError):
            CATALOG[0].label = "Changed"  # type: ignore[misc]

    def test_catalog_digest_ignores_prompt_changes_but_not_symbol_order(self) -> None:
        changed_prompt = tuple(
            replace(item, icon_prompt="New drawing instructions.")
            if item.id == "paper"
            else item
            for item in CATALOG
        )
        self.assertEqual(catalog_digest(changed_prompt), CATALOG_DIGEST)
        self.assertNotEqual(catalog_digest((*CATALOG[1:], CATALOG[0])), CATALOG_DIGEST)


class PuzzleTests(unittest.TestCase):
    def test_representative_seeds_are_deterministic_and_valid(self) -> None:
        for seed in (0, 1, 42, 20260314, -7):
            first = build_puzzle(seed)
            second = build_puzzle(seed)
            self.assertEqual(first, second)
            validate_puzzle(first)
            self.assertEqual(len(first.locks), 30)
            self.assertEqual(set(first.derived_codes).__len__(), 30)
            self.assertEqual(sorted(first.symbol_digits.values()), [digit for digit in range(10) for _ in range(3)])

    def test_candidate_search_is_stable_across_many_seeds(self) -> None:
        for seed in range(-128, 129):
            validate_puzzle(build_puzzle(seed))

    def test_lock_design_has_three_occurrences_and_unique_pairs(self) -> None:
        puzzle = build_puzzle(42)
        occurrences = {symbol: 0 for symbol in CATALOG_IDS}
        pairs: set[frozenset[str]] = set()
        for lock in puzzle.locks:
            for symbol in lock.symbols:
                occurrences[symbol] += 1
            for pair in combinations(lock.symbols, 2):
                self.assertNotIn(frozenset(pair), pairs)
                pairs.add(frozenset(pair))
        self.assertEqual(set(occurrences.values()), {3})
        self.assertEqual(len(pairs), 90)

    def test_repeated_unordered_pair_is_rejected(self) -> None:
        puzzle = build_puzzle(42)
        repeated_pair = puzzle.locks[0].symbols[:2]
        duplicate = Lock(
            symbols=(*repeated_pair, puzzle.locks[1].symbols[2]),
            code=puzzle.locks[1].code,
        )
        malformed = Puzzle(
            seed=puzzle.seed,
            locks=(puzzle.locks[0], duplicate, *puzzle.locks[2:]),
            symbol_digits=puzzle.symbol_digits,
        )
        with self.assertRaisesRegex(
            PuzzleInvariantError, "unordered symbol pair repeats"
        ):
            validate_puzzle(malformed)

    def test_models_are_frozen_and_digit_map_is_immutable(self) -> None:
        puzzle = build_puzzle(42)
        with self.assertRaises(TypeError):
            puzzle.symbol_digits["heart"] = 9  # type: ignore[index]
        with self.assertRaises(FrozenInstanceError):
            puzzle.locks = ()  # type: ignore[misc]
        self.assertIsInstance(puzzle, Puzzle)
        self.assertIsInstance(puzzle.locks[0], Lock)

    def test_invalid_symbol_types_raise_domain_validation_error(self) -> None:
        puzzle = build_puzzle(42)
        malformed_lock = Lock(
            symbols=(["heart"], puzzle.locks[0].symbols[1], puzzle.locks[0].symbols[2]),  # type: ignore[arg-type]
            code=puzzle.locks[0].code,
        )
        malformed = Puzzle(
            seed=puzzle.seed,
            locks=(malformed_lock, *puzzle.locks[1:]),
            symbol_digits=puzzle.symbol_digits,
        )
        with self.assertRaises(PuzzleInvariantError):
            validate_puzzle(malformed)


class StorageTests(unittest.TestCase):
    def test_tracked_puzzle_is_the_canonical_seed_42_artifact(self) -> None:
        tracked = (
            Path(__file__).parents[1]
            / "birthday_lock_puzzle"
            / "data"
            / "puzzle.json"
        )
        self.assertEqual(tracked.read_text(encoding="utf-8"), serialize_puzzle(build_puzzle(42)))
        pairs = {
            frozenset(pair)
            for lock in load_puzzle(tracked).locks
            for pair in combinations(lock.symbols, 2)
        }
        self.assertEqual(len(pairs), 90)

    def test_canonical_round_trip_and_explicit_overwrite(self) -> None:
        puzzle = build_puzzle(42)
        serialized = serialize_puzzle(puzzle)
        self.assertEqual(serialized, serialize_puzzle(deserialize_puzzle(serialized)))
        document = json.loads(serialized)
        self.assertEqual(document["generator_version"], GENERATOR_VERSION)
        self.assertEqual(document["catalog_digest"], CATALOG_DIGEST)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "puzzle.json"
            save_puzzle(path, puzzle)
            self.assertEqual(load_puzzle(path), puzzle)
            with self.assertRaises(FileExistsError):
                save_puzzle(path, puzzle)
            save_puzzle(path, build_puzzle(1), overwrite=True)
            self.assertEqual(load_puzzle(path).seed, 1)
            self.assertFalse(list(Path(directory).glob(".*.tmp")))

    def test_tamper_incompatibility_and_catalog_mismatch_are_rejected(self) -> None:
        document = json.loads(serialize_puzzle(build_puzzle(42)))
        document["locks"][0]["code"] = "000"
        with self.assertRaises(IntegrityError):
            deserialize_puzzle(json.dumps(document))

        incompatible = json.loads(serialize_puzzle(build_puzzle(42)))
        incompatible["schema_version"] = 999
        with self.assertRaises(IncompatiblePuzzleError):
            deserialize_puzzle(json.dumps(incompatible))

        mismatch = json.loads(serialize_puzzle(build_puzzle(42)))
        mismatch["catalog_digest"] = "0" * 64
        with self.assertRaises(CatalogMismatchError):
            deserialize_puzzle(json.dumps(mismatch))


if __name__ == "__main__":
    unittest.main()
