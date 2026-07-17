"""Deterministic, millimetre-space geometry for the Friendship Dance puzzle."""
from __future__ import annotations
from dataclasses import dataclass, replace
import hashlib
import json
import math
from typing import Any, Iterable, Mapping

from .dimensions import (
    PUZZLE_COLUMNS,
    PUZZLE_ROWS,
    SCENE_HEIGHT_MM,
    SCENE_WIDTH_MM,
)

SCHEMA_VERSION = 5
GEOMETRY_SCHEMA_VERSION = SCHEMA_VERSION
COLUMNS, ROWS = PUZZLE_COLUMNS, PUZZLE_ROWS
GRID_ORIGIN_MM = (0.0, 0.0)
CELL_WIDTH_MM = SCENE_WIDTH_MM / COLUMNS
CELL_HEIGHT_MM = SCENE_HEIGHT_MM / ROWS
SAMPLE_STEP_MM = 0.5
TAU_MM = 1.5
NONMATE_RMS_MIN_MM = 3.0
NONMATE_NORMAL_MISMATCH_MIN_MM = 6.0
NONMATE_CONTIGUOUS_MISMATCH_MIN_MM = 15.0
CONNECTOR_CANDIDATE_POOL_SIZE = 31
GLOBAL_GEOMETRY_SCALE = 0.84
DEPTH_MULTIPLIER = 2.0
MIN_BROAD_NECK_RATIO = 0.30
POLARITY_FLIPS: frozenset[str] = frozenset()
# Preserve physical core content under the approved portrait poster while
# retaining the maximin nonmate safety contract.
CODE_OVERRIDES: Mapping[str, int] = {"H:3:3": 28}
MANUAL_H_2_1_EDGE_ID = "H:2:1"
MANUAL_H_2_1_OVERRIDE_REASON = (
    "Make the schema-5 P:1:1/P:2:1 shared edge visibly internal for manual review."
)
def _q(value: float) -> float:
    return round(float(value) * 100.0) / 100.0
def _u(seed: str | int, edge: str, candidate: int, parameter: str) -> float:
    key = f"{SCHEMA_VERSION}|{seed}|{edge}|{candidate}|{parameter}".encode()
    return int.from_bytes(hashlib.sha256(key).digest()[:8], "big") / 2**64


def _u_schema4(seed: str | int, edge: str, candidate: int, parameter: str) -> float:
    key = f"4|{seed}|{edge}|{candidate}|{parameter}".encode()
    return int.from_bytes(hashlib.sha256(key).digest()[:8], "big") / 2**64
@dataclass(frozen=True)
class Point:
    x: float
    y: float
    def as_dict(self) -> dict[str, float]:
        return {"x": _q(self.x), "y": _q(self.y)}
    def translated(self, dx: float, dy: float) -> "Point":
        return Point(_q(self.x + dx), _q(self.y + dy))
Coordinate = Point
@dataclass(frozen=True)
class CubicSegment:
    p0: Point
    p1: Point
    p2: Point
    p3: Point
    def as_dict(self) -> dict[str, Any]:
        return {name: getattr(self, name).as_dict() for name in ("p0", "p1", "p2", "p3")}
    def reversed(self) -> "CubicSegment":
        return CubicSegment(self.p3, self.p2, self.p1, self.p0)
    def point(self, t: float) -> Point:
        s = 1.0 - t
        return Point(
            s**3 * self.p0.x + 3*s*s*t*self.p1.x + 3*s*t*t*self.p2.x + t**3*self.p3.x,
            s**3 * self.p0.y + 3*s*s*t*self.p1.y + 3*s*t*t*self.p2.y + t**3*self.p3.y,
        )

    def bounds(self) -> tuple[float, float, float, float]:
        parameters = {0.0, 1.0}
        for values in (
            (self.p0.x, self.p1.x, self.p2.x, self.p3.x),
            (self.p0.y, self.p1.y, self.p2.y, self.p3.y),
        ):
            a = -values[0] + 3 * values[1] - 3 * values[2] + values[3]
            b = 2 * (values[0] - 2 * values[1] + values[2])
            c = values[1] - values[0]
            if abs(a) < 1e-12:
                if abs(b) >= 1e-12:
                    root = -c / b
                    if 0 < root < 1:
                        parameters.add(root)
                continue
            discriminant = b * b - 4 * a * c
            if discriminant < 0:
                continue
            square_root = math.sqrt(discriminant)
            roots = (
                (-b - square_root) / (2 * a),
                (-b + square_root) / (2 * a),
            )
            parameters.update(root for root in roots if 0 < root < 1)
        points = tuple(self.point(value) for value in parameters)
        return (
            min(point.x for point in points),
            min(point.y for point in points),
            max(point.x for point in points),
            max(point.y for point in points),
        )
@dataclass(frozen=True)
class ConnectorParameters:
    polarity: int
    shape_code: str
    neck_width_mm: float
    depth_mm: float
    bulb_width_mm: float
    bulb_radius_mm: float
    asymmetry_mm: float
    candidate_id: int = 0
    center_offset_mm: float = 0.0
    left_lobe_width_mm: float = 0.0
    right_lobe_width_mm: float = 0.0
    left_shoulder_mm: float = 0.0
    right_shoulder_mm: float = 0.0
    printed_depth_mm: float = 0.0
    printed_neck_width_mm: float = 0.0
    min_curvature_radius_mm: float = 3.0
    cusp_free: bool = True
    legacy_candidate_id: int = 0
    legacy_printed_depth_mm: float = 0.0
    def as_dict(self) -> dict[str, Any]:
        return {
            "polarity": self.polarity, "shape_code": self.shape_code,
            "neck_width_mm": _q(self.neck_width_mm), "depth_mm": _q(self.depth_mm),
            "bulb_width_mm": _q(self.bulb_width_mm),
            "bulb_radius_mm": _q(self.bulb_radius_mm),
            "asymmetry_mm": _q(self.asymmetry_mm),
            "candidate_id": self.candidate_id,
            "center_offset_mm": _q(self.center_offset_mm),
            "left_lobe_width_mm": _q(self.left_lobe_width_mm),
            "right_lobe_width_mm": _q(self.right_lobe_width_mm),
            "left_shoulder_mm": _q(self.left_shoulder_mm),
            "right_shoulder_mm": _q(self.right_shoulder_mm),
            "printed_depth_mm": _q(self.printed_depth_mm),
            "printed_neck_width_mm": _q(self.printed_neck_width_mm),
            "min_curvature_radius_mm": _q(self.min_curvature_radius_mm),
            "cusp_free": self.cusp_free,
            "legacy_candidate_id": self.legacy_candidate_id,
            "legacy_printed_depth_mm": _q(self.legacy_printed_depth_mm),
        }
@dataclass(frozen=True)
class EdgeRecord:
    edge_id: str
    orientation: str
    start: Point
    end: Point
    segments: tuple[CubicSegment, ...]
    piece_a: str | None
    piece_b: str | None
    interior: bool
    parameters: ConnectorParameters | None = None
    @property
    def path(self) -> tuple[CubicSegment, ...]:
        return self.segments
    @property
    def is_interior(self) -> bool:
        return self.interior
    def reversed(self) -> "EdgeRecord":
        return reverse_edge(self)
    reverse = reversed
    def as_dict(self) -> dict[str, Any]:
        return {
            "edge_id": self.edge_id, "orientation": self.orientation,
            "start": self.start.as_dict(), "end": self.end.as_dict(),
            "segments": [segment.as_dict() for segment in self.segments],
            "piece_a": self.piece_a, "piece_b": self.piece_b,
            "interior": self.interior,
            "parameters": self.parameters.as_dict() if self.parameters else None,
        }
@dataclass(frozen=True)
class PieceRecord:
    piece_id: str
    row: int
    column: int
    top_left: Point
    edge_ids: tuple[str, str, str, str]  # top, right, bottom, left
    @property
    def col(self) -> int:
        return self.column
    def as_dict(self) -> dict[str, Any]:
        return {
            "piece_id": self.piece_id, "row": self.row, "column": self.column,
            "top_left": self.top_left.as_dict(), "edge_ids": list(self.edge_ids),
        }
@dataclass(frozen=True)
class PuzzleGeometry:
    schema_version: int
    seed: str
    columns: int
    rows: int
    page_width_mm: float
    page_height_mm: float
    scale_mm_per_unit: float
    origin_mm: Point
    cell_width_mm: float
    cell_height_mm: float
    pieces: tuple[PieceRecord, ...]
    edges: tuple[EdgeRecord, ...]
    @property
    def piece_ids(self) -> tuple[str, ...]:
        return tuple(piece.piece_id for piece in self.pieces)
    @property
    def edge_ids(self) -> tuple[str, ...]:
        return tuple(edge.edge_id for edge in self.edges)
    @property
    def interior_edges(self) -> tuple[EdgeRecord, ...]:
        return tuple(edge for edge in self.edges if edge.interior)
    @property
    def exterior_edges(self) -> tuple[EdgeRecord, ...]:
        return tuple(edge for edge in self.edges if not edge.interior)
    def edge(self, edge_id: str) -> EdgeRecord:
        return next(edge for edge in self.edges if edge.edge_id == edge_id)
    edge_by_id = edge
    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version, "seed": self.seed,
            "columns": self.columns, "rows": self.rows,
            "page_width_mm": _q(self.page_width_mm), "page_height_mm": _q(self.page_height_mm),
            "scale_mm_per_unit": _q(self.scale_mm_per_unit),
            "origin_mm": self.origin_mm.as_dict(),
            "cell_width_mm": _q(self.cell_width_mm), "cell_height_mm": _q(self.cell_height_mm),
            "pieces": [piece.as_dict() for piece in self.pieces],
            "edges": [edge.as_dict() for edge in self.edges],
        }
_SHAPES = ("round", "broad", "pinched", "teardrop", "left-heavy", "right-heavy", "wave", "squared")


class GeometrySelectionError(ValueError):
    """Raised when the deterministic codebook cannot meet printed safety targets."""


def _connector(
    seed: str | int,
    edge_id: str,
    orientation: str,
    start: Point,
    end: Point,
    candidate: int,
    legacy_depth_mm: float,
    legacy_candidate_id: int,
) -> tuple[tuple[CubicSegment, ...], ConnectorParameters]:
    shape_index = candidate % len(_SHAPES)
    shape = _SHAPES[shape_index]
    polarity = 1 if _u(seed, edge_id, candidate, "polarity") >= 0.5 else -1
    if edge_id in POLARITY_FLIPS:
        polarity *= -1
    length = end.x - start.x if orientation == "H" else end.y - start.y
    neck = _q(length * 0.35)
    depth = _q(DEPTH_MULTIPLIER * legacy_depth_mm)
    bulb = _q(neck * 1.15)
    radius = _q(6.0 + 4.0 * _u(seed, edge_id, candidate, "bulb_radius"))
    asym = _q(-8.0 + 16.0 * _u(seed, edge_id, candidate, "asymmetry"))
    left_lobe = _q(18.0 + 12.0 * _u(seed, edge_id, candidate, "left_lobe"))
    right_lobe = _q(18.0 + 12.0 * _u(seed, edge_id, candidate, "right_lobe"))
    left_shoulder = _q(6.0 + 8.0 * _u(seed, edge_id, candidate, "left_shoulder"))
    right_shoulder = _q(6.0 + 8.0 * _u(seed, edge_id, candidate, "right_shoulder"))
    params = ConnectorParameters(
        polarity, f"{shape}-{candidate}", neck, depth, bulb, radius, asym,
        candidate, asym, left_lobe, right_lobe, left_shoulder, right_shoulder,
        depth, neck, 3.0, True, legacy_candidate_id, legacy_depth_mm,
    )
    code = candidate & 0b11111
    fractions = (0.0, 0.25, 0.40, 0.50, 0.60, 0.75, 1.0)
    xs = tuple(_q(length * fraction) for fraction in fractions)
    low = 0.5 + (shape_index % 2) * 0.5
    high = depth
    amplitudes = [0.0]
    for bit in range(5):
        amplitudes.append(high if code & (1 << bit) else low)
    amplitudes.append(0.0)
    ys = tuple(_q(polarity * amplitude) for amplitude in amplitudes)
    points: list[Point] = []
    for distance, offset in zip(xs, ys):
        if orientation == "H":
            points.append(Point(_q(start.x + distance), _q(start.y + offset)))
        else:
            points.append(Point(_q(start.x + offset), _q(start.y + distance)))
    segments: list[CubicSegment] = []
    for index in range(len(points) - 1):
        first, last = points[index], points[index + 1]
        if orientation == "H":
            control_one = Point(_q(first.x + (last.x - first.x) / 3), first.y)
            control_two = Point(_q(last.x - (last.x - first.x) / 3), last.y)
        else:
            control_one = Point(first.x, _q(first.y + (last.y - first.y) / 3))
            control_two = Point(last.x, _q(last.y - (last.y - first.y) / 3))
        segments.append(CubicSegment(first, control_one, control_two, last))
    return tuple(segments), params
def _straight(start: Point, end: Point) -> tuple[CubicSegment, ...]:
    dx, dy = (end.x - start.x) / 3.0, (end.y - start.y) / 3.0
    return (CubicSegment(start, Point(_q(start.x + dx), _q(start.y + dy)),
                         Point(_q(start.x + 2*dx), _q(start.y + 2*dy)), end),)
def _reverse_segments(segments: Iterable[CubicSegment]) -> tuple[CubicSegment, ...]:
    return tuple(segment.reversed() for segment in reversed(tuple(segments)))
def reverse_edge(edge: EdgeRecord, *, edge_id: str | None = None) -> EdgeRecord:
    """Return the exact algebraic reverse; no coordinates are regenerated."""
    return EdgeRecord(edge_id or edge.edge_id, edge.orientation, edge.end, edge.start,
                      _reverse_segments(edge.segments), edge.piece_b, edge.piece_a,
                      edge.interior, edge.parameters)
def _point(data: Mapping[str, Any]) -> Point:
    return Point(float(data["x"]), float(data["y"]))


def _code_distance(left: int, right: int) -> int:
    return (left ^ right).bit_count()


def _select_codebook(seed: str, orientation: str, count: int) -> tuple[int, ...]:
    """Greedily choose a deterministic maximin binary connector codebook."""
    candidates = tuple(range(1, CONNECTOR_CANDIDATE_POOL_SIZE + 1))
    if count > len(candidates):
        raise GeometrySelectionError(
            f"{orientation} requires {count} profiles but pool has {len(candidates)}"
        )

    def tie_break(candidate: int) -> bytes:
        return hashlib.sha256(
            f"{SCHEMA_VERSION}|connector-codebook-v1|{seed}|{orientation}|{candidate}".encode()
        ).digest()

    selected = [min(candidates, key=tie_break)]
    while len(selected) < count:
        remaining = (candidate for candidate in candidates if candidate not in selected)
        selected.append(
            max(
                remaining,
                key=lambda candidate: (
                    min(_code_distance(candidate, existing) for existing in selected),
                    sum(_code_distance(candidate, existing) for existing in selected),
                    tie_break(candidate),
                ),
            )
        )
    return tuple(selected)


def _select_schema4_codebook(seed: str, orientation: str, count: int) -> tuple[int, ...]:
    """Reproduce the schema-4 candidate assignment for depth comparisons."""
    candidates = tuple(range(32))

    def tie_break(candidate: int) -> bytes:
        return hashlib.sha256(
            f"4|connector-codebook-v1|{seed}|{orientation}|{candidate}".encode()
        ).digest()

    selected = [min(candidates, key=tie_break)]
    while len(selected) < count:
        remaining = (candidate for candidate in candidates if candidate not in selected)
        selected.append(
            max(
                remaining,
                key=lambda candidate: (
                    min(_code_distance(candidate, existing) for existing in selected),
                    sum(_code_distance(candidate, existing) for existing in selected),
                    tie_break(candidate),
                ),
            )
        )
    return tuple(selected)


def _schema4_printed_depth(seed: str, edge_id: str, candidate: int) -> float:
    nominal = _q(12.0 + 2.0 * _u_schema4(seed, edge_id, candidate, "depth"))
    shape_index = candidate % len(_SHAPES)
    low = 0.5 + (shape_index % 2) * 0.5
    return nominal if candidate & 0b11111 else low


def _require_safe_codebook(geometry: PuzzleGeometry) -> None:
    """Fail loudly when generated compatible nonmates violate printed safety."""
    from .geometry_validation import wrong_fit_report

    report = wrong_fit_report(geometry)
    if not report.unsafe_nonmates:
        return
    nearest = min(
        report.unsafe_nonmates,
        key=lambda result: (result.rms_mismatch_mm, result.edge_a, result.edge_b),
    )
    raise GeometrySelectionError(
        "connector codebook cannot satisfy nonmate safety: "
        f"{nearest.edge_a} vs {nearest.edge_b}; "
        f"rms={nearest.rms_mismatch_mm:.3f}mm "
        f"normal-run={nearest.contiguous_mismatch_over_6mm_length:.3f}mm"
    )


def generate_geometry(seed: str | int = "friendship-dance", *,
                      enforce_nonmate_safety: bool = True) -> PuzzleGeometry:
    """Generate the canonical 5 by 6 portrait geometry."""
    seed_text = str(seed)
    ox, oy = GRID_ORIGIN_MM
    scale = GLOBAL_GEOMETRY_SCALE
    cell_width = CELL_WIDTH_MM * scale
    cell_height = CELL_HEIGHT_MM * scale
    page_width = SCENE_WIDTH_MM * scale
    page_height = SCENE_HEIGHT_MM * scale
    pieces = tuple(
        PieceRecord(f"P:{row}:{column}", row, column,
                    Point(_q(ox + column * cell_width), _q(oy + row * cell_height)),
                    (f"H:{row}:{column}", f"V:{row}:{column + 1}",
                     f"H:{row + 1}:{column}", f"V:{row}:{column}"))
        for row in range(ROWS) for column in range(COLUMNS)
    )
    edges: list[EdgeRecord] = []
    h_ids = tuple(f"H:{row}:{column}" for row in range(1, ROWS) for column in range(COLUMNS))
    v_ids = tuple(f"V:{row}:{column}" for row in range(ROWS) for column in range(1, COLUMNS))
    h_codes = dict(zip(h_ids, _select_codebook(seed_text, "H", len(h_ids))))
    v_codes = dict(zip(v_ids, _select_codebook(seed_text, "V", len(v_ids))))
    if seed_text == "friendship-dance":
        h_codes.update({edge_id: code for edge_id, code in CODE_OVERRIDES.items() if edge_id in h_codes})
        v_codes.update({edge_id: code for edge_id, code in CODE_OVERRIDES.items() if edge_id in v_codes})
    legacy_h_codes = dict(zip(h_ids, _select_schema4_codebook(seed_text, "H", len(h_ids))))
    legacy_v_codes = dict(zip(v_ids, _select_schema4_codebook(seed_text, "V", len(v_ids))))
    for row in range(ROWS + 1):
        for column in range(COLUMNS):
            start = Point(_q(ox + column * cell_width), _q(oy + row * cell_height))
            end = Point(_q(start.x + cell_width), start.y)
            interior = 0 < row < ROWS
            a = f"P:{row - 1}:{column}" if interior else None
            b = f"P:{row}:{column}" if interior else None
            edge_id = f"H:{row}:{column}"
            legacy_depth = (
                _schema4_printed_depth(seed_text, edge_id, legacy_h_codes[edge_id])
                if interior else 0.0
            )
            segments, params = (_connector(
                seed_text, edge_id, "H", start, end, h_codes[edge_id], legacy_depth,
                legacy_h_codes[edge_id],
            )
                                if interior else (_straight(start, end), None))
            edges.append(EdgeRecord(edge_id, "H", start, end, segments, a, b, interior, params))
    for row in range(ROWS):
        for column in range(COLUMNS + 1):
            start = Point(_q(ox + column * cell_width), _q(oy + row * cell_height))
            end = Point(start.x, _q(start.y + cell_height))
            interior = 0 < column < COLUMNS
            a = f"P:{row}:{column - 1}" if interior else None
            b = f"P:{row}:{column}" if interior else None
            edge_id = f"V:{row}:{column}"
            legacy_depth = (
                _schema4_printed_depth(seed_text, edge_id, legacy_v_codes[edge_id])
                if interior else 0.0
            )
            segments, params = (_connector(
                seed_text, edge_id, "V", start, end, v_codes[edge_id], legacy_depth,
                legacy_v_codes[edge_id],
            )
                                if interior else (_straight(start, end), None))
            edges.append(EdgeRecord(edge_id, "V", start, end, segments, a, b, interior, params))
    geometry = PuzzleGeometry(SCHEMA_VERSION, seed_text, COLUMNS, ROWS, page_width,
                             page_height, scale, Point(*GRID_ORIGIN_MM), cell_width,
                             cell_height, pieces, tuple(edges))
    if enforce_nonmate_safety:
        _require_safe_codebook(geometry)
    return geometry


def apply_manual_h_2_1_rounded_tab_override(geometry: PuzzleGeometry) -> PuzzleGeometry:
    """Replace only H:2:1 with a broad, symmetric single rounded tab."""
    if geometry.schema_version != SCHEMA_VERSION:
        raise ValueError("manual H:2:1 override requires schema-5 geometry")
    edge = geometry.edge(MANUAL_H_2_1_EDGE_ID)
    if (edge.orientation, edge.interior, edge.piece_a, edge.piece_b) != (
        "H", True, "P:1:1", "P:2:1"
    ):
        raise ValueError("manual H:2:1 override requires the canonical shared edge")

    span, depth = 84.0, 22.0
    half_margin = _q((edge.end.x - edge.start.x - span) / 2.0)
    left = Point(_q(edge.start.x + half_margin), edge.start.y)
    middle = Point(_q((edge.start.x + edge.end.x) / 2.0), _q(edge.start.y + depth))
    right = Point(_q(edge.end.x - half_margin), edge.start.y)
    segments = (
        *_straight(edge.start, left),
        CubicSegment(left, Point(_q(left.x + 12.0), left.y),
                     Point(_q(middle.x - 18.0), middle.y), middle),
        CubicSegment(middle, Point(_q(middle.x + 18.0), middle.y),
                     Point(_q(right.x - 12.0), right.y), right),
        *_straight(right, edge.end),
    )
    parameters = ConnectorParameters(
        polarity=1,
        shape_code="manual-rounded-tab-H-2-1",
        neck_width_mm=span,
        depth_mm=depth,
        bulb_width_mm=96.0,
        bulb_radius_mm=12.0,
        asymmetry_mm=0.0,
        candidate_id=0,
        center_offset_mm=0.0,
        left_lobe_width_mm=42.0,
        right_lobe_width_mm=42.0,
        left_shoulder_mm=12.0,
        right_shoulder_mm=12.0,
        printed_depth_mm=depth,
        printed_neck_width_mm=span,
        min_curvature_radius_mm=12.0,
        cusp_free=True,
        legacy_candidate_id=edge.parameters.legacy_candidate_id if edge.parameters else 0,
        legacy_printed_depth_mm=(
            edge.parameters.legacy_printed_depth_mm if edge.parameters else 0.0
        ),
    )
    replacement = replace(edge, segments=segments, parameters=parameters)
    return replace(
        geometry,
        edges=tuple(
            replacement if item.edge_id == MANUAL_H_2_1_EDGE_ID else item
            for item in geometry.edges
        ),
    )
def coordinate_fixture(seed: str | int = "friendship-dance") -> dict[str, Point]:
    """Return stable top-left coordinates, useful for renderer fixtures."""
    return {piece.piece_id: piece.top_left for piece in generate_geometry(seed).pieces}
def top_left_coordinates(value: PuzzleGeometry | str | int = "friendship-dance") -> dict[str, Point]:
    geometry = value if isinstance(value, PuzzleGeometry) else generate_geometry(value)
    return {piece.piece_id: piece.top_left for piece in geometry.pieces}
def piece_boundary_edges(geometry: PuzzleGeometry, piece_id: str) -> tuple[EdgeRecord, ...]:
    piece = next(item for item in geometry.pieces if item.piece_id == piece_id)
    return tuple(geometry.edge(edge_id) if index < 2 else reverse_edge(geometry.edge(edge_id))
                 for index, edge_id in enumerate(piece.edge_ids))
def piece_bounds(geometry: PuzzleGeometry, piece_id: str) -> tuple[float, float, float, float]:
    bounds = tuple(
        segment.bounds()
        for edge in piece_boundary_edges(geometry, piece_id)
        for segment in edge.segments
    )
    return (
        min(value[0] for value in bounds),
        min(value[1] for value in bounds),
        max(value[2] for value in bounds),
        max(value[3] for value in bounds),
    )


def serialize_geometry(geometry: PuzzleGeometry) -> str:
    return json.dumps(geometry.as_dict(), ensure_ascii=True, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)
def geometry_digest(geometry: PuzzleGeometry) -> str:
    return hashlib.sha256(serialize_geometry(geometry).encode()).hexdigest()
def _segment(data: Mapping[str, Any]) -> CubicSegment:
    return CubicSegment(*(_point(data[name]) for name in ("p0", "p1", "p2", "p3")))
def geometry_from_dict(data: Mapping[str, Any]) -> PuzzleGeometry:
    pieces = tuple(PieceRecord(item["piece_id"], item["row"], item["column"],
                               _point(item["top_left"]), tuple(item["edge_ids"]))
                   for item in data["pieces"])
    edges = tuple(EdgeRecord(
        item["edge_id"], item["orientation"], _point(item["start"]), _point(item["end"]),
        tuple(_segment(segment) for segment in item["segments"]), item["piece_a"],
        item["piece_b"], item["interior"],
        ConnectorParameters(**item["parameters"]) if item["parameters"] else None)
        for item in data["edges"])
    return PuzzleGeometry(data["schema_version"], str(data["seed"]), data["columns"],
                          data["rows"], data["page_width_mm"], data["page_height_mm"],
                          data["scale_mm_per_unit"], _point(data["origin_mm"]),
                          data["cell_width_mm"], data["cell_height_mm"], pieces, edges)
def deserialize_geometry(text: str) -> PuzzleGeometry:
    return geometry_from_dict(json.loads(text))
