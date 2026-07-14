"""Low-level manifest, checksum, and asset-state operations."""

from __future__ import annotations

import hashlib
import json
import os
from io import BytesIO
from pathlib import Path
import tempfile

from PIL import Image

from .catalog import CATALOG_DIGEST
from .manifest import validate_manifest
from .symbols import (
    ImageGenerator,
    MANIFEST_VERSION,
    NORMALIZATION_SIZE,
    NORMALIZATION_VERSION,
    PROMPT_VERSION,
    SymbolAsset,
    validate_png_bytes,
)

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest_path(output_dir: Path, manifest_path: Path | None) -> Path:
    return manifest_path or output_dir / "manifest.json"


def _load_manifest(output_dir: Path, manifest_path: Path | None) -> dict:
    path = _manifest_path(output_dir, manifest_path)
    if not path.exists():
        return {
            "manifest_version": MANIFEST_VERSION,
            "prompt_version": PROMPT_VERSION,
            "normalization_version": NORMALIZATION_VERSION,
            "deployment": None,
            "catalog_digest": CATALOG_DIGEST,
            "assets": {},
        }
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read symbol manifest {path}") from exc
    return validate_manifest(path, manifest)


def _save_manifest(
    output_dir: Path, manifest: dict, manifest_path: Path | None
) -> None:
    path = _manifest_path(output_dir, manifest_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
        )
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
        temporary_name = None
    finally:
        if temporary_name is not None:
            Path(temporary_name).unlink(missing_ok=True)


def _atomic_write_bytes(path: Path, data: bytes, *, overwrite: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
        )
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temporary_name, path)
        else:
            try:
                os.link(temporary_name, path)
            except FileExistsError as error:
                raise FileExistsError(f"output already exists: {path}") from error
            os.unlink(temporary_name)
        temporary_name = None
    finally:
        if temporary_name is not None:
            Path(temporary_name).unlink(missing_ok=True)


def _asset_paths(
    output_dir: Path, symbol: str, normalized_dir: Path | None
) -> SymbolAsset:
    normalized_root = normalized_dir
    if normalized_root is None:
        direct_path = output_dir / f"{symbol}.png"
        normalized_root = output_dir if direct_path.exists() else output_dir / "normalized"
    return SymbolAsset(
        symbol,
        output_dir / "raw" / f"{symbol}.png",
        normalized_root / f"{symbol}.png",
    )


def _state(
    asset: SymbolAsset, record: dict | None, expected_deployment: str | None
) -> str:
    raw_exists = asset.raw_path.exists()
    normalized_exists = asset.normalized_path.exists()
    if not raw_exists and not normalized_exists:
        return "missing"
    if raw_exists and not normalized_exists:
        if record is not None and record.get("raw_sha256") is not None:
            try:
                raw = asset.raw_path.read_bytes()
                validate_png_bytes(raw)
                if record["raw_sha256"] != _sha256(raw):
                    return "mismatch"
            except (OSError, ValueError):
                return "corrupt"
        if record is not None and (
            record.get("prompt_version") != PROMPT_VERSION
            or record.get("normalization_version") != NORMALIZATION_VERSION
            or (
                expected_deployment is not None
                and record.get("deployment") != expected_deployment
            )
            or record.get("catalog_digest") != CATALOG_DIGEST
        ):
            return "mismatch"
        return "raw_only"
    if record is None:
        return "orphan"
    try:
        normalized = asset.normalized_path.read_bytes()
        validate_png_bytes(normalized)
        with Image.open(BytesIO(normalized)) as image:
            if image.size != NORMALIZATION_SIZE or image.mode != "1":
                return "corrupt"
        if record.get("normalized_sha256") != _sha256(normalized):
            return "mismatch"
        if raw_exists:
            raw = asset.raw_path.read_bytes()
            validate_png_bytes(raw)
            if (
                record.get("raw_sha256") is not None
                and record["raw_sha256"] != _sha256(raw)
            ):
                return "mismatch"
        elif record.get("raw_sha256") is not None:
            return "mismatch"
    except (OSError, ValueError):
        return "corrupt"
    if (
        record.get("prompt_version") != PROMPT_VERSION
        or record.get("normalization_version") != NORMALIZATION_VERSION
        or (
            expected_deployment is not None
            and record.get("deployment") != expected_deployment
        )
        or record.get("catalog_digest") != CATALOG_DIGEST
    ):
        return "mismatch"
    return "complete"


def _record(
    asset: SymbolAsset,
    prompt: str,
    deployment: str,
    raw: bytes | None,
    normalized: bytes,
) -> dict:
    record = {
        "state": "complete",
        "normalized_file": asset.normalized_path.name,
        "prompt": prompt,
        "prompt_version": PROMPT_VERSION,
        "normalization_version": NORMALIZATION_VERSION,
        "deployment": deployment,
        "catalog_digest": CATALOG_DIGEST,
        "normalized_sha256": _sha256(normalized),
    }
    if raw is not None:
        record["raw_file"] = asset.raw_path.name
        record["raw_sha256"] = _sha256(raw)
    return record


def _prepare_manifest(
    output_dir: Path, deployment: str, manifest_path: Path | None
) -> dict:
    manifest = _load_manifest(output_dir, manifest_path)
    manifest.setdefault("assets", {})
    for key, value in (
        ("manifest_version", MANIFEST_VERSION),
        ("prompt_version", PROMPT_VERSION),
        ("normalization_version", NORMALIZATION_VERSION),
        ("deployment", deployment),
        ("catalog_digest", CATALOG_DIGEST),
    ):
        manifest[key] = value
    return manifest


def _deployment_for(generator: ImageGenerator | None, explicit: str | None) -> str:
    if explicit:
        return explicit
    deployment = getattr(generator, "deployment", None)
    if not isinstance(deployment, str) or not deployment:
        raise TypeError("image generator must declare a non-empty deployment")
    return deployment
