"""Physical content and wrong-fit reports for Gate 4 review."""

from __future__ import annotations

from dataclasses import dataclass
import csv
from io import BytesIO, StringIO
import math
from typing import Any, Iterable, Sequence

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .artifact_io import canonical_json
from .geometry_validation import wrong_fit_report

MIN_PRIMARY_INK_PIXELS = 16
PATH_CLEARANCE_MM = 10.0


@dataclass(frozen=True)
class ReviewReports:
    heatmap_png: bytes
    heatmap_json: str
    wrong_fit_csv: str
    geometry_report: str


def _mask_image(
    size: tuple[int, int], masks: Iterable[Any], scale: float, *, primary: bool
) -> Image.Image:
    image = Image.new("L", size, 0)
    draw = ImageDraw.Draw(image)
    for mask in masks:
        if bool(mask.primary) is not primary:
            continue
        rect = mask.rect
        draw.rectangle(
            (
                math.floor(rect.x_mm * scale),
                math.floor(rect.y_mm * scale),
                math.ceil(rect.right_mm * scale),
                math.ceil(rect.bottom_mm * scale),
            ),
            fill=255,
        )
    return image


def _count_white(image: Image.Image) -> int:
    return image.histogram()[255]


def _piece_content(
    poster: Image.Image,
    pieces: Sequence[Any],
    masks: Sequence[Any],
    scale: float,
) -> tuple[list[dict[str, Any]], Image.Image]:
    ink = poster.convert("L").point(lambda value: 255 if value < 128 else 0)
    primary = _mask_image(poster.size, masks, scale, primary=True)
    secondary = _mask_image(poster.size, masks, scale, primary=False)
    heatmap = Image.new("RGB", poster.size, (255, 255, 255))
    heatmap_draw = ImageDraw.Draw(heatmap)
    rows: list[dict[str, Any]] = []
    kernel = max(3, round(2 * PATH_CLEARANCE_MM * scale) | 1)

    for piece in sorted(pieces, key=lambda item: (item.row, item.column, item.piece_id)):
        polygon = piece.sampled_points(max_step=0.5 * scale)
        bounds = piece.path.bounds()
        box = (
            max(0, math.floor(bounds[0])),
            max(0, math.floor(bounds[1])),
            min(poster.width, math.ceil(bounds[2]) + 1),
            min(poster.height, math.ceil(bounds[3]) + 1),
        )
        local = Image.new("L", (box[2] - box[0], box[3] - box[1]), 0)
        local_polygon = [(round(x - box[0]), round(y - box[1])) for x, y in polygon]
        ImageDraw.Draw(local).polygon(local_polygon, fill=255)
        core = local.filter(ImageFilter.MinFilter(kernel))
        local_ink = ink.crop(box)
        core_ink = ImageChops.multiply(core, local_ink)
        primary_ink = _count_white(
            ImageChops.multiply(core_ink, primary.crop(box))
        )
        secondary_ink = _count_white(
            ImageChops.multiply(core_ink, secondary.crop(box))
        )
        total_ink = _count_white(core_ink)
        valid = primary_ink >= MIN_PRIMARY_INK_PIXELS
        rows.append(
            {
                "piece_id": piece.piece_id,
                "row": piece.row,
                "column": piece.column,
                "bounds_mm": [round(value / scale, 4) for value in bounds],
                "primary_ink_pixels": primary_ink,
                "secondary_ink_pixels": secondary_ink,
                "total_ink_pixels": total_ink,
                "valid": valid,
            }
        )
        ratio = min(1.0, primary_ink / 1000)
        color = (255, round(245 - 115 * ratio), round(255 - 25 * ratio))
        heatmap_draw.polygon(polygon, fill=color, outline=(150, 0, 90))
        heatmap_draw.text(
            (round(bounds[0] + 6), round(bounds[1] + 6)),
            piece.piece_id,
            fill=(60, 0, 40),
        )
    legend = (
        (10, 10, 210, 45),
        "Primary content: light -> strong",
    )
    heatmap_draw.rectangle(legend[0], fill=(255, 255, 255), outline=(150, 0, 90))
    heatmap_draw.text((18, 20), legend[1], fill=(60, 0, 40))
    return rows, heatmap


def _png(image: Image.Image, scale: int) -> bytes:
    if scale != 1:
        image = image.resize(
            (image.width * scale, image.height * scale), Image.Resampling.NEAREST
        )
    output = BytesIO()
    image.save(output, "PNG", optimize=False, compress_level=9)
    return output.getvalue()


def _wrong_fit_csv(geometry: Any) -> tuple[str, dict[str, Any]]:
    report = wrong_fit_report(geometry)
    output = StringIO()
    fields = (
        "edge_id",
        "orientation",
        "nearest_nonmate_edge_id",
        "rms_mismatch_mm",
        "contiguous_mismatch_over_6mm_length",
        "rms_margin_mm",
        "contiguous_mismatch_over_6mm_length_margin_mm",
        "safe_wrong_fit",
        "rejection_reasons",
    )
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    edges = {edge.edge_id: edge for edge in geometry.interior_edges}
    for edge_id in report.edge_ids:
        alternatives = [
            result
            for other_id, result in report.matrix[edge_id].items()
            if other_id != edge_id and result.comparable
        ]
        if not alternatives:
            raise ValueError(
                f"edge {edge_id} has no compatible nonmate for wrong-fit review"
            )
        nearest = min(
            alternatives,
            key=lambda result: (
                min(
                    result.rms_mismatch_mm - report.rms_mismatch_min_mm,
                    result.contiguous_mismatch_over_6mm_length
                    - report.contiguous_mismatch_min_mm,
                ),
                result.rms_mismatch_mm,
                result.edge_b,
            ),
        )
        writer.writerow(
            {
                "edge_id": edge_id,
                "orientation": edges[edge_id].orientation,
                "nearest_nonmate_edge_id": nearest.edge_b,
                "rms_mismatch_mm": f"{nearest.rms_mismatch_mm:.6f}",
                "contiguous_mismatch_over_6mm_length": (
                    f"{nearest.contiguous_mismatch_over_6mm_length:.6f}"
                ),
                "rms_margin_mm": (
                    f"{nearest.rms_mismatch_mm - report.rms_mismatch_min_mm:.6f}"
                ),
                "contiguous_mismatch_over_6mm_length_margin_mm": (
                    f"{nearest.contiguous_mismatch_over_6mm_length - report.contiguous_mismatch_min_mm:.6f}"
                ),
                "safe_wrong_fit": str(nearest.safe_wrong_fit).lower(),
                "rejection_reasons": "|".join(nearest.rejection_reasons),
            }
        )
    summary = {
        "sample_step_mm": report.sample_step_mm,
        "minimum_rms_mismatch_mm": report.rms_mismatch_min_mm,
        "normal_mismatch_threshold_mm": report.normal_mismatch_threshold_mm,
        "minimum_contiguous_mismatch_over_6mm_length": report.contiguous_mismatch_min_mm,
        "unsafe_nonmate_count": len(report.unsafe_nonmates),
    }
    return output.getvalue(), summary


def build_review_reports(
    poster: Image.Image,
    pieces: Sequence[Any],
    geometry: Any,
    semantic_masks: Sequence[Any],
    *,
    poster_digest: str,
    geometry_digest: str,
    heatmap_scale: int,
) -> ReviewReports:
    coordinate_scale = poster.width / geometry.page_width_mm
    rows, heatmap = _piece_content(poster, pieces, semantic_masks, coordinate_scale)
    invalid = [row["piece_id"] for row in rows if not row["valid"]]
    wrong_fit_csv, wrong_fit = _wrong_fit_csv(geometry)
    if wrong_fit["unsafe_nonmate_count"]:
        raise ValueError("geometry has compatible nonmates below printed safety margins")
    if invalid:
        raise ValueError(
            "poster has decoration-only or blank puzzle pieces: " + ", ".join(invalid)
        )
    heatmap_json = canonical_json(
        {
            "schema_version": 1,
            "poster_digest": poster_digest,
            "geometry_digest": geometry_digest,
            "method": "sampled-raster-primary-ink",
            "sample_mm_per_pixel": 1 / coordinate_scale,
            "path_clearance_mm": PATH_CLEARANCE_MM,
            "minimum_primary_ink_pixels": MIN_PRIMARY_INK_PIXELS,
            "valid": True,
            "cells": rows,
        }
    )
    geometry_report = canonical_json(
        {
            "schema_version": 2,
            "approval": "pending",
            "poster_digest": poster_digest,
            "geometry_digest": geometry_digest,
            "piece_count": len(pieces),
            "row_major": [
                [piece.piece_id, piece.row, piece.column]
                for piece in sorted(
                    pieces, key=lambda item: (item.row, item.column, item.piece_id)
                )
            ],
            "bounds": {piece.piece_id: piece.path.bounds() for piece in pieces},
            "topology_authority": "algebraic shared edge records",
            "sampled_checks": "approximate at declared tolerance",
            "content_validation": {
                "valid": True,
                "invalid_piece_ids": [],
                "method": "sampled-raster-primary-ink",
            },
            "wrong_fit": wrong_fit,
            "physical_metrics": {
                "units": "mm",
                "common_scale_mm_per_unit": geometry.scale_mm_per_unit,
                "printed_depth_mm": _summary(
                    [edge.parameters.printed_depth_mm for edge in geometry.interior_edges]
                ),
                "schema4_depth_mm": _summary(
                    [edge.parameters.legacy_printed_depth_mm for edge in geometry.interior_edges]
                ),
                "printed_neck_width_mm": _summary(
                    [edge.parameters.printed_neck_width_mm for edge in geometry.interior_edges]
                ),
                "minimum_curvature_radius_mm": min(
                    edge.parameters.min_curvature_radius_mm
                    for edge in geometry.interior_edges
                ),
                "depth_multiplier": 2.0,
                "broad_neck_ratio_minimum": 0.30,
                "a4_portrait_envelope_mm": [200.0, 273.0],
            },
        }
    )
    return ReviewReports(
        _png(heatmap, heatmap_scale),
        heatmap_json,
        wrong_fit_csv,
        geometry_report,
    )


def _summary(values: Sequence[float]) -> dict[str, float]:
    ordered = sorted(values)
    middle = len(ordered) // 2
    median = (
        ordered[middle]
        if len(ordered) % 2
        else (ordered[middle - 1] + ordered[middle]) / 2
    )
    return {"min": min(ordered), "median": median, "max": max(ordered)}
