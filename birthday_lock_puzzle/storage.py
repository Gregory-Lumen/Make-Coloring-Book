"""Canonical, integrity-checked JSON storage for birthday lock puzzles."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from .catalog import CATALOG_DIGEST, CATALOG_IDS
from .puzzle import GENERATOR_VERSION, Lock, Puzzle, validate_puzzle


SCHEMA_VERSION = 1
STORAGE_SCHEMA_VERSION = SCHEMA_VERSION
INTEGRITY_HASH_ALGORITHM = "sha256"


class StorageError(ValueError):
    """Base class for invalid or incompatible puzzle storage."""


class StorageFormatError(StorageError):
    """Raised when stored JSON does not have the required shape."""


class IntegrityError(StorageError):
    """Raised when the canonical payload hash does not match."""


class IncompatiblePuzzleError(StorageError):
    """Raised when a file was produced for another schema or generator."""


class CatalogMismatchError(StorageError):
    """Raised when stored puzzle data belongs to another symbol catalog."""


def _canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _payload(puzzle: Puzzle) -> dict[str, Any]:
    validate_puzzle(puzzle)
    return {
        "schema_version": SCHEMA_VERSION,
        "generator_version": GENERATOR_VERSION,
        "seed": puzzle.seed,
        "catalog_digest": CATALOG_DIGEST,
        "locks": [
            {"symbols": list(lock.symbols), "code": lock.code} for lock in puzzle.locks
        ],
        "symbol_digit_map": {
            symbol: puzzle.symbol_digits[symbol] for symbol in CATALOG_IDS
        },
        "derived_codes": list(puzzle.derived_codes),
    }


def serialize_puzzle(puzzle: Puzzle) -> str:
    """Serialize a puzzle as canonical JSON with its integrity hash."""

    payload = _payload(puzzle)
    payload["integrity_hash"] = hashlib.sha256(
        _canonical_json(payload).encode("utf-8")
    ).hexdigest()
    return _canonical_json(payload)


def _load_json(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except (TypeError, json.JSONDecodeError) as error:
        raise StorageFormatError("stored puzzle is not valid JSON") from error
    if not isinstance(value, dict):
        raise StorageFormatError("stored puzzle must be a JSON object")
    return value


def deserialize_puzzle(text: str) -> Puzzle:
    """Load and strictly validate a puzzle from canonical JSON text."""

    data = _load_json(text)
    required = {
        "schema_version",
        "generator_version",
        "seed",
        "catalog_digest",
        "locks",
        "symbol_digit_map",
        "derived_codes",
        "integrity_hash",
    }
    if set(data) != required:
        raise StorageFormatError("stored puzzle fields do not match the schema")
    if data["schema_version"] != SCHEMA_VERSION:
        raise IncompatiblePuzzleError("unsupported puzzle storage schema version")
    if data["generator_version"] != GENERATOR_VERSION:
        raise IncompatiblePuzzleError("unsupported puzzle generator version")
    if data["catalog_digest"] != CATALOG_DIGEST:
        raise CatalogMismatchError("stored puzzle catalog does not match this catalog")

    integrity_hash = data["integrity_hash"]
    if not isinstance(integrity_hash, str):
        raise IntegrityError("integrity hash must be a string")
    unsigned = dict(data)
    del unsigned["integrity_hash"]
    expected_hash = hashlib.sha256(_canonical_json(unsigned).encode("utf-8")).hexdigest()
    if not hmac.compare_digest(integrity_hash, expected_hash):
        raise IntegrityError("stored puzzle integrity hash does not match its payload")

    locks_data = data["locks"]
    digit_map = data["symbol_digit_map"]
    derived_codes = data["derived_codes"]
    if not isinstance(data["seed"], int) or isinstance(data["seed"], bool):
        raise StorageFormatError("stored seed must be an integer")
    if not isinstance(locks_data, list) or not isinstance(digit_map, dict):
        raise StorageFormatError("stored locks and digit map have invalid types")
    if not isinstance(derived_codes, list):
        raise StorageFormatError("stored derived codes must be a list")

    locks: list[Lock] = []
    for item in locks_data:
        if (
            not isinstance(item, dict)
            or set(item) != {"symbols", "code"}
            or not isinstance(item["symbols"], list)
            or not isinstance(item["code"], str)
        ):
            raise StorageFormatError("stored lock has invalid fields")
        if not all(isinstance(symbol, str) for symbol in item["symbols"]):
            raise StorageFormatError("stored lock symbols must be strings")
        locks.append(Lock(symbols=tuple(item["symbols"]), code=item["code"]))
    if not all(isinstance(code, str) for code in derived_codes):
        raise StorageFormatError("stored derived codes must be strings")
    if not all(isinstance(symbol, str) for symbol in digit_map):
        raise StorageFormatError("stored digit map keys must be strings")
    if not all(
        isinstance(digit, int) and not isinstance(digit, bool)
        for digit in digit_map.values()
    ):
        raise StorageFormatError("stored digit map values must be integers")

    puzzle = Puzzle(
        seed=data["seed"],
        locks=tuple(locks),
        symbol_digits=digit_map,
        catalog_digest=data["catalog_digest"],
        generator_version=data["generator_version"],
    )
    if tuple(derived_codes) != puzzle.derived_codes:
        raise StorageFormatError("stored derived codes do not match lock codes")
    try:
        validate_puzzle(puzzle)
    except ValueError as error:
        raise StorageFormatError("stored puzzle violates puzzle invariants") from error
    return puzzle


def save_puzzle(path: str | os.PathLike[str], puzzle: Puzzle, *, overwrite: bool = False) -> None:
    """Atomically save a puzzle, refusing an existing path unless requested."""

    target = Path(path)
    if target.exists() and not overwrite:
        raise FileExistsError(f"puzzle file already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    serialized = serialize_puzzle(puzzle)
    temporary_name: str | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
        )
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(serialized)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temporary_name, target)
        else:
            try:
                # Hard-linking a same-directory temp file is an atomic
                # no-replace commit on filesystems that support hard links.
                os.link(temporary_name, target)
            except FileExistsError as error:
                raise FileExistsError(f"puzzle file already exists: {target}") from error
            os.unlink(temporary_name)
        temporary_name = None
    finally:
        if temporary_name is not None:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass


def load_puzzle(path: str | os.PathLike[str]) -> Puzzle:
    """Load a puzzle from a JSON file."""

    return deserialize_puzzle(Path(path).read_text(encoding="utf-8"))


dump_puzzle = serialize_puzzle
to_json = serialize_puzzle
from_json = deserialize_puzzle
read_puzzle = load_puzzle
write_puzzle = save_puzzle
