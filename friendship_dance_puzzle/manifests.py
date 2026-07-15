"""Typed asset manifests with content-addressed verification."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import re
from pathlib import Path
from typing import Any, Iterable

from .artifact_io import atomic_write_json, canonical_json


MANIFEST_SCHEMA_VERSION = 1
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class ManifestError(ValueError):
    pass


class AssetRole(str, Enum):
    CANONICAL_CANDIDATE = "canonical-candidate"
    NORMALIZED_CANONICAL = "normalized-canonical"
    OCCURRENCE = "occurrence"
    CONTACT_SHEET = "contact-sheet"
    POSE_REFERENCE = "pose-reference"
    CHILD_REFERENCE = "child-reference"
    GEOMETRY = "geometry"
    REPORT = "report"
    POSTER = "poster"
    PDF = "pdf"
    OTHER = "other"


@dataclass(frozen=True)
class AssetRecord:
    asset_id: str
    role: AssetRole
    path: str
    sha256: str
    media_type: str


@dataclass(frozen=True)
class AssetManifest:
    schema_version: int
    release_id: str
    assets: tuple[AssetRecord, ...]
    model: str
    api_version: str
    normalizer_version: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "release_id": self.release_id,
            "assets": [
                {
                    "asset_id": item.asset_id,
                    "role": item.role.value,
                    "path": item.path,
                    "sha256": item.sha256,
                    "media_type": item.media_type,
                }
                for item in self.assets
            ],
            "provenance": {
                "model": self.model,
                "api_version": self.api_version,
                "normalizer_version": self.normalizer_version,
            },
        }

    @property
    def digest(self) -> str:
        return hashlib.sha256(canonical_json(self.as_dict()).encode("utf-8")).hexdigest()


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"{field} must be non-empty text")
    return value


def validate_manifest(manifest: AssetManifest) -> None:
    if manifest.schema_version != MANIFEST_SCHEMA_VERSION:
        raise ManifestError("unsupported asset manifest schema version")
    _require_text(manifest.release_id, "release_id")
    _require_text(manifest.model, "model")
    _require_text(manifest.api_version, "api_version")
    _require_text(manifest.normalizer_version, "normalizer_version")
    ids: set[str] = set()
    paths: set[str] = set()
    for asset in manifest.assets:
        asset_id = _require_text(asset.asset_id, "asset_id")
        path = _require_text(asset.path, "path")
        if asset_id in ids or path in paths:
            raise ManifestError("asset identifiers and paths must be unique")
        ids.add(asset_id)
        paths.add(path)
        candidate = Path(path)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise ManifestError(f"asset path is unsafe: {path}")
        _require_text(asset.media_type, "media_type")
        if not SHA256_PATTERN.fullmatch(asset.sha256):
            raise ManifestError(f"invalid SHA-256 for asset {asset_id}")


def manifest_from_dict(data: Any) -> AssetManifest:
    if not isinstance(data, dict) or set(data) != {
        "schema_version", "release_id", "assets", "provenance"
    }:
        raise ManifestError("asset manifest has an invalid shape")
    provenance = data["provenance"]
    if not isinstance(provenance, dict) or set(provenance) != {
        "model", "api_version", "normalizer_version"
    }:
        raise ManifestError("asset manifest provenance has an invalid shape")
    raw_assets = data["assets"]
    if not isinstance(raw_assets, list):
        raise ManifestError("asset manifest assets must be a list")
    assets: list[AssetRecord] = []
    for raw in raw_assets:
        if not isinstance(raw, dict) or set(raw) != {
            "asset_id", "role", "path", "sha256", "media_type"
        }:
            raise ManifestError("asset record has an invalid shape")
        try:
            role = AssetRole(raw["role"])
        except (KeyError, ValueError) as error:
            raise ManifestError("asset record has an unknown role") from error
        assets.append(AssetRecord(raw["asset_id"], role, raw["path"],
                                  raw["sha256"], raw["media_type"]))
    try:
        result = AssetManifest(data["schema_version"], data["release_id"], tuple(assets),
                               provenance["model"], provenance["api_version"],
                               provenance["normalizer_version"])
    except KeyError as error:
        raise ManifestError("asset manifest is missing provenance") from error
    validate_manifest(result)
    return result


def serialize_manifest(manifest: AssetManifest) -> str:
    validate_manifest(manifest)
    return canonical_json(manifest.as_dict())


def deserialize_manifest(text: str) -> AssetManifest:
    import json
    try:
        return manifest_from_dict(json.loads(text))
    except (TypeError, json.JSONDecodeError) as error:
        raise ManifestError("asset manifest is not valid JSON") from error


def manifest_digest(manifest: AssetManifest) -> str:
    return manifest.digest


def save_manifest(path: str | Path, manifest: AssetManifest) -> None:
    atomic_write_json(path, manifest.as_dict(), replace=True)


def load_manifest(path: str | Path) -> AssetManifest:
    return deserialize_manifest(Path(path).read_text(encoding="utf-8"))


def verify_manifest_assets(manifest: AssetManifest, root: str | Path) -> None:
    """Refuse a manifest if any selected asset is missing or changed."""

    validate_manifest(manifest)
    base = Path(root)
    for asset in manifest.assets:
        path = base / asset.path
        if not path.is_file():
            raise ManifestError(f"manifest asset is missing: {asset.path}")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != asset.sha256:
            raise ManifestError(f"manifest asset is tampered: {asset.asset_id}")


def make_asset_manifest(
    release_id: str,
    assets: Iterable[AssetRecord],
    *,
    model: str,
    api_version: str,
    normalizer_version: str,
) -> AssetManifest:
    result = AssetManifest(MANIFEST_SCHEMA_VERSION, release_id, tuple(assets),
                           model, api_version, normalizer_version)
    validate_manifest(result)
    return result
