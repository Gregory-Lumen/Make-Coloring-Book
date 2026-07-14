"""Offline integration tests for the birthday lock puzzle commands."""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from pypdf import PdfReader

from birthday_lock_puzzle.cli import main


def test_existing_coloring_book_entrypoint_remains_importable() -> None:
    import main as coloring_book_main

    assert callable(coloring_book_main.main)


def test_offline_pipeline_builds_valid_pdfs(tmp_path: Path) -> None:
    output = tmp_path / "puzzle"
    symbols = output / "symbols"
    assert main(["generate-symbols", "--output", str(symbols), "--offline"]) == 0
    puzzle = output / "puzzle.json"
    assert (
        main(
            [
                "generate-puzzle",
                "--output",
                str(puzzle),
            ]
        )
        == 0
    )
    assert main(["verify", "--puzzle", str(puzzle), "--symbols-dir", str(symbols)]) == 0
    assert (
        main(
            [
                "make-contact-sheet",
                "--symbols-dir",
                str(symbols),
                "--output",
                str(output / "contact-sheet.png"),
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "build-pdfs",
                "--puzzle",
                str(puzzle),
                "--symbols-dir",
                str(symbols),
                "--output-dir",
                str(output),
            ]
        )
        == 0
    )
    assert len(PdfReader(str(output / "lock-tags.pdf")).pages) == 10
    assert len(PdfReader(str(output / "symbol-handouts.pdf")).pages) == 3
    normalized = symbols / "normalized" / "heart.png"
    normalized.write_bytes(normalized.read_bytes() + b"tampered")
    assert main(["verify", "--puzzle", str(puzzle), "--symbols-dir", str(symbols)]) == 1


def test_fixture_symbols_are_copied_without_azure(tmp_path: Path) -> None:
    fixture = tmp_path / "fixtures"
    fixture.mkdir()
    Image.new("RGB", (24, 24), "white").save(fixture / "cake.png")
    symbols = tmp_path / "symbols"
    assert (
        main(
            [
                "generate-symbols",
                "--output",
                str(symbols),
                "--symbol",
                "cake",
                "--fixture-dir",
                str(fixture),
            ]
        )
        == 0
    )
    assert (symbols / "raw" / "cake.png").read_bytes() == (fixture / "cake.png").read_bytes()
    assert (symbols / "normalized" / "cake.png").is_file()


def test_build_pdfs_requires_persisted_valid_puzzle(tmp_path: Path, capsys) -> None:
    puzzle = tmp_path / "puzzle.json"
    puzzle.write_text("not json", encoding="utf-8")
    assert main(["build-pdfs", "--puzzle", str(puzzle)]) == 1
    assert "stored puzzle" in capsys.readouterr().err
