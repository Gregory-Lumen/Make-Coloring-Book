"""Command line integration for the birthday lock puzzle components."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
import tempfile
from typing import Iterable

from . import (
    DEFAULT_MANIFEST_PATH,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_PUZZLE_PATH,
    DEFAULT_SYMBOLS_DIR,
)
from .symbols import ImageGenerator


def _image_generator(args: argparse.Namespace) -> ImageGenerator | None:
    if args.fixture_dir or args.offline:
        from .fixture_generator import FixtureGenerator

        fixture_dir = args.fixture_dir.expanduser() if args.fixture_dir else None
        return FixtureGenerator(fixture_dir, args.offline)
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
    from .assets import generate_symbols, regenerate_symbol

    names = _symbol_names(args)
    output = args.output_dir.expanduser()
    generator = _image_generator(args)
    normalized_dir = args.normalized_dir.expanduser() if args.normalized_dir else None
    manifest_path = args.manifest.expanduser() if args.manifest else None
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


def _make_contact_sheet(args: argparse.Namespace) -> int:
    from .assets import generate_contact_sheet

    names = _symbol_names(args)
    target = args.output.expanduser()
    symbols_dir = args.symbols_dir.expanduser()
    manifest_path = args.manifest.expanduser() if args.manifest else None
    if manifest_path is None:
        manifest_path = (
            DEFAULT_MANIFEST_PATH
            if symbols_dir == DEFAULT_SYMBOLS_DIR
            else symbols_dir / "manifest.json"
        )
    generate_contact_sheet(
        symbols_dir,
        target,
        symbols=names,
        columns=args.columns,
        cell_size=args.cell_size,
        normalized_dir=(
            symbols_dir if symbols_dir == DEFAULT_SYMBOLS_DIR else None
        ),
        manifest_path=manifest_path,
        overwrite=args.overwrite,
    )
    print(f"Wrote contact sheet to {target}")
    return 0


def _load_verified_puzzle(args: argparse.Namespace):
    from .assets import verify_symbols
    from .storage import load_puzzle

    puzzle_path = args.puzzle.expanduser()
    puzzle = load_puzzle(puzzle_path)
    symbols_dir = args.symbols_dir.expanduser() if args.symbols_dir else DEFAULT_SYMBOLS_DIR
    manifest_path = (
        args.manifest.expanduser()
        if args.manifest
        else (
            DEFAULT_MANIFEST_PATH
            if symbols_dir == DEFAULT_SYMBOLS_DIR
            else symbols_dir / "manifest.json"
        )
    )
    assets = verify_symbols(
        symbols_dir,
        puzzle.symbol_digits,
        manifest_path=manifest_path,
    )
    return puzzle, symbols_dir, assets


def _verify(args: argparse.Namespace) -> int:
    puzzle, _, _ = _load_verified_puzzle(args)
    print(f"Puzzle is valid: seed {puzzle.seed}, {len(puzzle.locks)} locks")
    return 0


def _build_pdfs(args: argparse.Namespace) -> int:
    from .pdf import (
        LockTagInput,
        SymbolHandoutInput,
        render_lock_tags_pdf,
        render_symbol_handouts_pdf,
    )

    puzzle, _, assets = _load_verified_puzzle(args)
    output = args.output_dir.expanduser()
    lock_pdf = output / "lock-tags.pdf"
    handout_pdf = output / "symbol-handouts.pdf"
    if not args.overwrite and (lock_pdf.exists() or handout_pdf.exists()):
        raise FileExistsError(f"PDF output already exists in {output}; pass --overwrite.")
    output.mkdir(parents=True, exist_ok=True)
    locks = [
        LockTagInput(
            symbols=tuple(assets[name].normalized_path for name in lock.symbols),
            digits=tuple(str(puzzle.symbol_digits[name]) for name in lock.symbols),
        )
        for lock in puzzle.locks
    ]
    from .catalog import CATALOG_IDS

    cards = [
        SymbolHandoutInput(assets[name].normalized_path, str(puzzle.symbol_digits[name]))
        for name in CATALOG_IDS
    ]
    staged: list[tuple[Path, Path]] = []
    backups: list[tuple[Path, Path]] = []
    published: list[Path] = []
    try:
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
        except (OSError, RuntimeError, TypeError, ValueError):
            for destination in published:
                destination.unlink(missing_ok=True)
            for backup, destination in reversed(backups):
                os.replace(backup, destination)
            raise
        for backup, _ in backups:
            backup.unlink(missing_ok=True)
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
    sheet.add_argument("--manifest", type=Path)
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
