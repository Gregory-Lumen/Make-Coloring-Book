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
    assert main(["make-overlay-review", "--output-dir", str(tmp_path)]) == 1
    assert "decoration-only or blank puzzle pieces" in capsys.readouterr().err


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
