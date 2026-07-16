"""Declared-tolerance validation and wrong-fit diagnostics for puzzle geometry."""
from __future__ import annotations
from dataclasses import dataclass
import math
from typing import Any, Iterable
from .geometry import (
    DEPTH_MULTIPLIER,
    MIN_BROAD_NECK_RATIO,
    SCHEMA_VERSION,
    NONMATE_CONTIGUOUS_MISMATCH_MIN_MM, NONMATE_NORMAL_MISMATCH_MIN_MM,
    NONMATE_RMS_MIN_MM, SAMPLE_STEP_MM, CubicSegment, EdgeRecord, Point, PuzzleGeometry,
    piece_boundary_edges, piece_bounds, reverse_edge,
)
from .dimensions import (
    PIECE_AREA_HEIGHT_MM,
    PIECE_AREA_WIDTH_MM,
    PUZZLE_COLUMNS,
    PUZZLE_ROWS,
)
class GeometryValidationError(ValueError):
    """Raised only when strict validation is explicitly requested."""
@dataclass(frozen=True)
class ValidationIssue:
    code: str
    message: str
@dataclass(frozen=True)
class GeometryValidationReport:
    valid: bool
    issues: tuple[ValidationIssue, ...] = ()
    sampled_step_mm: float = SAMPLE_STEP_MM
    checks: tuple[str, ...] = ()
    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        return self.issues
    @property
    def ok(self) -> bool:
        return self.valid
    def raise_if_invalid(self) -> None:
        if not self.valid:
            raise GeometryValidationError("; ".join(item.message for item in self.issues))
def _lerp(a: Point, b: Point, t: float) -> Point:
    return Point(a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t)
def _segment_points(segment: CubicSegment, step: float) -> list[Point]:
    control_lengths = (
        _distance(segment.p0, segment.p1),
        _distance(segment.p1, segment.p2),
        _distance(segment.p2, segment.p3),
    )
    count = max(1, math.ceil(3 * max(control_lengths) / step))
    return [segment.point(index / count) for index in range(count + 1)]
def sample_edge(edge: EdgeRecord, step_mm: float = SAMPLE_STEP_MM) -> tuple[Point, ...]:
    """Sample cubic paths at no more than the declared chord-length interval."""
    if step_mm <= 0:
        raise ValueError("sample step must be positive")
    result: list[Point] = []
    for segment in edge.segments:
        samples = _segment_points(segment, step_mm)
        result.extend(samples if not result else samples[1:])
    return tuple(result)
def _distance(a: Point, b: Point) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)
def _signed_polygon_area(points: Iterable[Point]) -> float:
    values = tuple(points)
    return sum(a.x * b.y - b.x * a.y for a, b in
               zip(values, values[1:] + values[:1])) / 2
def _cross(a: Point, b: Point, c: Point) -> float:
    return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)
def _proper_intersection(a: Point, b: Point, c: Point, d: Point) -> bool:
    eps = 1e-7
    return (_cross(a, b, c) * _cross(a, b, d) < -eps and
            _cross(c, d, a) * _cross(c, d, b) < -eps)
def _piece_points(geometry: PuzzleGeometry, piece_id: str,
                  step_mm: float = SAMPLE_STEP_MM) -> tuple[Point, ...]:
    piece = next(item for item in geometry.pieces if item.piece_id == piece_id)
    paths: list[Point] = []
    for index, edge_id in enumerate(piece.edge_ids):
        edge = geometry.edge(edge_id)
        path = sample_edge(edge, step_mm)
        if index in (2, 3):
            path = tuple(reversed(path))
        paths.extend(path if not paths else path[1:])
    if paths and _distance(paths[0], paths[-1]) > 1e-8:
        paths.append(paths[0])
    return tuple(paths)
def _self_intersects(points: tuple[Point, ...]) -> bool:
    for left in range(len(points) - 1):
        for right in range(left + 2, len(points) - 1):
            if left == 0 and right == len(points) - 2:
                continue
            if _proper_intersection(points[left], points[left + 1],
                                    points[right], points[right + 1]):
                return True
    return False
def _shapely_checks(polygons: dict[str, tuple[Point, ...]]) -> list[ValidationIssue]:
    """Use Shapely only for sampled, tolerance-boundary checks."""
    try:
        from shapely.geometry import Polygon
        from shapely.errors import GEOSException
    except ImportError:
        return []
    issues: list[ValidationIssue] = []
    shapes = {key: Polygon((point.x, point.y) for point in value)
              for key, value in polygons.items()}
    for key, shape in shapes.items():
        if not shape.is_valid:
            issues.append(ValidationIssue("self-intersection", f"{key} sampled polygon is invalid"))
        if shape.area <= 1.0:
            issues.append(ValidationIssue("area", f"{key} sampled polygon has negligible area"))
    ids = tuple(shapes)
    for left, first in enumerate(ids):
        for second in ids[left + 1:]:
            first_bounds = shapes[first].bounds
            second_bounds = shapes[second].bounds
            if (
                min(first_bounds[2], second_bounds[2])
                <= max(first_bounds[0], second_bounds[0])
                or min(first_bounds[3], second_bounds[3])
                <= max(first_bounds[1], second_bounds[1])
            ):
                continue
            try:
                overlap = shapes[first].intersection(shapes[second]).area
            except GEOSException:
                issues.append(ValidationIssue(
                    "union-overlap",
                    f"{first} and {second} cannot be evaluated at the declared tolerance",
                ))
                continue
            if overlap > 0.01:
                issues.append(ValidationIssue("overlap", f"{first} overlaps {second}"))
    return issues
def validate_geometry(geometry: PuzzleGeometry, *, strict: bool = False,
                      raise_on_error: bool | None = None,
                      sample_step_mm: float = SAMPLE_STEP_MM) -> GeometryValidationReport:
    """Validate exact topology first, then sampled geometry at a declared tolerance."""
    issues: list[ValidationIssue] = []
    checks = ["topology", "reversal", "quantization", "piece-envelope", "closure",
              "self-intersection", "union-overlap", "area"]
    if geometry.schema_version != SCHEMA_VERSION:
        issues.append(ValidationIssue("schema", "geometry schema version is stale"))
    if (geometry.columns, geometry.rows) != (PUZZLE_COLUMNS, PUZZLE_ROWS):
        issues.append(ValidationIssue("grid", "geometry must be a 5-column by 6-row grid"))
    if len(geometry.pieces) != 30:
        issues.append(ValidationIssue("pieces", "geometry must contain exactly 30 pieces"))
    if len(geometry.interior_edges) != 49 or len(geometry.exterior_edges) != 22:
        issues.append(ValidationIssue("edges", "geometry must contain 49 interior and 22 exterior edges"))
    if not 0 < geometry.scale_mm_per_unit <= 1.0:
        issues.append(ValidationIssue("scale", "geometry requires one positive global physical scale"))
    if geometry.page_width_mm >= geometry.page_height_mm:
        issues.append(ValidationIssue("scene", "geometry must cover the portrait poster scene"))
    if len(set(geometry.piece_ids)) != len(geometry.pieces) or len(set(geometry.edge_ids)) != len(geometry.edges):
        issues.append(ValidationIssue("identifiers", "piece and edge identifiers must be unique"))
    pieces_by_id = {piece.piece_id: piece for piece in geometry.pieces}
    edges_by_id = {edge.edge_id: edge for edge in geometry.edges}
    references: dict[str, list[str]] = {edge_id: [] for edge_id in edges_by_id}
    for piece in geometry.pieces:
        if not piece.piece_id == f"P:{piece.row}:{piece.column}":
            issues.append(ValidationIssue("piece-id", f"unexpected piece identifier {piece.piece_id}"))
        if any(abs(value * 100 - round(value * 100)) > 1e-7
               for value in (piece.top_left.x, piece.top_left.y)):
            issues.append(ValidationIssue("quantization", f"{piece.piece_id} is not quantized to 0.01mm"))
        for edge_id in piece.edge_ids:
            if edge_id in references:
                references[edge_id].append(piece.piece_id)
    for edge in geometry.edges:
        if edge.interior:
            if not edge.parameters or edge.parameters.polarity not in (-1, 1):
                issues.append(ValidationIssue("connector", f"{edge.edge_id} lacks a polarity"))
            if edge.piece_a is None or edge.piece_b is None:
                issues.append(ValidationIssue("topology", f"{edge.edge_id} lacks two neighbors"))
            elif edge.parameters:
                parameters = edge.parameters
                edge_length = _distance(edge.start, edge.end)
                ranges = ((parameters.neck_width_mm, edge_length * MIN_BROAD_NECK_RATIO, edge_length, "neck"),
                          (parameters.depth_mm, 0.5, 30.0, "depth"),
                          (parameters.bulb_radius_mm, 3.0, edge_length, "radius"))
                for value, lower, upper, label in ranges:
                    if not lower <= value <= upper:
                        issues.append(ValidationIssue("connector",
                                                      f"{edge.edge_id} {label} is outside physical targets"))
                if parameters.bulb_width_mm <= parameters.neck_width_mm:
                    issues.append(ValidationIssue("connector",
                                                  f"{edge.edge_id} bulb must be wider than its neck"))
                if parameters.printed_depth_mm < DEPTH_MULTIPLIER * 0.5 - 0.01:
                    issues.append(ValidationIssue("connector",
                                                  f"{edge.edge_id} printed depth is not doubled"))
                if parameters.printed_neck_width_mm < edge_length * MIN_BROAD_NECK_RATIO:
                    issues.append(ValidationIssue("connector",
                                                  f"{edge.edge_id} printed neck is not broad"))
                if parameters.min_curvature_radius_mm < 3.0 or not parameters.cusp_free:
                    issues.append(ValidationIssue("connector",
                                                  f"{edge.edge_id} is not craft-cuttable"))
        for segment in edge.segments:
            points = (segment.p0, segment.p1, segment.p2, segment.p3)
            if any(
                not math.isfinite(value)
                for point in points
                for value in (point.x, point.y)
            ):
                issues.append(ValidationIssue("numeric", f"{edge.edge_id} has non-finite coordinates"))
        if edge.segments and edge.segments[0].p0 != edge.start:
            issues.append(ValidationIssue("endpoint", f"{edge.edge_id} start is not authoritative"))
        if edge.segments and edge.segments[-1].p3 != edge.end:
            issues.append(ValidationIssue("endpoint", f"{edge.edge_id} end is not authoritative"))
    for piece in geometry.pieces:
        boundary = piece_boundary_edges(geometry, piece.piece_id)
        for first, second in zip(boundary, boundary[1:] + boundary[:1]):
            if first.end != second.start:
                issues.append(ValidationIssue(
                    "closure", f"{piece.piece_id} boundary is not algebraically closed"
                ))
        bounds = piece_bounds(geometry, piece.piece_id)
        width, height = bounds[2] - bounds[0], bounds[3] - bounds[1]
        if width > PIECE_AREA_WIDTH_MM + 1e-7 or height > PIECE_AREA_HEIGHT_MM + 1e-7:
            issues.append(ValidationIssue(
                "piece-envelope",
                f"{piece.piece_id} envelope {width:.2f}x{height:.2f}mm "
                "does not fit the annotated portrait A4 piece area",
            ))
        for edge_id in piece.edge_ids:
            if edge_id not in geometry.edge_ids:
                issues.append(ValidationIssue("topology", f"{piece.piece_id} references missing {edge_id}"))
            elif edges_by_id[edge_id].interior and piece.piece_id not in {
                edges_by_id[edge_id].piece_a, edges_by_id[edge_id].piece_b
            }:
                issues.append(ValidationIssue(
                    "topology", f"{edge_id} does not reference {piece.piece_id}"
                ))
        points = _piece_points(geometry, piece.piece_id, sample_step_mm)
        if len(points) < 4 or _distance(points[0], points[-1]) > 1e-6:
            issues.append(ValidationIssue("closure", f"{piece.piece_id} sampled boundary is not closed"))
        if _signed_polygon_area(points) <= 0:
            issues.append(ValidationIssue(
                "orientation", f"{piece.piece_id} boundary is not consistently clockwise"
            ))
    for edge_id, edge in edges_by_id.items():
        expected_count = 2 if edge.interior else 1
        if len(references[edge_id]) != expected_count:
            issues.append(ValidationIssue(
                "topology",
                f"{edge_id} is referenced by {len(references[edge_id])} pieces, expected {expected_count}",
            ))
        if edge.interior and (
            edge.piece_a not in pieces_by_id or edge.piece_b not in pieces_by_id
        ):
            issues.append(ValidationIssue("topology", f"{edge_id} has unknown neighbors"))
    polygons = {piece.piece_id: _piece_points(geometry, piece.piece_id, sample_step_mm)
                for piece in geometry.pieces}
    issues.extend(_shapely_checks(polygons))
    unsafe = wrong_fit_report(geometry, sample_step_mm=sample_step_mm).unsafe_nonmates
    if unsafe:
        issues.append(ValidationIssue(
            "wrong-fit",
            f"{len(unsafe)} compatible nonmate pairs violate printed safety",
        ))
    report = GeometryValidationReport(not issues, tuple(issues), sample_step_mm, tuple(checks))
    if strict or raise_on_error:
        report.raise_if_invalid()
    return report
@dataclass(frozen=True)
class WrongFitResult:
    edge_a: str
    edge_b: str
    intended_mate: bool
    rms_mismatch_mm: float
    max_distance_mm: float
    contiguous_mismatch_over_6mm_length: float
    max_normal_mismatch_mm: float
    safe_wrong_fit: bool
    comparable: bool = True

    @property
    def accepted(self) -> bool:
        return self.intended_mate

    @property
    def compatible(self) -> bool:
        return self.comparable

    @property
    def rms_mm(self) -> float:
        return self.rms_mismatch_mm

    @property
    def contiguous_overlap_mm(self) -> float:
        return self.contiguous_mismatch_over_6mm_length

    @property
    def normal_mismatch_mm(self) -> float:
        return self.max_normal_mismatch_mm

    @property
    def both_traversals_pass(self) -> bool:
        return self.safe_wrong_fit

    @property
    def rejection_reasons(self) -> tuple[str, ...]:
        return nonmate_safety_rejection_reasons(
            self.rms_mismatch_mm,
            self.contiguous_mismatch_over_6mm_length,
        )
@dataclass(frozen=True)
class WrongFitReport:
    edge_ids: tuple[str, ...]
    matrix: dict[str, dict[str, WrongFitResult]]
    sample_step_mm: float = SAMPLE_STEP_MM
    rms_mismatch_min_mm: float = NONMATE_RMS_MIN_MM
    normal_mismatch_threshold_mm: float = NONMATE_NORMAL_MISMATCH_MIN_MM
    contiguous_mismatch_min_mm: float = NONMATE_CONTIGUOUS_MISMATCH_MIN_MM
    @property
    def results(self) -> dict[str, dict[str, WrongFitResult]]:
        return self.matrix
    def __getitem__(self, edge_id: str) -> dict[str, WrongFitResult]:
        return self.matrix[edge_id]

    @property
    def unsafe_nonmates(self) -> tuple[WrongFitResult, ...]:
        return tuple(
            result
            for edge_id, row in self.matrix.items()
            for other_id, result in row.items()
            if edge_id != other_id and result.comparable and not result.safe_wrong_fit
        )
def _resample(points: tuple[Point, ...], count: int) -> tuple[Point, ...]:
    lengths = [0.0]
    for first, second in zip(points, points[1:]):
        lengths.append(lengths[-1] + _distance(first, second))
    result: list[Point] = []
    index = 1
    for number in range(count):
        target = lengths[-1] * number / (count - 1)
        while index < len(lengths) - 1 and lengths[index] < target:
            index += 1
        before = lengths[index - 1]
        fraction = 0.0 if lengths[index] == before else (target - before) / (lengths[index] - before)
        result.append(_lerp(points[index - 1], points[index], fraction))
    return tuple(result)
def _one_direction(
    orientation: str,
    first: tuple[Point, ...],
    second: tuple[Point, ...],
) -> tuple[float, float, float, float]:
    dx, dy = first[0].x - second[0].x, first[0].y - second[0].y
    squared_total = 0.0
    maximum = 0.0
    maximum_normal = 0.0
    run = best = 0.0
    for index, (left_point, right_point) in enumerate(zip(first, second)):
        difference_x = left_point.x - (right_point.x + dx)
        difference_y = left_point.y - (right_point.y + dy)
        distance = math.hypot(difference_x, difference_y)
        normal = abs(difference_y if orientation == "H" else difference_x)
        squared_total += distance * distance
        maximum = max(maximum, distance)
        maximum_normal = max(maximum_normal, normal)
        if normal > NONMATE_NORMAL_MISMATCH_MIN_MM:
            if index:
                run += _distance(first[index - 1], first[index])
            best = max(best, run)
        else:
            run = 0.0
    rms = math.sqrt(squared_total / len(first))
    return rms, maximum, best, maximum_normal


def nonmate_safety_rejection_reasons(
    rms_mismatch_mm: float,
    contiguous_mismatch_over_6mm_length: float,
) -> tuple[str, ...]:
    """Describe every missing printed safety margin for a nonmate."""
    reasons: list[str] = []
    if rms_mismatch_mm < NONMATE_RMS_MIN_MM:
        reasons.append("rms_mismatch_below_3mm")
    if contiguous_mismatch_over_6mm_length < NONMATE_CONTIGUOUS_MISMATCH_MIN_MM:
        reasons.append("contiguous_mismatch_over_6mm_length_below_15mm")
    return tuple(reasons)


def nonmate_safety_passes(
    rms_mismatch_mm: float,
    contiguous_mismatch_over_6mm_length: float,
) -> bool:
    return not nonmate_safety_rejection_reasons(
        rms_mismatch_mm, contiguous_mismatch_over_6mm_length
    )


def conservative_nonmate_measurements(
    forward: tuple[float, float, float, float],
    backward: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    """Combine both traversals without hiding the weaker safety margin."""
    return (
        min(forward[0], backward[0]),
        max(forward[1], backward[1]),
        min(forward[2], backward[2]),
        max(forward[3], backward[3]),
    )


def _fit(
    left: EdgeRecord,
    right: EdgeRecord,
    samples: dict[str, tuple[Point, ...]],
    reversed_samples: dict[str, tuple[Point, ...]],
) -> WrongFitResult:
    comparable = left.orientation == right.orientation and math.isclose(
        _distance(left.start, left.end),
        _distance(right.start, right.end),
        abs_tol=1e-7,
    )
    if not comparable:
        return WrongFitResult(
            left.edge_id, right.edge_id, False, math.inf, math.inf, 0.0,
            math.inf, False, False,
        )
    first, second = samples[left.edge_id], samples[right.edge_id]
    forward = _one_direction(left.orientation, first, second)
    backward = _one_direction(
        left.orientation,
        reversed_samples[left.edge_id],
        reversed_samples[right.edge_id],
    )
    values = conservative_nonmate_measurements(forward, backward)
    intended_mate = left.edge_id == right.edge_id
    safe_wrong_fit = intended_mate or nonmate_safety_passes(values[0], values[2])
    return WrongFitResult(
        left.edge_id,
        right.edge_id,
        intended_mate,
        values[0],
        values[1],
        values[2],
        values[3],
        safe_wrong_fit,
        True,
    )
def wrong_fit_matrix(geometry: PuzzleGeometry, *,
                     sample_step_mm: float = SAMPLE_STEP_MM) -> dict[str, dict[str, WrongFitResult]]:
    edges = geometry.interior_edges
    raw_samples = {
        edge.edge_id: sample_edge(edge, sample_step_mm) for edge in edges
    }
    counts = {
        orientation: max(
            len(raw_samples[edge.edge_id])
            for edge in edges
            if edge.orientation == orientation
        )
        for orientation in ("H", "V")
    }
    samples = {
        edge.edge_id: _resample(raw_samples[edge.edge_id], counts[edge.orientation])
        for edge in edges
    }
    reversed_samples = {
        edge_id: tuple(reversed(points)) for edge_id, points in samples.items()
    }
    return {left.edge_id: {
        right.edge_id: _fit(left, right, samples, reversed_samples)
        for right in edges
    }
            for left in edges}
def wrong_fit_report(geometry: PuzzleGeometry, *,
                     sample_step_mm: float = SAMPLE_STEP_MM) -> WrongFitReport:
    edges = geometry.interior_edges
    return WrongFitReport(tuple(edge.edge_id for edge in edges),
                          wrong_fit_matrix(geometry, sample_step_mm=sample_step_mm),
                          sample_step_mm, NONMATE_RMS_MIN_MM,
                          NONMATE_NORMAL_MISMATCH_MIN_MM,
                          NONMATE_CONTIGUOUS_MISMATCH_MIN_MM)
