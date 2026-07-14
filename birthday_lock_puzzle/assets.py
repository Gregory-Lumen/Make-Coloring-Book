"""Manifest-backed symbol asset lifecycle and contact sheets."""

from __future__ import annotations

import json
import os
from io import BytesIO
from pathlib import Path
import tempfile
from typing import Iterable, Sequence

from PIL import Image, ImageDraw, ImageFont, ImageOps
from PIL.PngImagePlugin import PngInfo

from .catalog import CATALOG, CATALOG_DIGEST
from .asset_store import (
    _atomic_write_bytes,
    _asset_paths,
    _deployment_for,
    _load_manifest,
    _prepare_manifest,
    _record,
    _save_manifest,
    _sha256,
    _state,
)
from .symbols import (
    CATALOG_PROMPTS,
    ImageGenerator,
    NORMALIZATION_VERSION,
    PROMPT_VERSION,
    SYMBOL_NAMES,
    build_symbol_prompt,
    make_image_generator,
    normalize_png,
    validate_png_bytes,
)


def _validated_symbols(symbols: Iterable[str]) -> tuple[str, ...]:
    names = tuple(symbols)
    if not names:
        raise ValueError("At least one symbol is required")
    unknown = sorted(set(names) - set(SYMBOL_NAMES))
    if unknown:
        raise ValueError(f"Unknown birthday lock symbol(s): {', '.join(unknown)}")
    if len(set(names)) != len(names):
        raise ValueError("Symbols must be unique")
    return names


def _complete_symbol(
    output_dir: Path,
    symbol: str,
    manifest: dict,
    generator: ImageGenerator | None,
    deployment: str,
    normalized_dir: Path | None,
    manifest_path: Path | None,
) -> None:
    asset = _asset_paths(output_dir, symbol, normalized_dir)
    record = manifest["assets"].get(symbol)
    prompt = build_symbol_prompt(symbol)
    state = _state(asset, record, deployment)
    if state in {"orphan", "mismatch", "corrupt"}:
        if record is None:
            manifest["assets"][symbol] = {"state": state}
        else:
            record["state"] = state
        _save_manifest(output_dir, manifest, manifest_path)
        raise ValueError(
            f"Symbol {symbol!r} has asset state {state}; use regenerate_symbol()"
        )
    if state == "complete":
        return
    if state == "missing":
        if generator is None:
            raise RuntimeError(f"An image generator is required for missing {symbol!r}")
        raw = generator.generate_image(prompt, size="1024x1024")
        validate_png_bytes(raw)
        _atomic_write_bytes(asset.raw_path, raw, overwrite=False)
        record = {
            "state": "raw_only",
            "raw_file": asset.raw_path.name,
            "prompt": prompt,
            "prompt_version": PROMPT_VERSION,
            "normalization_version": NORMALIZATION_VERSION,
            "deployment": deployment,
            "catalog_digest": CATALOG_DIGEST,
            "raw_sha256": _sha256(raw),
        }
        manifest["assets"][symbol] = record
        _save_manifest(output_dir, manifest, manifest_path)
    raw = asset.raw_path.read_bytes()
    normalized = normalize_png(raw)
    _atomic_write_bytes(asset.normalized_path, normalized, overwrite=False)
    manifest["assets"][symbol] = _record(
        asset,
        prompt,
        deployment,
        raw if normalized_dir is None else None,
        normalized,
    )
    try:
        _save_manifest(output_dir, manifest, manifest_path)
    except OSError:
        asset.normalized_path.unlink(missing_ok=True)
        raise


def generate_symbols(
    output_dir: Path | str,
    image_generator: ImageGenerator | None = None,
    symbols: Sequence[str] = SYMBOL_NAMES,
    deployment: str | None = None,
    normalized_dir: Path | str | None = None,
    manifest_path: Path | str | None = None,
) -> dict[str, SymbolAsset]:
    """Ensure assets exist, stopping loudly at the first invalid asset."""
    names = _validated_symbols(symbols)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    normalized_root = Path(normalized_dir) if normalized_dir is not None else None
    manifest_file = Path(manifest_path) if manifest_path is not None else None
    generator = (
        image_generator
        if image_generator is not None
        else make_image_generator(deployment=deployment)
    )
    deployment_name = _deployment_for(generator, deployment)
    manifest = _prepare_manifest(output_dir, deployment_name, manifest_file)
    _save_manifest(output_dir, manifest, manifest_file)
    for symbol in names:
        _complete_symbol(
            output_dir,
            symbol,
            manifest,
            generator,
            deployment_name,
            normalized_root,
            manifest_file,
        )
    return {
        symbol: _asset_paths(output_dir, symbol, normalized_root)
        for symbol in names
    }


def regenerate_symbol(
    output_dir: Path | str,
    symbol: str,
    image_generator: ImageGenerator | None = None,
    deployment: str | None = None,
    normalized_dir: Path | str | None = None,
    manifest_path: Path | str | None = None,
) -> SymbolAsset:
    """Discard one symbol's files and regenerate exactly that symbol."""
    if symbol not in CATALOG_PROMPTS:
        raise ValueError(f"Unknown birthday lock symbol: {symbol!r}")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    normalized_root = Path(normalized_dir) if normalized_dir is not None else None
    manifest_file = Path(manifest_path) if manifest_path is not None else None
    generator = (
        image_generator
        if image_generator is not None
        else make_image_generator(deployment=deployment)
    )
    deployment_name = _deployment_for(generator, deployment)
    asset = _asset_paths(output_dir, symbol, normalized_root)
    with tempfile.TemporaryDirectory(prefix=f".{symbol}.regen-", dir=output_dir) as staging:
        staging_root = Path(staging)
        staged = generate_symbols(
            staging_root,
            generator,
            symbols=(symbol,),
            deployment=deployment_name,
        )[symbol]
        asset.raw_path.parent.mkdir(parents=True, exist_ok=True)
        asset.normalized_path.parent.mkdir(parents=True, exist_ok=True)
        staged_manifest = json.loads(
            (staging_root / "manifest.json").read_text(encoding="utf-8")
        )
        record = dict(staged_manifest["assets"][symbol])
        record["normalized_file"] = asset.normalized_path.name
        if normalized_root is not None:
            record.pop("raw_file", None)
            record.pop("raw_sha256", None)
        manifest = _prepare_manifest(output_dir, deployment_name, manifest_file)
        manifest["assets"][symbol] = record
        backups: list[tuple[Path, Path]] = []
        published: list[Path] = []
        try:
            for target in (asset.raw_path, asset.normalized_path):
                if target.exists():
                    backup = staging_root / f"backup-{len(backups)}-{target.name}"
                    os.replace(target, backup)
                    backups.append((backup, target))
            for source, target in (
                (staged.raw_path, asset.raw_path),
                (staged.normalized_path, asset.normalized_path),
            ):
                os.replace(source, target)
                published.append(target)
            _save_manifest(output_dir, manifest, manifest_file)
        except (OSError, RuntimeError, ValueError):
            for target in published:
                target.unlink(missing_ok=True)
            for backup, target in reversed(backups):
                os.replace(backup, target)
            raise
    return asset


def generate_contact_sheet(
    output_dir: Path | str,
    output_path: Path | str | None = None,
    symbols: Sequence[str] = SYMBOL_NAMES,
    columns: int = 5,
    cell_size: int = 256,
    normalized_dir: Path | str | None = None,
    manifest_path: Path | str | None = None,
    *,
    overwrite: bool = False,
) -> Path:
    """Create a deterministic white contact sheet from normalized assets."""
    if columns < 1 or cell_size < 1:
        raise ValueError("columns and cell_size must be positive")
    output_dir = Path(output_dir)
    normalized_root = Path(normalized_dir) if normalized_dir is not None else None
    manifest_file = Path(manifest_path) if manifest_path is not None else None
    names = _validated_symbols(symbols)
    labels = {item.id: item.label for item in CATALOG}
    font = ImageFont.load_default(size=16)
    label_band = font.getbbox("Ag")[3] - font.getbbox("Ag")[1] + 12
    if cell_size <= label_band + 16:
        raise ValueError("cell_size is too small to display an icon and its label")
    assets = verify_symbols(
        output_dir,
        names,
        normalized_dir=normalized_root,
        manifest_path=manifest_file,
    )
    rows = (len(names) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * cell_size, rows * cell_size), "white")
    for index, symbol in enumerate(names):
        cell_x = (index % columns) * cell_size
        cell_y = (index // columns) * cell_size
        with Image.open(assets[symbol].normalized_path) as image:
            icon = ImageOps.contain(image.convert("RGB"), (cell_size - 16, cell_size - label_band - 16))
            x = cell_x + (cell_size - icon.width) // 2
            y = cell_y + (cell_size - label_band - icon.height) // 2
            sheet.paste(icon, (x, y))
        label = labels[symbol]
        ImageDraw.Draw(sheet).text(
            (
                cell_x + cell_size // 2,
                cell_y + cell_size - label_band // 2,
            ),
            label,
            anchor="mm",
            fill="black",
            font=font,
        )
    destination = Path(output_path) if output_path else output_dir / "contact-sheet.png"
    output = BytesIO()
    metadata = PngInfo()
    metadata.add_text("birthday-lock-puzzle-labels", "\n".join(labels[name] for name in names))
    sheet.save(output, format="PNG", optimize=False, compress_level=9, pnginfo=metadata)
    _atomic_write_bytes(destination, output.getvalue(), overwrite=overwrite)
    return destination


def verify_symbols(
    output_dir: Path | str,
    symbols: Iterable[str] = SYMBOL_NAMES,
    *,
    normalized_dir: Path | str | None = None,
    manifest_path: Path | str | None = None,
) -> dict[str, SymbolAsset]:
    """Validate normalized assets and their manifest records without generating."""
    output_root = Path(output_dir)
    normalized_root = Path(normalized_dir) if normalized_dir is not None else None
    manifest_file = Path(manifest_path) if manifest_path is not None else None
    names = _validated_symbols(symbols)
    manifest = _load_manifest(output_root, manifest_file)
    deployment = manifest.get("deployment")
    assets: dict[str, SymbolAsset] = {}
    for symbol in names:
        asset = _asset_paths(output_root, symbol, normalized_root)
        state = _state(asset, manifest["assets"].get(symbol), deployment)
        if state != "complete":
            raise ValueError(f"Symbol {symbol!r} has asset state {state}")
        assets[symbol] = asset
    return assets


make_symbol_assets = generate_symbols
make_contact_sheet = generate_contact_sheet
create_contact_sheet = generate_contact_sheet
