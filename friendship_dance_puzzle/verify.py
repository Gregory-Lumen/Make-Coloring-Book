"""Machine checks for Friendship Dance review packages and PDFs."""
from __future__ import annotations

from dataclasses import dataclass
import csv
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Mapping
import xml.etree.ElementTree as ET

from PIL import Image

from .artifact_io import canonical_json, sha256_bytes


@dataclass(frozen=True)
class VerificationResult:
    ok: bool
    errors: tuple[str, ...] = ()
    details: Mapping[str, Any] = None  # type: ignore[assignment]

    def __bool__(self) -> bool:
        return self.ok


def _result(errors: list[str], details: Mapping[str, Any] | None = None) -> VerificationResult:
    return VerificationResult(not errors, tuple(errors), details or {})


def _bytes(value: Any) -> bytes:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, (str, Path)):
        return Path(value).read_bytes()
    raise TypeError("expected bytes or a file path")


def _read(root: Path, name: str, errors: list[str]) -> bytes:
    path = root / name
    if not path.is_file():
        errors.append(f"missing artifact: {name}")
        return b""
    return path.read_bytes()


def verify_pdf(pdf: Any, *, expected_pages: int = 31) -> VerificationResult:
    """Check page count, A4 landscape geometry, fixed safety text, and PDF readability."""
    errors: list[str] = []
    raw = _bytes(pdf)
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw))
        if len(reader.pages) != expected_pages:
            errors.append(f"expected {expected_pages} pages, got {len(reader.pages)}")
        for index, page in enumerate(reader.pages):
            box = page.mediabox
            width, height = float(box.width), float(box.height)
            if not (height < width and abs(width - 841.8898) < 0.1 and
                    abs(height - 595.2756) < 0.1):
                errors.append(f"page {index + 1} is not landscape A4")
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        if "REFERENCE - NOT TO SCALE - DO NOT CUT" not in text:
            errors.append("reference safety disclaimer is missing")
        if text.count("PRINT AT 100%") != expected_pages - 1:
            errors.append("piece-page print calibration annotations are missing")
        if raw.count(b"/Curve") == 0 and b" c" not in raw:
            errors.append("PDF does not contain a cubic path operator")
    except ImportError:
        errors.append("pypdf is required to verify PDFs")
    except Exception as error:  # pypdf errors are reported, never hidden
        errors.append(f"PDF is unreadable: {error}")
    return _result(errors, {"sha256": sha256_bytes(raw), "bytes": len(raw)})


def verify_geometry_report(report: Any, *, expected_pieces: int = 30,
                           review_digest: str | None = None) -> VerificationResult:
    errors: list[str] = []
    try:
        if isinstance(report, str) and report.lstrip().startswith("{"):
            data = json.loads(report)
        elif isinstance(report, (bytes, bytearray, str, Path)):
            data = json.loads(_bytes(report).decode("utf-8"))
        else:
            data = dict(report)
        if data.get("schema_version") != 1:
            errors.append("geometry report schema is unsupported")
        if data.get("piece_count") != expected_pieces:
            errors.append("geometry report piece count is incorrect")
        if len(data.get("row_major", ())) != expected_pieces:
            errors.append("geometry report row-major index is incomplete")
        if review_digest is not None and data.get("review_digest") != review_digest:
            errors.append("geometry approval is bound to another review")
    except Exception as error:
        errors.append(f"geometry report is invalid: {error}")
        data = {}
    return _result(errors, data)


def verify_package(package: str | Path, *, pdf_name: str = "friendship-dance.pdf",
                   expected_pieces: int = 30) -> VerificationResult:
    """Verify all Gate 4 artifacts and, when present, the published PDF."""
    root = Path(package)
    artifact_root = root / "overlay" if (root / "overlay").is_dir() else root
    errors: list[str] = []
    overlay = _read(artifact_root, "overlay.png", errors)
    svg = _read(artifact_root, "cut-paths.svg", errors)
    heatmap = _read(artifact_root, "content-heatmap.png", errors)
    heat_json = _read(artifact_root, "content-heatmap.json", errors)
    wrong_fit = _read(artifact_root, "wrong-fit.csv", errors)
    report_raw = _read(artifact_root, "geometry-report.json", errors)
    try:
        image = Image.open(io.BytesIO(overlay))
        if image.width < 1000 or image.height < 600:
            errors.append("overlay PNG is not high resolution")
    except Exception as error:
        errors.append(f"overlay PNG is unreadable: {error}")
    try:
        Image.open(io.BytesIO(heatmap)).verify()
    except Exception as error:
        errors.append(f"heatmap PNG is unreadable: {error}")
    ids: set[str] = set()
    try:
        root_xml = ET.fromstring(svg)
        for element in root_xml.iter():
            identifier = element.attrib.get("id")
            if identifier:
                ids.add(identifier)
        if len(ids) != expected_pieces or not all(
                identifier.startswith(("piece-", "P:")) for identifier in ids):
            errors.append("SVG does not contain exactly 30 piece IDs")
        if not any(element.tag.endswith("path") and " C " in
                   f" {element.attrib.get('d', '')} " for element in root_xml.iter()):
            errors.append("SVG cut paths do not contain cubic commands")
    except Exception as error:
        errors.append(f"cut-path SVG is invalid: {error}")
    try:
        data = json.loads(heat_json)
        if data.get("schema_version") != 1 or not isinstance(data.get("cells"), list):
            errors.append("content heatmap JSON has an invalid shape")
        elif len(data["cells"]) != expected_pieces:
            errors.append("content heatmap JSON does not cover all pieces")
    except Exception as error:
        errors.append(f"content heatmap JSON is invalid: {error}")
    try:
        rows = list(csv.DictReader(io.StringIO(wrong_fit.decode("utf-8"))))
        if len(rows) != expected_pieces:
            errors.append("wrong-fit CSV does not contain 30 piece rows")
        if rows and set(rows[0]) != {
                "piece_id", "figure_id", "waste", "nearest_alternatives"}:
            errors.append("wrong-fit CSV has an invalid header")
    except Exception as error:
        errors.append(f"wrong-fit CSV is invalid: {error}")
    try:
        report = json.loads(report_raw)
        if not verify_geometry_report(report, expected_pieces=expected_pieces).ok:
            errors.append("geometry report index is incomplete")
        if report.get("approval") not in {"pending", "approved"}:
            errors.append("geometry report approval is invalid")
    except Exception as error:
        errors.append(f"geometry report is invalid: {error}")
    pdf_path = root / pdf_name
    pdf_result = verify_pdf(pdf_path) if pdf_path.is_file() else None
    if pdf_result and not pdf_result.ok:
        errors.extend(pdf_result.errors)
    details = {"overlay_sha256": sha256_bytes(overlay),
               "geometry_report_sha256": sha256_bytes(report_raw),
               "pdf": pdf_result.details if pdf_result else None}
    return _result(errors, details)


def assert_package(package: str | Path, **kwargs: Any) -> VerificationResult:
    result = verify_package(package, **kwargs)
    if not result.ok:
        raise ValueError("; ".join(result.errors))
    return result


def assert_pdf(pdf: Any, **kwargs: Any) -> VerificationResult:
    result = verify_pdf(pdf, **kwargs)
    if not result.ok:
        raise ValueError("; ".join(result.errors))
    return result


verify_release = verify_package
verify_publication = verify_package
check_package = verify_package
check_pdf = verify_pdf
check_geometry = verify_geometry_report
verify_report = verify_geometry_report
