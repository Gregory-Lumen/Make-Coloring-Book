"""Schema validation for persisted symbol asset manifests."""

from __future__ import annotations

from pathlib import Path
import re

from .catalog import CATALOG_DIGEST, CATALOG_IDS
from .symbols import MANIFEST_VERSION

MANIFEST_FIELDS = {
    "manifest_version",
    "prompt_version",
    "normalization_version",
    "deployment",
    "catalog_digest",
    "assets",
}
RECORD_FIELDS = {
    "state",
    "normalized_file",
    "raw_file",
    "prompt",
    "prompt_version",
    "normalization_version",
    "deployment",
    "catalog_digest",
    "normalized_sha256",
    "raw_sha256",
}
ASSET_STATES = {"complete", "raw_only", "orphan", "mismatch", "corrupt"}
CHECKSUM_PATTERN = re.compile(r"[0-9a-f]{64}")


class ManifestFormatError(ValueError):
    """Raised when a symbol manifest does not match its declared schema."""


def _validate_record(path: Path, symbol: str, record: object) -> None:
    if not isinstance(record, dict):
        raise ManifestFormatError(
            f"Invalid symbol manifest {path}: record for {symbol!r} must be an object"
        )
    if set(record) - RECORD_FIELDS:
        raise ManifestFormatError(
            f"Invalid symbol manifest {path}: record for {symbol!r} has unknown fields"
        )
    state = record.get("state")
    if state not in ASSET_STATES:
        raise ManifestFormatError(
            f"Invalid symbol manifest {path}: record for {symbol!r} has invalid state"
        )

    required = {"state"}
    if state in {"complete", "raw_only"}:
        required.update(
            {
                "prompt",
                "prompt_version",
                "normalization_version",
                "deployment",
                "catalog_digest",
            }
        )
    if state == "complete":
        required.update({"normalized_file", "normalized_sha256"})
    if state == "raw_only":
        required.update({"raw_file", "raw_sha256"})
    if not required.issubset(record):
        raise ManifestFormatError(
            f"Invalid symbol manifest {path}: record for {symbol!r} is incomplete"
        )

    text_fields = (
        "prompt",
        "prompt_version",
        "normalization_version",
        "deployment",
        "catalog_digest",
    )
    if any(
        field in record
        and (not isinstance(record[field], str) or not record[field])
        for field in text_fields
    ):
        raise ManifestFormatError(
            f"Invalid symbol manifest {path}: record for {symbol!r} has invalid text"
        )
    for field in ("normalized_sha256", "raw_sha256"):
        if field in record and (
            not isinstance(record[field], str)
            or CHECKSUM_PATTERN.fullmatch(record[field]) is None
        ):
            raise ManifestFormatError(
                f"Invalid symbol manifest {path}: {field} for {symbol!r} is invalid"
            )
    for field in ("normalized_file", "raw_file"):
        if field in record and record[field] != f"{symbol}.png":
            raise ManifestFormatError(
                f"Invalid symbol manifest {path}: {field} for {symbol!r} is invalid"
            )
    if ("raw_file" in record) != ("raw_sha256" in record):
        raise ManifestFormatError(
            f"Invalid symbol manifest {path}: raw provenance for {symbol!r} is incomplete"
        )
    if ("normalized_file" in record) != ("normalized_sha256" in record):
        raise ManifestFormatError(
            f"Invalid symbol manifest {path}: normalized provenance for {symbol!r} is incomplete"
        )
    if state == "raw_only" and "normalized_file" in record:
        raise ManifestFormatError(
            f"Invalid symbol manifest {path}: raw-only record for {symbol!r} is contradictory"
        )


def validate_manifest(path: Path, manifest: object) -> dict:
    """Return a schema-valid manifest or raise a controlled format error."""

    if not isinstance(manifest, dict) or set(manifest) != MANIFEST_FIELDS:
        raise ManifestFormatError(f"Invalid symbol manifest {path}")
    if (
        manifest.get("manifest_version") != MANIFEST_VERSION
        or manifest.get("catalog_digest") != CATALOG_DIGEST
        or not isinstance(manifest.get("prompt_version"), str)
        or not manifest.get("prompt_version")
        or not isinstance(manifest.get("normalization_version"), str)
        or not manifest.get("normalization_version")
        or not isinstance(manifest.get("deployment"), str)
        or not manifest.get("deployment")
        or not isinstance(manifest.get("assets"), dict)
    ):
        raise ManifestFormatError(f"Invalid symbol manifest {path}")
    for symbol, record in manifest["assets"].items():
        if symbol not in CATALOG_IDS:
            raise ManifestFormatError(
                f"Invalid symbol manifest {path}: unknown symbol {symbol!r}"
            )
        _validate_record(path, symbol, record)
    return manifest
