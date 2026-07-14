"""Offline integration tests for the birthday lock puzzle commands."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image
from pypdf import PdfReader

from birthday_lock_puzzle.cli import main


def fixture_png() -> bytes:
    image = Image.new("RGB", (32, 32), "white")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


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
    previous_lock_pdf = (output / "lock-tags.pdf").read_bytes()
    previous_handout_pdf = (output / "symbol-handouts.pdf").read_bytes()
    with patch(
        "birthday_lock_puzzle.pdf.render_symbol_handouts_pdf",
        side_effect=RuntimeError("fixture renderer failure"),
    ):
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
                    "--overwrite",
                ]
            )
            == 1
        )
    assert (output / "lock-tags.pdf").read_bytes() == previous_lock_pdf
    assert (output / "symbol-handouts.pdf").read_bytes() == previous_handout_pdf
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


def test_real_generation_path_constructs_image_client_only_on_cache_miss(
    tmp_path: Path,
) -> None:
    symbols = tmp_path / "symbols"
    client = Mock()
    client.generate_image.return_value = fixture_png()
    command = [
        "generate-symbols",
        "--output",
        str(symbols),
        "--symbol",
        "heart",
        "--deployment",
        "fixture-deployment",
    ]
    with patch("client.ImageClient", return_value=client) as image_client:
        assert main(command) == 0
    image_client.assert_called_once_with(deployment="fixture-deployment")
    client.generate_image.assert_called_once()

    with patch("client.ImageClient") as image_client:
        assert main(command) == 0
    image_client.assert_not_called()


def test_cli_reports_missing_image_endpoint_without_traceback(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.delenv("IMAGE_ENDPOINT", raising=False)

    assert (
        main(
            [
                "generate-symbols",
                "--output",
                str(tmp_path / "symbols"),
                "--symbol",
                "heart",
            ]
        )
        == 1
    )

    error = capsys.readouterr().err
    assert "IMAGE_ENDPOINT is required" in error
    assert "Traceback" not in error


def test_cli_reports_malformed_manifest_records_without_traceback(
    tmp_path: Path, capsys
) -> None:
    symbols = tmp_path / "symbols"
    command = [
        "generate-symbols",
        "--output",
        str(symbols),
        "--symbol",
        "heart",
        "--offline",
    ]
    assert main(command) == 0
    manifest_path = symbols / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["assets"]["heart"] = []
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    assert main(command) == 1
    error = capsys.readouterr().err
    assert "must be an object" in error
    assert "Traceback" not in error
