from __future__ import annotations

import hashlib
from io import BytesIO
import json
from pathlib import Path

from PIL import Image
from pypdf import PdfReader

from friendship_dance_puzzle.cli import main
from friendship_dance_puzzle.image_backend import FixtureDanceBackend, LazyAzureImageBackend
from friendship_dance_puzzle.images import (
    occurrence_contact_sheet_bytes,
    occurrence_review_label,
)
from friendship_dance_puzzle.render_pdf import CALIBRATION_LENGTH_POINTS
from friendship_dance_puzzle.spec import build_spec
from friendship_dance_puzzle.verify import verify_package


def _run(root: Path, command: str, *arguments: str) -> None:
    assert main([command, "--output-dir", str(root), *arguments]) == 0


def test_public_cli_enforces_gates_and_replays_deterministically(
    tmp_path: Path, capsys
) -> None:
    _run(tmp_path, "generate-canonicals", "--offline")
    assert not (tmp_path / "occurrence-manifest.json").exists()
    assert main([
        "generate-occurrences", "--offline", "--output-dir", str(tmp_path)
    ]) == 1
    assert "missing approval" in capsys.readouterr().err
    assert main([
        "approve-canonicals", "--output-dir", str(tmp_path)
    ]) == 1
    assert "explicit non-empty --reviewer" in capsys.readouterr().err

    sheet = tmp_path / "canonical-sheet.png"
    approved_sheet = sheet.read_bytes()
    sheet.write_bytes(approved_sheet + b"tampered")
    assert main([
        "approve-canonicals", "--reviewer", "fixture-reviewer",
        "--output-dir", str(tmp_path),
    ]) == 1
    assert "current release" in capsys.readouterr().err
    sheet.write_bytes(approved_sheet)

    _run(tmp_path, "approve-canonicals", "--reviewer", "fixture-reviewer")
    _run(tmp_path, "generate-occurrences", "--offline")
    occurrence_manifest = json.loads((tmp_path / "occurrence-manifest.json").read_text())
    assets_by_number = {
        int(item["asset_id"].split("-")[1]): item
        for item in occurrence_manifest["assets"]
    }
    occurrence_labels = {
        occurrence.occurrence: occurrence_review_label(occurrence)
        for occurrence in build_spec().occurrences
    }
    expected_occurrence_sheet = occurrence_contact_sheet_bytes(
        {
            number: (tmp_path / item["path"]).read_bytes()
            for number, item in assets_by_number.items()
        },
        labels=occurrence_labels,
    )
    assert (tmp_path / "occurrence-sheet.png").read_bytes() == expected_occurrence_sheet
    assert occurrence_labels[3] == "Occurrence 03: Strong (child-15)"
    assert occurrence_labels[6] == "Occurrence 06: Hooray (child-06)"
    (tmp_path / "occurrence-sheet.png").write_bytes(b"stale")
    _run(tmp_path, "make-occurrence-sheet", "--refresh")
    assert (tmp_path / "occurrence-sheet.png").read_bytes() == expected_occurrence_sheet
    _run(tmp_path, "approve-occurrences", "--reviewer", "fixture-reviewer")
    _run(tmp_path, "generate-geometry")
    _run(tmp_path, "compose-poster")
    _run(tmp_path, "generate-geometry", "--refresh")
    _run(tmp_path, "compose-poster", "--refresh")
    _run(tmp_path, "approve-poster", "--reviewer", "fixture-reviewer")
    _run(tmp_path, "make-overlay-review")
    with Image.open(tmp_path / "overlay.png") as overlay:
        colors = {
            color: count
            for count, color in overlay.convert("RGB").getcolors(maxcolors=1_000_000)
        }
    total = sum(colors.values())
    assert colors.get((255, 255, 255), 0) / total > 0.5
    assert colors.get((210, 0, 80), 0) > 0
    assert any(red > green * 1.5 and red > blue * 1.2 for red, green, blue in colors)
    with Image.open(tmp_path / "content-heatmap.png") as heatmap:
        heatmap_colors = heatmap.convert("RGB").getcolors(maxcolors=1_000_000)
    assert heatmap_colors is not None and len(heatmap_colors) > 2
    _run(tmp_path, "approve-overlay", "--reviewer", "fixture-reviewer")
    _run(tmp_path, "build-pdf")
    _run(tmp_path, "verify")

    pdf_path = tmp_path / "friendship-dance.pdf"
    first = pdf_path.read_bytes()
    _run(tmp_path, "build-pdf")
    assert pdf_path.read_bytes() == first
    assert (tmp_path / "published" / "pdf" / "current.json").is_file()

    reader = PdfReader(BytesIO(first))
    assert len(reader.pages) == 31
    for page in reader.pages[1:]:
        operations = page.get_contents().operations
        assert any(operator in {b"W", b"W*"} for _, operator in operations)
        assert any(operator == b"c" for _, operator in operations)
        previous_move = None
        calibration_found = False
        for operands, operator in operations:
            if operator == b"m":
                previous_move = (float(operands[0]), float(operands[1]))
            elif operator == b"l" and previous_move is not None:
                end = (float(operands[0]), float(operands[1]))
                calibration_found |= (
                    abs(previous_move[1] - end[1]) < 0.01
                    and abs(
                        end[0] - previous_move[0] - CALIBRATION_LENGTH_POINTS
                    ) < 0.01
                )
        assert calibration_found
        image_matrices = [
            tuple(float(value) for value in operands)
            for operands, operator in operations
            if operator == b"cm"
            and len(operands) == 6
            and float(operands[0]) > 0
            and float(operands[3]) > 0
        ]
        assert all(matrix[0] > 0 and matrix[3] > 0 for matrix in image_matrices)

    heatmap = json.loads((tmp_path / "content-heatmap.json").read_text())
    assert heatmap["valid"]
    assert len(heatmap["cells"]) == 30
    assert min(item["primary_ink_pixels"] for item in heatmap["cells"]) > 0
    wrong_fit_rows = (tmp_path / "wrong-fit.csv").read_text().splitlines()
    assert len(wrong_fit_rows) == 50
    assert hashlib.sha256(first).hexdigest() == hashlib.sha256(
        pdf_path.read_bytes()
    ).hexdigest()

    wrong_fit_path = tmp_path / "wrong-fit.csv"
    original_wrong_fit = wrong_fit_path.read_text()
    wrong_fit_path.write_text(original_wrong_fit.replace(",true,", ",false,", 1))
    package_result = verify_package(tmp_path)
    assert not package_result.ok
    assert any("wrong-fit CSV" in error for error in package_result.errors)
    wrong_fit_path.write_text(original_wrong_fit)

    pdf_path.write_bytes(first[: len(first) // 2])
    package_result = verify_package(tmp_path)
    assert not package_result.ok
    assert any("PDF is unreadable" in error for error in package_result.errors)
    assert main(["verify", "--output-dir", str(tmp_path)]) == 1
    pdf_path.write_bytes(first)


def test_public_cli_retains_raw_canonical_responses(tmp_path: Path, monkeypatch, capsys) -> None:
    class DistinctSourceBackend(FixtureDanceBackend):
        def __init__(self) -> None:
            self.generated = 0
            self.provider_outputs: list[bytes] = []

        def generate_image(self, prompt: str, size: str = "1024x1536") -> bytes:
            self.generated += 1
            with Image.open(BytesIO(super().generate_image(prompt, size))) as source:
                image = source.convert("RGBA")
            image.putpixel((0, 0), (200, 200, 200, 255))
            stream = BytesIO()
            image.save(stream, format="PNG")
            response = stream.getvalue()
            self.provider_outputs.append(response)
            return response

    backend = DistinctSourceBackend()
    monkeypatch.setattr("friendship_dance_puzzle.cli._image_backend", lambda args: backend)

    _run(tmp_path, "generate-canonicals", "--online")

    cache = json.loads((tmp_path / "images" / "manifest.json").read_text(encoding="utf-8"))
    assert len(cache["candidates"]) == 9
    for record in cache["candidates"].values():
        raw_path = tmp_path / "images" / "raw" / "candidates" / record["raw_path"]
        raw = raw_path.read_bytes()
        normalized = (tmp_path / "images" / "candidates" / record["path"]).read_bytes()
        assert raw_path.name == record["raw_path"]
        assert hashlib.sha256(raw).hexdigest() == record["raw_sha256"]
        assert raw in backend.provider_outputs
        assert raw != normalized
    assert not any(
        path.name == "raw"
        for path in (tmp_path / "published" / "canonicals").rglob("*")
    )

    legacy_root = tmp_path / "legacy"
    (legacy_root / "images").mkdir(parents=True)
    (legacy_root / "images" / "manifest.json").write_text(
        '{"schema_version":1}', encoding="utf-8"
    )
    assert main([
        "generate-canonicals", "--online", "--output-dir", str(legacy_root)
    ]) == 1
    assert "unsupported dance image manifest" in capsys.readouterr().err
    assert backend.generated == 9


def test_azure_adapter_identity_and_single_edit_reference(monkeypatch) -> None:
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    class Client:
        def edit_image(self, *args, **kwargs):
            calls.append((args, kwargs))
            return b"edited"

    monkeypatch.setenv("IMAGE_ENDPOINT", "https://example.invalid/images")
    backend = LazyAzureImageBackend(
        factory=Client,
        deployment="fixture-deployment",
        api_version="generation-v1",
        edits_api_version="edits-v2",
    )

    assert backend.edit_image(b"one-reference", "edit prompt") == b"edited"
    assert calls == [
        ((b"one-reference", "edit prompt"), {"size": "1024x1536"})
    ]
    assert backend.identity.provider == "azure-ai-foundry"
    assert backend.identity.api_version == "generation-v1"
    assert backend.identity.edits_api_version == "edits-v2"
    assert backend.identity.endpoint_fingerprint
