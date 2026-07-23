"""Coloring-book maker CLI.

Usage:
    uv run python main.py trip-coloring-book.md
    uv run python main.py trip-coloring-book.md --mode text-only
    uv run python main.py trip-coloring-book.md --mode reference
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from PIL import Image, JpegImagePlugin  # noqa: F401 — registers JPEG encoder for PDF export

from client import ImageClient, VisionClient
from compositor import compose_reference_strip
from parser import Character, parse_spec
from prompt import (
    DESCRIBE_CHARACTER_PROMPT,
    build_character_ref_prompt,
    build_page_prompt,
)


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _hash(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Manifest — tracks input hashes so we can skip unchanged artifacts
# ---------------------------------------------------------------------------

def _load_manifest(output_dir: Path) -> dict:
    path = output_dir / ".manifest.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"characters": {}, "pages": {}}


def _save_manifest(output_dir: Path, manifest: dict) -> None:
    path = output_dir / ".manifest.json"
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# text-only mode (no incremental support — always regenerates)
# ---------------------------------------------------------------------------

def run_text_only(spec_path: Path, output_dir: Path) -> None:
    book = parse_spec(spec_path.read_text(encoding="utf-8"))
    client = ImageClient(background="opaque")
    cmap = book.character_map()

    output_dir.mkdir(parents=True, exist_ok=True)

    for page in book.pages:
        chars = [cmap[n] for n in page.characters]
        prompt = build_page_prompt(book.style, chars, page.scene, mode="text-only")
        size = book.resolve_size(page)
        _log(f"Generating page {page.number} ({size})…")
        image_bytes = client.generate_image(prompt, size=size)
        out = output_dir / f"page-{page.number:02d}.png"
        out.write_bytes(image_bytes)
        _log(f"  → {out}")


# ---------------------------------------------------------------------------
# reference mode (no incremental support — always regenerates pages)
# ---------------------------------------------------------------------------

def run_reference(spec_path: Path, output_dir: Path) -> None:
    book = parse_spec(spec_path.read_text(encoding="utf-8"))
    client = ImageClient(background="opaque")
    cmap = book.character_map()

    output_dir.mkdir(parents=True, exist_ok=True)
    refs_dir = output_dir / "refs"
    refs_dir.mkdir(exist_ok=True)

    char_images = _generate_character_refs(book, client, refs_dir)

    for page in book.pages:
        chars = [cmap[n] for n in page.characters]
        strip = compose_reference_strip(char_images, page.characters)
        prompt = build_page_prompt(book.style, chars, page.scene, mode="reference")
        size = book.resolve_size(page)
        _log(f"Generating page {page.number} ({size}) with reference strip…")
        image_bytes = client.edit_image(strip, prompt, size=size)
        out = output_dir / f"page-{page.number:02d}.png"
        out.write_bytes(image_bytes)
        _log(f"  → {out}")


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _generate_character_refs(
    book, client: ImageClient, refs_dir: Path,
    manifest: dict | None = None, changed_chars: set[str] | None = None,
) -> dict[str, bytes]:
    """Generate per-character reference images, skipping unchanged ones."""
    char_images: dict[str, bytes] = {}
    for char in book.characters:
        ref_path = refs_dir / f"{char.name}.png"
        needs_regen = changed_chars is not None and char.name in changed_chars

        if ref_path.exists() and not needs_regen:
            _log(f"Using cached ref for {char.name}")
            char_images[char.name] = ref_path.read_bytes()
            continue

        prompt = build_character_ref_prompt(book.style, char)
        _log(f"Generating reference for {char.name}…")
        img = client.generate_image(prompt, size="1024x1024")
        ref_path.write_bytes(img)
        char_images[char.name] = img
        _log(f"  → {ref_path}")
    return char_images


def _enrich_character_descriptions(
    book, char_images: dict[str, bytes], vision: VisionClient, refs_dir: Path,
    changed_chars: set[str] | None = None,
) -> dict[str, Character]:
    """Use vision model to extract rich descriptions from reference images."""
    enriched_map: dict[str, Character] = {}
    desc_cache = refs_dir / "enriched_descriptions.json"

    cached: dict[str, str] = {}
    if desc_cache.exists():
        cached = json.loads(desc_cache.read_text(encoding="utf-8"))

    for char in book.characters:
        needs_regen = changed_chars is not None and char.name in changed_chars
        if char.name in cached and not needs_regen:
            _log(f"Using cached enriched description for {char.name}")
            enriched_map[char.name] = Character(name=char.name, description=cached[char.name])
            continue

        _log(f"Extracting enriched description for {char.name}…")
        desc = vision.describe_image(char_images[char.name], DESCRIBE_CHARACTER_PROMPT)
        cached[char.name] = desc
        enriched_map[char.name] = Character(name=char.name, description=desc)
        _log(f"  {char.name}: {desc[:100]}…")

    desc_cache.write_text(json.dumps(cached, indent=2), encoding="utf-8")
    return enriched_map


# ---------------------------------------------------------------------------
# enriched mode — with incremental regeneration
# ---------------------------------------------------------------------------

def run_enriched(spec_path: Path, output_dir: Path) -> None:
    book = parse_spec(spec_path.read_text(encoding="utf-8"))
    image_client = ImageClient(background="opaque")
    vision_client = VisionClient()

    output_dir.mkdir(parents=True, exist_ok=True)
    refs_dir = output_dir / "refs"
    refs_dir.mkdir(exist_ok=True)

    old_manifest = _load_manifest(output_dir)
    new_manifest: dict = {"characters": {}, "pages": {}}

    # --- Phase 1: detect character changes ---
    changed_chars: set[str] = set()
    for char in book.characters:
        char_hash = _hash(book.style, char.name, char.description)
        new_manifest["characters"][char.name] = {"input_hash": char_hash}
        old_hash = old_manifest.get("characters", {}).get(char.name, {}).get("input_hash")
        if char_hash != old_hash:
            changed_chars.add(char.name)

    if changed_chars:
        _log(f"Characters changed: {', '.join(sorted(changed_chars))}")
    else:
        _log("No character changes detected")

    # --- Phase 2: generate/update reference images ---
    char_images = _generate_character_refs(
        book, image_client, refs_dir, new_manifest, changed_chars
    )

    # --- Phase 3: generate/update enriched descriptions ---
    enriched_map = _enrich_character_descriptions(
        book, char_images, vision_client, refs_dir, changed_chars
    )

    # --- Phase 4: generate/update pages ---
    cache_dir = output_dir / ".cache"
    cache_dir.mkdir(exist_ok=True)

    for page in book.pages:
        content_key = _hash(page.scene)
        page_char_hashes = sorted(
            new_manifest["characters"][n]["input_hash"] for n in page.characters
        )
        input_hash = _hash(book.style, page.scene, page.size, *page.characters, *page_char_hashes)
        new_manifest["pages"][content_key] = {
            "input_hash": input_hash,
            "characters": page.characters,
        }

        old_input_hash = old_manifest.get("pages", {}).get(content_key, {}).get("input_hash")
        cached_file = cache_dir / f"{content_key}.png"
        out = output_dir / f"page-{page.number:02d}.png"

        if input_hash == old_input_hash and cached_file.exists():
            _log(f"Page {page.number}: unchanged, reusing cached")
        else:
            chars = [enriched_map[n] for n in page.characters]
            prompt = build_page_prompt(book.style, chars, page.scene, mode="text-only")
            size = book.resolve_size(page)
            reason = "new" if old_input_hash is None else "changed"
            _log(f"Generating page {page.number} ({size}, {reason})…")
            image_bytes = image_client.generate_image(prompt, size=size)
            cached_file.write_bytes(image_bytes)
            _log(f"  → cached as {content_key}")

        # Always copy cache → positional output (handles reordering)
        out.write_bytes(cached_file.read_bytes())

    _save_manifest(output_dir, new_manifest)


# ---------------------------------------------------------------------------
# PDF compilation
# ---------------------------------------------------------------------------

def compile_pdf(output_dir: Path) -> Path:
    """Compile all page PNGs into a single portrait-oriented PDF."""
    page_files = sorted(output_dir.glob("page-*.png"))
    if not page_files:
        raise FileNotFoundError(f"No page-*.png files in {output_dir}")

    images: list[Image.Image] = []
    for pf in page_files:
        with Image.open(pf) as source:
            if source.mode in {"RGBA", "LA"}:
                rgba = source.convert("RGBA")
                white = Image.new("RGBA", rgba.size, "white")
                img = Image.alpha_composite(white, rgba).convert("RGB")
            else:
                img = source.convert("RGB")
        # Rotate landscape images CCW so everything is portrait
        if img.width > img.height:
            img = img.rotate(90, expand=True)
        images.append(img)

    pdf_path = output_dir / f"{output_dir.name}.pdf"
    images[0].save(pdf_path, save_all=True, append_images=images[1:], resolution=150)
    return pdf_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a coloring book from a markdown spec."
    )
    parser.add_argument("spec", type=Path, help="Path to the coloring book .md spec")
    parser.add_argument(
        "--mode",
        choices=["text-only", "reference", "enriched"],
        default="enriched",
        help="Character consistency strategy (default: enriched)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory (default: <spec-stem>/)",
    )
    parser.add_argument(
        "--no-pdf",
        action="store_true",
        help="Skip PDF compilation",
    )
    args = parser.parse_args()

    if not args.spec.exists():
        parser.error(f"Spec file not found: {args.spec}")

    output_dir = args.output_dir or Path(args.spec.stem)

    if args.mode == "text-only":
        run_text_only(args.spec, output_dir)
    elif args.mode == "reference":
        run_reference(args.spec, output_dir)
    else:
        run_enriched(args.spec, output_dir)

    page_count = len(list(output_dir.glob("page-*.png")))

    if not args.no_pdf:
        pdf_path = compile_pdf(output_dir)
        _log(f"PDF: {pdf_path}")

    _log(f"Done! {page_count} pages in {output_dir}/")


if __name__ == "__main__":
    main()
