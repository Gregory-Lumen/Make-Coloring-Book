"""Command line integration for the birthday lock puzzle components."""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from io import BytesIO
from pathlib import Path
import tempfile
from typing import Iterable, Protocol

from . import (
    DEFAULT_MANIFEST_PATH,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_PUZZLE_PATH,
    DEFAULT_SYMBOLS_DIR,
)


class ImageGenerator(Protocol):
    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        ...


class _FixtureGenerator:
    """Image generator adapter used by deterministic local fixture runs."""

    deployment = "fixture"

    def __init__(self, fixture_dir: Path | None = None, offline: bool = False) -> None:
        self.fixture_dir = fixture_dir
        self.offline = offline

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        from .symbols import SYMBOL_NAMES

        symbol = next((name for name in SYMBOL_NAMES if name in prompt), None)
        if symbol is None:
            raise ValueError("Could not identify a symbol in the generation prompt.")
        if self.fixture_dir is not None:
            candidates = sorted(
                (
                    path
                    for path in self.fixture_dir.iterdir()
                    if path.is_file()
                    and path.stem.casefold() == symbol.casefold()
                    and path.suffix.casefold() in {".png", ".jpg", ".jpeg"}
                ),
                key=lambda path: path.name.casefold(),
            )
            if not candidates:
                raise FileNotFoundError(f"Fixture image not found for {symbol}: {self.fixture_dir}")
            if len(candidates) > 1:
                raise ValueError(f"Multiple fixture images found for {symbol}: {self.fixture_dir}")
            path = candidates[0]
            data = path.read_bytes()
            if path.suffix.casefold() == ".png":
                return data
            from PIL import Image

            with Image.open(BytesIO(data)) as image:
                converted = BytesIO()
                image.save(converted, format="PNG")
                return converted.getvalue()
        if self.offline:
            return _placeholder(symbol)
        raise RuntimeError("No local image source was configured.")


def _placeholder(symbol: str) -> bytes:
    from PIL import Image, ImageDraw

    digest = hashlib.sha256(symbol.encode()).digest()
    image = Image.new("RGB", (128, 128), tuple(220 + byte % 30 for byte in digest[:3]))
    draw = ImageDraw.Draw(image)
    draw.ellipse((12, 12, 116, 116), outline="black", width=3)
    draw.text((20, 58), symbol.replace("_", " ").title(), fill="black")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _image_generator(args: argparse.Namespace) -> ImageGenerator | None:
    if args.fixture_dir or args.offline:
        return _FixtureGenerator(args.fixture_dir, args.offline)
    from .symbols import make_image_generator

    # LazyImageGenerator imports/constructs ImageClient only on a cache miss.
    return make_image_generator(deployment=args.deployment)


def _symbol_names(args: argparse.Namespace) -> tuple[str, ...]:
    from .symbols import SYMBOL_NAMES

    names = tuple(args.symbol) if args.symbol else SYMBOL_NAMES
    if not names:
        raise ValueError("At least one symbol is required.")
    unknown = sorted(set(names) - set(SYMBOL_NAMES))
    if unknown:
        raise ValueError(f"Unknown birthday lock symbol(s): {', '.join(unknown)}")
    if len(set(names)) != len(names):
        raise ValueError("Symbols must be unique.")
    return names


def _generate_symbols(args: argparse.Namespace) -> int:
    from .symbols import generate_symbols, regenerate_symbol

    names = _symbol_names(args)
    output = args.output_dir.expanduser()
    generator = _image_generator(args)
    normalized_dir = args.normalized_dir
    manifest_path = args.manifest
    if output == DEFAULT_OUTPUT_DIR:
        normalized_dir = normalized_dir or DEFAULT_SYMBOLS_DIR
        manifest_path = manifest_path or DEFAULT_MANIFEST_PATH
    if args.overwrite:
        for name in names:
            regenerate_symbol(
                output,
                name,
                generator,
                deployment=args.deployment,
                normalized_dir=normalized_dir,
                manifest_path=manifest_path,
            )
    else:
        generate_symbols(
            output,
            generator,
            symbols=names,
            deployment=args.deployment,
            normalized_dir=normalized_dir,
            manifest_path=manifest_path,
        )
    print(f"Symbol assets ready in {output}")
    return 0


def _generate_puzzle(args: argparse.Namespace) -> int:
    from .puzzle import build_puzzle
    from .storage import save_puzzle

    puzzle_path = args.output.expanduser()
    puzzle_path.parent.mkdir(parents=True, exist_ok=True)
    puzzle = build_puzzle(args.seed)
    save_puzzle(puzzle_path, puzzle, overwrite=args.overwrite)
    print(f"Wrote puzzle data to {puzzle_path}")
    return 0


def _asset_paths(symbols_dir: Path, names: Iterable[str]) -> dict[str, Path]:
    from .symbols import NORMALIZATION_SIZE, validate_png_bytes

    result: dict[str, Path] = {}
    for name in names:
        path = symbols_dir / f"{name}.png"
        if not path.is_file():
            path = symbols_dir / "normalized" / f"{name}.png"
        if not path.is_file():
            raise FileNotFoundError(f"Missing normalized symbol asset: {path}")
        validate_png_bytes(path.read_bytes())
        from PIL import Image

        with Image.open(path) as image:
            if image.size != NORMALIZATION_SIZE or image.mode != "1":
                raise ValueError(f"Symbol asset is not normalized: {path}")
        result[name] = path
    return result


def _make_contact_sheet(args: argparse.Namespace) -> int:
    from .symbols import generate_contact_sheet

    names = _symbol_names(args)
    target = args.output.expanduser()
    if target.exists() and not args.overwrite:
        raise FileExistsError(f"Contact sheet already exists: {target}; pass --overwrite.")
    generate_contact_sheet(
        args.symbols_dir.expanduser(),
        target,
        symbols=names,
        columns=args.columns,
        cell_size=args.cell_size,
        normalized_dir=(
            args.symbols_dir.expanduser()
            if args.symbols_dir.expanduser() == DEFAULT_SYMBOLS_DIR
            else None
        ),
    )
    print(f"Wrote contact sheet to {target}")
    return 0


def _load_verified_puzzle(args: argparse.Namespace):
    from .assets import verify_symbols
    from .storage import load_puzzle

    puzzle_path = args.puzzle.expanduser()
    puzzle = load_puzzle(puzzle_path)
    symbols_dir = args.symbols_dir.expanduser() if args.symbols_dir else DEFAULT_SYMBOLS_DIR
    manifest_path = args.manifest.expanduser() if args.manifest else symbols_dir / "manifest.json"
    if not manifest_path.is_file() and not args.manifest:
        manifest_path = DEFAULT_MANIFEST_PATH
    verify_symbols(
        symbols_dir,
        puzzle.symbol_digits,
        manifest_path=manifest_path,
    )
    assets = _asset_paths(symbols_dir, puzzle.symbol_digits)
    return puzzle, symbols_dir, assets


def _verify(args: argparse.Namespace) -> int:
    puzzle, _, _ = _load_verified_puzzle(args)
    print(f"Puzzle is valid: seed {puzzle.seed}, {len(puzzle.locks)} locks")
    return 0


def _build_pdfs(args: argparse.Namespace) -> int:
    from .pdf import render_lock_tags_pdf, render_symbol_handouts_pdf

    puzzle, _, assets = _load_verified_puzzle(args)
    output = args.output_dir.expanduser()
    lock_pdf = output / "lock-tags.pdf"
    handout_pdf = output / "symbol-handouts.pdf"
    if not args.overwrite and (lock_pdf.exists() or handout_pdf.exists()):
        raise FileExistsError(f"PDF output already exists in {output}; pass --overwrite.")
    output.mkdir(parents=True, exist_ok=True)
    locks = [
        {
            "symbols": tuple(assets[name] for name in lock.symbols),
            "digits": tuple(str(puzzle.symbol_digits[name]) for name in lock.symbols),
        }
        for lock in puzzle.locks
    ]
    from .catalog import CATALOG_IDS

    cards = [(assets[name], str(puzzle.symbol_digits[name])) for name in CATALOG_IDS]
    staged: list[tuple[Path, Path]] = []
    backups: list[tuple[Path, Path]] = []
    published: list[Path] = []
    try:
        for destination, renderer, records in (
            (lock_pdf, render_lock_tags_pdf, locks),
            (handout_pdf, render_symbol_handouts_pdf, cards),
        ):
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{destination.name}.", suffix=".tmp", dir=output
            )
            os.close(descriptor)
            temporary = Path(temporary_name)
            staged.append((temporary, destination))
            renderer(temporary, records)
        if args.overwrite:
            for _, destination in staged:
                if destination.exists():
                    descriptor, backup_name = tempfile.mkstemp(
                        prefix=f".{destination.name}.", suffix=".bak", dir=output
                    )
                    os.close(descriptor)
                    backup = Path(backup_name)
                    backup.unlink()
                    os.replace(destination, backup)
                    backups.append((backup, destination))
        for temporary, destination in staged:
            if args.overwrite:
                os.replace(temporary, destination)
            else:
                os.link(temporary, destination)
                os.unlink(temporary)
            published.append(destination)
        for backup, _ in backups:
            backup.unlink(missing_ok=True)
    except (OSError, RuntimeError, TypeError, ValueError):
        for destination in published:
            destination.unlink(missing_ok=True)
        for backup, destination in reversed(backups):
            os.replace(backup, destination)
        raise
    finally:
        for temporary, _ in staged:
            temporary.unlink(missing_ok=True)
    print(f"Wrote {lock_pdf} and {handout_pdf}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="birthday-lock-puzzle")
    commands = parser.add_subparsers(dest="command", required=True)

    symbols = commands.add_parser("generate-symbols", help="Generate and cache symbol assets.")
    symbols.add_argument("--output-dir", "--output", type=Path, default=DEFAULT_OUTPUT_DIR)
    symbols.add_argument("--normalized-dir", type=Path)
    symbols.add_argument("--manifest", type=Path)
    symbols.add_argument("--symbol", action="append", help="Target one symbol (repeatable).")
    symbols.add_argument("--fixture-dir", type=Path, help="Use PNG fixtures from this directory.")
    symbols.add_argument("--offline", action="store_true", help="Use deterministic local images.")
    symbols.add_argument("--deployment", default=None)
    symbols.add_argument("--overwrite", action="store_true")
    symbols.set_defaults(handler=_generate_symbols)

    puzzle = commands.add_parser("generate-puzzle", help="Generate and persist a deterministic puzzle.")
    puzzle.add_argument("--output", "--puzzle-path", type=Path, default=DEFAULT_PUZZLE_PATH)
    puzzle.add_argument("--seed", type=int, default=42)
    puzzle.add_argument("--overwrite", action="store_true")
    puzzle.set_defaults(handler=_generate_puzzle)

    sheet = commands.add_parser("make-contact-sheet", help="Build a symbol contact sheet.")
    sheet.add_argument("--symbols-dir", type=Path, default=DEFAULT_SYMBOLS_DIR)
    sheet.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_DIR / "contact-sheet.png")
    sheet.add_argument("--symbol", action="append")
    sheet.add_argument("--columns", type=int, default=5)
    sheet.add_argument("--cell-size", type=int, default=256)
    sheet.add_argument("--overwrite", action="store_true")
    sheet.set_defaults(handler=_make_contact_sheet)

    verify = commands.add_parser("verify", help="Validate persisted puzzle data and assets.")
    verify.add_argument("--puzzle", "--puzzle-path", type=Path, default=DEFAULT_PUZZLE_PATH)
    verify.add_argument("--symbols-dir", type=Path)
    verify.add_argument("--manifest", type=Path)
    verify.set_defaults(handler=_verify)

    pdfs = commands.add_parser("build-pdfs", help="Build lock tags and symbol handouts.")
    pdfs.add_argument("--puzzle", "--puzzle-path", type=Path, default=DEFAULT_PUZZLE_PATH)
    pdfs.add_argument("--symbols-dir", type=Path)
    pdfs.add_argument("--manifest", type=Path)
    pdfs.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    pdfs.add_argument("--overwrite", action="store_true")
    pdfs.set_defaults(handler=_build_pdfs)
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = _parser().parse_args(list(argv) if argv is not None else None)
    try:
        return args.handler(args)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"birthday-lock-puzzle: error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
