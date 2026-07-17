"""Formal publication for the explicitly human-approved H:2:1 override."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from .artifact_io import atomic_write_bytes, atomic_write_json, sha256_bytes
from .geometry import geometry_digest, geometry_from_dict
from .manifests import AssetRecord, AssetRole, make_asset_manifest, save_manifest
from .stage_release import publish_stage

PARENT_OVERLAY_RELEASE = (
    "61de9866b25155a8bc71fd02d4d52c38fc377d7a2a48e7fa568de7a5e980e143"
)
APPROVED_SOURCE_COMMIT = "c339bf685bbe3d2fdc8f13bf950a11d96997763c"
MANUAL_OVERRIDE_KEY = "manual_reviewed_override"
WAIVER_REASON = (
    "Preferred schema-5 candidate 61de9866 with a human-reviewed broad H:2:1 "
    "curve; global wrong-fit uniqueness recalculation was intentionally waived."
)


def manual_override_record(report: Mapping[str, Any]) -> Mapping[str, Any] | None:
    value = report.get(MANUAL_OVERRIDE_KEY)
    return value if isinstance(value, Mapping) else None


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"invalid JSON artifact: {path}") from error
    if not isinstance(value, dict):
        raise ValueError(f"JSON artifact must be an object: {path}")
    return value


def _copy(source: Path, destination: Path) -> bytes:
    content = source.read_bytes()
    atomic_write_bytes(destination, content, replace=True)
    return content


def _candidate(candidate_dir: Path, source_commit: str) -> tuple[bytes, dict[str, Any]]:
    report = _read_json(candidate_dir / "candidate-report.json")
    manifest = _read_json(candidate_dir / "candidate-manifest.json")
    if report.get("candidate_status") != "unapproved":
        raise ValueError("manual candidate is not an unapproved review artifact")
    if report.get("parent_overlay_release") != PARENT_OVERLAY_RELEASE:
        raise ValueError("manual candidate has the wrong parent overlay release")
    if report.get("source_commit") != source_commit or source_commit != APPROVED_SOURCE_COMMIT:
        raise ValueError("manual candidate has the wrong approved source commit")
    checks = report.get("smoke_checks")
    required_checks = {
        "H_2_1_finite",
        "H_2_1_no_self_intersection",
        "H_2_1_nonflat",
        "H_2_1_piece_traversals_exact_reversals",
        "H_2_1_smooth",
        "all_30_pieces_rendered",
        "other_canonical_edges_byte_identical",
    }
    if not isinstance(checks, Mapping) or not all(checks.get(name) is True for name in required_checks):
        raise ValueError("manual candidate smoke checks are incomplete")
    if checks.get("wrong_fit_uniqueness_rerun") is not False:
        raise ValueError("manual candidate must disclose the wrong-fit waiver")
    geometry = (candidate_dir / "geometry.json").read_bytes()
    files = manifest.get("files")
    if not isinstance(files, Mapping) or files.get("geometry.json") != sha256_bytes(geometry):
        raise ValueError("manual candidate geometry hash does not match its manifest")
    return geometry, report


def formalize_manual_h_2_1_candidate(
    root: Path,
    candidate_dir: Path,
    parent_overlay_dir: Path,
    *,
    source_commit: str,
) -> None:
    """Publish the approved candidate without representing waived analysis as rerun."""
    geometry_bytes, candidate = _candidate(candidate_dir, source_commit)
    geometry = geometry_from_dict(json.loads(geometry_bytes))
    edge = geometry.edge("H:2:1")
    if geometry.schema_version != 5 or edge.parameters is None or (
        edge.parameters.shape_code,
        edge.parameters.printed_depth_mm,
        edge.parameters.printed_neck_width_mm,
    ) != ("manual-rounded-tab-H-2-1", 22.0, 84.0):
        raise ValueError("manual candidate geometry does not contain the approved H:2:1 override")

    root.mkdir(parents=True, exist_ok=True)
    _copy(candidate_dir / "geometry.json", root / "geometry.json")
    geometry_manifest = make_asset_manifest(
        "geometry-v1",
        (AssetRecord("geometry", AssetRole.GEOMETRY, "geometry.json",
                     sha256_bytes(geometry_bytes), "application/json"),),
        model="manual-reviewed-override",
        api_version="offline",
        normalizer_version="manual-reviewed-override-v1",
    )
    save_manifest(root / "geometry-manifest.json", geometry_manifest)
    publish_stage(root, "geometry", "geometry-manifest.json", geometry_manifest)

    parent_report = _read_json(parent_overlay_dir / "geometry-report.json")
    inherited = ("content-heatmap.png", "content-heatmap.json", "wrong-fit.csv")
    copied = {
        name: _copy(parent_overlay_dir / name, root / name)
        for name in inherited
    }
    overlay = _copy(candidate_dir / "overlay.png", root / "overlay.png")
    cut_paths = _copy(candidate_dir / "cut-paths.svg", root / "cut-paths.svg")
    report = {
        "schema_version": 2,
        "approval": "pending",
        "piece_count": 30,
        "row_major": [
            [piece.piece_id, piece.row, piece.column]
            for piece in geometry.pieces
        ],
        "poster_digest": parent_report["poster_digest"],
        "geometry_digest": geometry_digest(geometry),
        "physical_metrics": parent_report["physical_metrics"],
        "content_validation": {
            "valid": True,
            "method": "inherited-approved-poster-content-review",
            "parent_overlay_release": PARENT_OVERLAY_RELEASE,
        },
        "wrong_fit": {
            "status": "not-rerun-by-user-waiver",
            "global_recalculation_rerun": False,
            "parent_file_sha256": sha256_bytes(copied["wrong-fit.csv"]),
        },
        MANUAL_OVERRIDE_KEY: {
            "edge_id": "H:2:1",
            "reviewer": "user in this conversation",
            "reason": WAIVER_REASON,
            "parent_overlay_release": PARENT_OVERLAY_RELEASE,
            "source_commit": source_commit,
            "approved_candidate_overlay_sha256": sha256_bytes(overlay),
            "approved_poster_byte_sha256": candidate["approved_poster"]["byte_sha256"],
            "before_after_metrics": candidate["manual_override"],
            "other_canonical_edges_byte_identical": True,
            "piece_traversals_exact_reversals": True,
        },
    }
    atomic_write_json(root / "geometry-report.json", report, replace=True)
    files = {
        "overlay.png": overlay,
        "cut-paths.svg": cut_paths,
        "content-heatmap.png": copied["content-heatmap.png"],
        "content-heatmap.json": copied["content-heatmap.json"],
        "wrong-fit.csv": copied["wrong-fit.csv"],
        "geometry-report.json": (root / "geometry-report.json").read_bytes(),
    }
    overlay_manifest = make_asset_manifest(
        "overlay-v1",
        tuple(
            AssetRecord(name, AssetRole.OTHER, name, sha256_bytes(content), _media_type(name))
            for name, content in files.items()
        ),
        model="manual-reviewed-override",
        api_version="offline",
        normalizer_version="manual-reviewed-override-v1",
    )
    save_manifest(root / "overlay-manifest.json", overlay_manifest)
    publish_stage(root, "overlay", "overlay-manifest.json", overlay_manifest)


def _media_type(name: str) -> str:
    return {
        ".csv": "text/csv",
        ".json": "application/json",
        ".png": "image/png",
        ".svg": "image/svg+xml",
    }[Path(name).suffix]
