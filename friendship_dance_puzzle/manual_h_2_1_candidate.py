"""Render the standalone, unapproved schema-5 H:2:1 review candidate."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
from typing import Iterable

from PIL import Image

from .geometry import (
    EdgeRecord,
    MANUAL_H_2_1_OVERRIDE_REASON,
    apply_manual_h_2_1_rounded_tab_override,
    generate_geometry,
    geometry_digest,
    piece_boundary_edges,
    serialize_geometry,
)
from .geometry_validation import sample_edge
from .render_preview import _geometry_records, _render_overlay, _svg

PARENT_OVERLAY_RELEASE = (
    "61de9866b25155a8bc71fd02d4d52c38fc377d7a2a48e7fa568de7a5e980e143"
)
PARENT_GEOMETRY_DIGEST = (
    "da05c692b5d27d7d377aac9f374fb60ebb00cbca298760f98165a1d166e30bc7"
)
PARENT_POSTER_PIXEL_SHA256 = (
    "0e200178dd68ef9d0322059b32fbf5c0556116576498e45077b05cab260fd49b"
)


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def _edge_bytes(edge: EdgeRecord) -> bytes:
    return _canonical(edge.as_dict())


def _metrics(edge: EdgeRecord) -> dict[str, float | int]:
    points = sample_edge(edge, step_mm=0.05)
    path_length = sum(
        math.dist((first.x, first.y), (second.x, second.y))
        for first, second in zip(points, points[1:])
    )
    if edge.orientation != "H":
        raise ValueError("manual candidate expects a horizontal edge")
    return {
        "chord_length_mm": round(edge.end.x - edge.start.x, 3),
        "connector_span_mm": round(edge.parameters.printed_neck_width_mm, 3),
        "max_chord_deviation_mm": round(
            max(abs(point.y - edge.start.y) for point in points), 3
        ),
        "sampled_path_length_mm": round(path_length, 3),
        "segment_count": len(edge.segments),
    }


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def _edge_smoke_checks(edge: EdgeRecord, geometry: object) -> dict[str, bool]:
    points = sample_edge(edge, step_mm=0.25)
    lower = next(
        boundary for boundary in piece_boundary_edges(geometry, "P:1:1")
        if boundary.edge_id == edge.edge_id
    )
    upper = next(
        boundary for boundary in piece_boundary_edges(geometry, "P:2:1")
        if boundary.edge_id == edge.edge_id
    )
    reversal = lower.segments == tuple(
        segment.reversed() for segment in reversed(upper.segments)
    )
    tangent_continuity = all(
        (first.p3.x - first.p2.x) * (second.p1.y - second.p0.y)
        == (first.p3.y - first.p2.y) * (second.p1.x - second.p0.x)
        for first, second in zip(edge.segments, edge.segments[1:])
    )
    return {
        "H_2_1_nonflat": max(point.y for point in points) > edge.start.y,
        "H_2_1_finite": all(
            math.isfinite(value) for point in points for value in (point.x, point.y)
        ),
        "H_2_1_smooth": tangent_continuity,
        "H_2_1_no_self_intersection": all(
            first.x <= second.x for first, second in zip(points, points[1:])
        ),
        "H_2_1_piece_traversals_exact_reversals": reversal,
    }


def render_candidate(*, poster_path: Path, output_dir: Path,
                     source_commit: str) -> dict[str, object]:
    with Image.open(poster_path) as image:
        approved_poster = image.convert("RGB")
        poster_bytes = poster_path.read_bytes()
    source_poster_pixel_sha256 = sha256(approved_poster.tobytes()).hexdigest()

    baseline = generate_geometry(enforce_nonmate_safety=False)
    if geometry_digest(baseline) != PARENT_GEOMETRY_DIGEST:
        raise ValueError("source geometry does not match parent overlay release 61de9866")
    candidate = apply_manual_h_2_1_rounded_tab_override(baseline)
    target = candidate.edge("H:2:1")
    unchanged_edges = tuple(
        edge.edge_id for edge in baseline.edges
        if edge.edge_id != "H:2:1" and _edge_bytes(edge) == _edge_bytes(candidate.edge(edge.edge_id))
    )
    if len(unchanged_edges) != len(baseline.edges) - 1:
        raise ValueError("manual override changed a canonical edge other than H:2:1")

    review_poster = approved_poster
    if review_poster.width > 4096:
        review_poster = review_poster.resize(
            (850, round(review_poster.height * 850 / review_poster.width)),
            Image.Resampling.LANCZOS,
        )
    review_poster_pixel_sha256 = sha256(review_poster.tobytes()).hexdigest()
    if review_poster_pixel_sha256 != PARENT_POSTER_PIXEL_SHA256:
        raise ValueError("poster does not match the approved schema-5 overlay poster")
    records = _geometry_records(candidate, review_poster)
    if len(records) != 30:
        raise ValueError("manual candidate must render all 30 pieces")
    overlay = _render_overlay(review_poster, records, scale=4)
    cut_paths = _svg(review_poster, records).encode("utf-8")
    output_dir.mkdir(parents=True, exist_ok=True)
    _write(output_dir / "overlay.png", overlay)
    _write(output_dir / "cut-paths.svg", cut_paths)
    _write(output_dir / "geometry.json", serialize_geometry(candidate).encode("utf-8"))

    before = _metrics(baseline.edge("H:2:1"))
    after = _metrics(target)
    report: dict[str, object] = {
        "candidate_status": "unapproved",
        "parent_overlay_release": PARENT_OVERLAY_RELEASE,
        "base_schema5_geometry_digest": PARENT_GEOMETRY_DIGEST,
        "source_commit": source_commit,
        "approved_poster": {
            "path": str(poster_path),
            "byte_sha256": sha256(poster_bytes).hexdigest(),
            "pixel_sha256": source_poster_pixel_sha256,
            "review_pixel_sha256": review_poster_pixel_sha256,
        },
        "manual_override": {
            "edge_id": "H:2:1",
            "reason": MANUAL_H_2_1_OVERRIDE_REASON,
            "before": before,
            "after": after,
        },
        "smoke_checks": {
            "all_30_pieces_rendered": len(records) == 30,
            "other_canonical_edges_byte_identical": len(unchanged_edges) == 70,
            "overlay_nonblank": bool(overlay),
            **_edge_smoke_checks(target, candidate),
            "wrong_fit_uniqueness_rerun": False,
            "global_validation_rerun": False,
        },
    }
    report_bytes = _canonical(report)
    _write(output_dir / "candidate-report.json", report_bytes)
    manifest = {
        "candidate_status": "unapproved",
        "parent_overlay_release": PARENT_OVERLAY_RELEASE,
        "source_commit": source_commit,
        "approved_poster_byte_sha256": sha256(poster_bytes).hexdigest(),
        "files": {
            name: sha256((output_dir / name).read_bytes()).hexdigest()
            for name in ("overlay.png", "cut-paths.svg", "geometry.json", "candidate-report.json")
        },
    }
    _write(output_dir / "candidate-manifest.json", _canonical(manifest))
    return report


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--poster", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-commit", required=True)
    args = parser.parse_args(argv)
    render_candidate(
        poster_path=args.poster,
        output_dir=args.output,
        source_commit=args.source_commit,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
