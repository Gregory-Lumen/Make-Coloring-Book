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

from PIL import Image, UnidentifiedImageError

from .artifact_io import canonical_json, sha256_bytes
from .geometry import geometry_from_dict
from .geometry_validation import (
    nonmate_safety_passes,
    nonmate_safety_rejection_reasons,
    wrong_fit_report,
)
from .render_pdf import CALIBRATION_LENGTH_POINTS
from .manual_h_2_1_approval import manual_override_record


@dataclass(frozen=True)
class VerificationResult:
    ok: bool
    errors: tuple[str, ...] = ()
    details: Mapping[str, Any] | None = None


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
    """Check page count, A4 portrait geometry, fixed safety text, and PDF readability."""
    errors: list[str] = []
    raw = _bytes(pdf)
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
        reader = PdfReader(io.BytesIO(raw))
        if len(reader.pages) != expected_pages:
            errors.append(f"expected {expected_pages} pages, got {len(reader.pages)}")
        for index, page in enumerate(reader.pages):
            box = page.mediabox
            width, height = float(box.width), float(box.height)
            if not (width < height and abs(width - 595.2756) < 0.1 and
                    abs(height - 841.8898) < 0.1):
                errors.append(f"page {index + 1} is not portrait A4")
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        if "REFERENCE - NOT TO SCALE - DO NOT CUT" not in text:
            errors.append("reference safety disclaimer is missing")
        if text.count("PRINT AT 100%") != expected_pages - 1:
            errors.append("piece-page print calibration annotations are missing")
        if raw.count(b"/Curve") == 0 and b" c" not in raw:
            errors.append("PDF does not contain a cubic path operator")
        for index, page in enumerate(reader.pages[1:], 2):
            previous_move: tuple[float, float] | None = None
            has_calibration = False
            for operands, operator in page.get_contents().operations:
                if operator == b"m":
                    previous_move = (float(operands[0]), float(operands[1]))
                elif operator == b"l" and previous_move is not None:
                    end = (float(operands[0]), float(operands[1]))
                    if (
                        abs(previous_move[1] - end[1]) < 0.01
                        and abs(end[0] - previous_move[0] - CALIBRATION_LENGTH_POINTS)
                        < 0.01
                    ):
                        has_calibration = True
                        break
            if not has_calibration:
                errors.append(f"page {index} has no exact 50 mm calibration bar")
    except ImportError:
        errors.append("pypdf is required to verify PDFs")
    except (OSError, PdfReadError, TypeError, ValueError) as error:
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
        if data.get("schema_version") != 2:
            errors.append("geometry report schema is unsupported")
        if data.get("piece_count") != expected_pieces:
            errors.append("geometry report piece count is incorrect")
        if len(data.get("row_major", ())) != expected_pieces:
            errors.append("geometry report row-major index is incomplete")
        if review_digest is not None and data.get("review_digest") != review_digest:
            errors.append("geometry approval is bound to another review")
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as error:
        errors.append(f"geometry report is invalid: {error}")
        data = {}
    return _result(errors, data)


def verify_package(package: str | Path, *, pdf_name: str = "friendship-dance.pdf",
                   expected_pieces: int = 30, expected_interior_edges: int = 49) -> VerificationResult:
    """Verify all Gate 4 artifacts and, when present, the published PDF."""
    root = Path(package)
    artifact_root = root
    errors: list[str] = []
    overlay = _read(artifact_root, "overlay.png", errors)
    svg = _read(artifact_root, "cut-paths.svg", errors)
    heatmap = _read(artifact_root, "content-heatmap.png", errors)
    heat_json = _read(artifact_root, "content-heatmap.json", errors)
    wrong_fit = _read(artifact_root, "wrong-fit.csv", errors)
    report_raw = _read(artifact_root, "geometry-report.json", errors)
    try:
        report_data = json.loads(report_raw)
    except (UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        report_data = {}
    manual_override = manual_override_record(report_data)
    try:
        image = Image.open(io.BytesIO(overlay))
        if image.width < 1000 or image.height < 600:
            errors.append("overlay PNG is not high resolution")
    except (OSError, UnidentifiedImageError) as error:
        errors.append(f"overlay PNG is unreadable: {error}")
    try:
        Image.open(io.BytesIO(heatmap)).verify()
    except (OSError, UnidentifiedImageError) as error:
        errors.append(f"heatmap PNG is unreadable: {error}")
    ids: set[str] = set()
    try:
        root_xml = ET.fromstring(svg)
        for element in root_xml.iter():
            identifier = element.attrib.get("id")
            if identifier:
                ids.add(identifier)
        if len(ids) != expected_pieces or not all(
                identifier.startswith("P:") for identifier in ids):
            errors.append("SVG does not contain exactly 30 piece IDs")
        if not any(element.tag.endswith("path") and " C " in
                   f" {element.attrib.get('d', '')} " for element in root_xml.iter()):
            errors.append("SVG cut paths do not contain cubic commands")
    except (ET.ParseError, UnicodeError) as error:
        errors.append(f"cut-path SVG is invalid: {error}")
    try:
        data = json.loads(heat_json)
        if data.get("schema_version") != 1 or not isinstance(data.get("cells"), list):
            errors.append("content heatmap JSON has an invalid shape")
        elif len(data["cells"]) != expected_pieces:
            errors.append("content heatmap JSON does not cover all pieces")
    except (UnicodeError, json.JSONDecodeError, TypeError, ValueError) as error:
        errors.append(f"content heatmap JSON is invalid: {error}")
    try:
        if manual_override is not None:
            if (
                manual_override.get("edge_id") != "H:2:1"
                or manual_override.get("other_canonical_edges_byte_identical") is not True
                or manual_override.get("piece_traversals_exact_reversals") is not True
                or manual_override.get("approved_candidate_overlay_sha256")
                != sha256_bytes(overlay)
            ):
                errors.append("manual override disclosure is incomplete")
            if report_data.get("wrong_fit", {}).get("global_recalculation_rerun") is not False:
                errors.append("manual override waiver does not disclose skipped global wrong-fit analysis")
        else:
            _verify_wrong_fit_csv(wrong_fit, root, expected_interior_edges, errors)
    except (UnicodeError, csv.Error, TypeError, ValueError) as error:
        errors.append(f"wrong-fit CSV is invalid: {error}")
    try:
        report = report_data
        if not verify_geometry_report(report, expected_pieces=expected_pieces).ok:
            errors.append("geometry report index is incomplete")
        if report.get("approval") not in {"pending", "approved"}:
            errors.append("geometry report approval is invalid")
        if manual_override is None and report.get("wrong_fit", {}).get("unsafe_nonmate_count") != 0:
            errors.append("geometry report contains unsafe nonmate fits")
        if report.get("content_validation", {}).get("valid") is not True:
            errors.append("geometry report content validation is not valid")
    except (UnicodeError, json.JSONDecodeError, TypeError, ValueError) as error:
        errors.append(f"geometry report is invalid: {error}")
    pdf_path = root / pdf_name
    if not pdf_path.is_file():
        errors.append(f"missing artifact: {pdf_name}")
        pdf_result = None
    else:
        pdf_result = verify_pdf(pdf_path)
    if pdf_result is not None and not pdf_result.ok:
        errors.extend(pdf_result.errors)
    details = {"overlay_sha256": sha256_bytes(overlay),
               "geometry_report_sha256": sha256_bytes(report_raw),
               "manual_override": manual_override is not None,
               "pdf": pdf_result.details if pdf_result is not None else None}
    return _result(errors, details)


def _verify_wrong_fit_csv(
    wrong_fit: bytes, root: Path, expected_interior_edges: int, errors: list[str]
) -> None:
    """Recompute only standard codebook geometry; manual overrides carry a human waiver."""
    try:
        rows = list(csv.DictReader(io.StringIO(wrong_fit.decode("utf-8"))))
        if len(rows) != expected_interior_edges:
            errors.append(
                f"wrong-fit CSV does not contain {expected_interior_edges} edge rows"
            )
        if rows and set(rows[0]) != {
                "edge_id", "orientation", "nearest_nonmate_edge_id",
                "rms_mismatch_mm", "contiguous_mismatch_over_6mm_length",
                "rms_margin_mm", "contiguous_mismatch_over_6mm_length_margin_mm",
                "safe_wrong_fit", "rejection_reasons"}:
            errors.append("wrong-fit CSV has an invalid header")
        for row in rows:
            try:
                values = (
                    float(row["rms_mismatch_mm"]),
                    float(row["contiguous_mismatch_over_6mm_length"]),
                )
                passes = nonmate_safety_passes(*values)
                reasons = "|".join(nonmate_safety_rejection_reasons(*values))
                if row["safe_wrong_fit"] != str(passes).lower():
                    errors.append("wrong-fit CSV threshold result does not match displayed metrics")
                if row["rejection_reasons"] != reasons:
                    errors.append("wrong-fit CSV rejection reasons do not match displayed metrics")
                if not passes:
                    errors.append("wrong-fit CSV contains an unsafe compatible nonmate")
            except (KeyError, ValueError):
                errors.append("wrong-fit CSV contains non-numeric physical metrics")
        try:
            geometry = geometry_from_dict(json.loads(_read(root, "geometry.json", errors)))
            report = wrong_fit_report(geometry)
            for row in rows:
                alternatives = [
                    item
                    for other_id, item in report.matrix[row["edge_id"]].items()
                    if other_id != row["edge_id"] and item.comparable
                ]
                expected = min(
                    alternatives,
                    key=lambda item: (
                        min(
                            item.rms_mismatch_mm - report.rms_mismatch_min_mm,
                            item.contiguous_mismatch_over_6mm_length
                            - report.contiguous_mismatch_min_mm,
                        ),
                        item.rms_mismatch_mm,
                        item.edge_b,
                    ),
                )
                if (
                    row["nearest_nonmate_edge_id"] != expected.edge_b
                    or float(row["rms_mismatch_mm"]) != round(expected.rms_mismatch_mm, 6)
                    or float(row["contiguous_mismatch_over_6mm_length"])
                    != round(expected.contiguous_mismatch_over_6mm_length, 6)
                    or row["safe_wrong_fit"] != str(expected.safe_wrong_fit).lower()
                ):
                    errors.append("wrong-fit CSV does not match recomputed geometry safety")
                    break
            if report.unsafe_nonmates:
                errors.append("geometry has unsafe compatible nonmates")
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            errors.append("wrong-fit CSV cannot be recomputed from geometry")
    except (UnicodeError, csv.Error, TypeError, ValueError) as error:
        errors.append(f"wrong-fit CSV is invalid: {error}")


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
