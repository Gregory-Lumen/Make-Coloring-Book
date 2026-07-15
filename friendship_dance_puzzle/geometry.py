"""Deterministic, millimetre-space geometry for the Friendship Dance puzzle."""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Iterable, Mapping

from .dimensions import SCENE_HEIGHT_MM, SCENE_WIDTH_MM

SCHEMA_VERSION = 1
GEOMETRY_SCHEMA_VERSION = SCHEMA_VERSION
COLUMNS, ROWS = 6, 5
GRID_ORIGIN_MM = (0.0, 0.0)
CELL_WIDTH_MM = SCENE_WIDTH_MM / COLUMNS
CELL_HEIGHT_MM = SCENE_HEIGHT_MM / ROWS
SAMPLE_STEP_MM = 0.5
TAU_MM = 1.5
NORMAL_MISMATCH_MM = 6.0
MIN_CONTIGUOUS_OVERLAP_MM = 15.0
FROZEN_RMS_THRESHOLD_MM = 0.05
def _q(value: float) -> float:
    return round(float(value) * 100.0) / 100.0
def _u(seed: str | int, edge: str, candidate: int, parameter: str) -> float:
    key = f"{SCHEMA_VERSION}|{seed}|{edge}|{candidate}|{parameter}".encode()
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
    def as_dict(self) -> dict[str, Any]:
        return {
            "polarity": self.polarity, "shape_code": self.shape_code,
            "neck_width_mm": _q(self.neck_width_mm), "depth_mm": _q(self.depth_mm),
            "bulb_width_mm": _q(self.bulb_width_mm),
            "bulb_radius_mm": _q(self.bulb_radius_mm),
            "asymmetry_mm": _q(self.asymmetry_mm),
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
_SHAPES = ("amber", "cobalt", "coral", "jade", "lilac", "saffron", "teal", "violet")
def _connector(seed: str | int, edge_id: str, orientation: str,
               start: Point, end: Point) -> tuple[tuple[CubicSegment, ...], ConnectorParameters]:
    candidate = 0
    shape_index = int(_u(seed, edge_id, candidate, "shape")) % len(_SHAPES)
    shape = _SHAPES[shape_index]
    polarity = 1 if _u(seed, edge_id, candidate, "polarity") >= 0.5 else -1
    neck = _q(18.0 + 4.0 * _u(seed, edge_id, candidate, "neck_width"))
    depth = _q(10.0 + 4.0 * _u(seed, edge_id, candidate, "depth"))
    bulb = _q(35.0 + 7.0 * _u(seed, edge_id, candidate, "bulb_width"))
    radius = _q(6.0 + 4.0 * _u(seed, edge_id, candidate, "bulb_radius"))
    asym = _q(-3.0 + 6.0 * _u(seed, edge_id, candidate, "asymmetry"))
    params = ConnectorParameters(
        polarity, f"{shape}-{candidate}", neck, depth, bulb, radius, asym
    )
    length = end.x - start.x if orientation == "H" else end.y - start.y
    center = length / 2.0 + asym
    left_bulb = center - bulb / 2.0
    right_bulb = center + bulb / 2.0
    approach = radius / 3.0
    shape_bias = (shape_index - (len(_SHAPES) - 1) / 2) / 35.0
    xs = (
        0.0,
        left_bulb - approach,
        left_bulb,
        center - neck / 2.0,
        center,
        center + neck / 2.0,
        right_bulb,
        right_bulb + approach,
        length,
    )
    ys = (
        0.0,
        polarity * depth * 0.06,
        polarity * depth * 0.32,
        polarity * depth * (0.70 + shape_bias),
        polarity * depth,
        polarity * depth * (0.72 - shape_bias),
        polarity * depth * 0.36,
        polarity * depth * 0.08,
        0.0,
    )
    points: list[Point] = []
    for distance, offset in zip(xs, ys):
        if orientation == "H":
            points.append(Point(_q(start.x + distance), _q(start.y + offset)))
        else:
            points.append(Point(_q(start.x + offset), _q(start.y + distance)))
    derivatives: list[tuple[float, float]] = []
    for index, point in enumerate(points):
        if index == 0:
            derivative = ((points[1].x - point.x, 0.0) if orientation == "H"
                          else (0.0, points[1].y - point.y))
        elif index == len(points) - 1:
            derivative = ((point.x - points[index - 1].x, 0.0) if orientation == "H"
                          else (0.0, point.y - points[index - 1].y))
        else:
            derivative = ((points[index + 1].x - points[index - 1].x) / 2,
                          (points[index + 1].y - points[index - 1].y) / 2)
        derivatives.append(derivative)
    segments: list[CubicSegment] = []
    for index in range(len(points) - 1):
        first, last = points[index], points[index + 1]
        control_one = Point(
            _q(first.x + derivatives[index][0] / 3),
            _q(first.y + derivatives[index][1] / 3),
        )
        control_two = Point(
            _q(last.x - derivatives[index + 1][0] / 3),
            _q(last.y - derivatives[index + 1][1] / 3),
        )
        low_x, high_x = sorted((first.x, last.x))
        low_y, high_y = sorted((first.y, last.y))
        control_one = Point(
            _q(min(high_x, max(low_x, control_one.x))),
            _q(min(high_y, max(low_y, control_one.y))),
        )
        control_two = Point(
            _q(min(high_x, max(low_x, control_two.x))),
            _q(min(high_y, max(low_y, control_two.y))),
        )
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
def generate_geometry(seed: str | int = "friendship-dance") -> PuzzleGeometry:
    """Generate the canonical 6 by 5 landscape geometry."""
    seed_text = str(seed)
    ox, oy = GRID_ORIGIN_MM
    pieces = tuple(
        PieceRecord(f"P:{row}:{column}", row, column,
                    Point(_q(ox + column * CELL_WIDTH_MM), _q(oy + row * CELL_HEIGHT_MM)),
                    (f"H:{row}:{column}", f"V:{row}:{column + 1}",
                     f"H:{row + 1}:{column}", f"V:{row}:{column}"))
        for row in range(ROWS) for column in range(COLUMNS)
    )
    edges: list[EdgeRecord] = []
    for row in range(ROWS + 1):
        for column in range(COLUMNS):
            start = Point(_q(ox + column * CELL_WIDTH_MM), _q(oy + row * CELL_HEIGHT_MM))
            end = Point(_q(start.x + CELL_WIDTH_MM), start.y)
            interior = 0 < row < ROWS
            a = f"P:{row - 1}:{column}" if interior else None
            b = f"P:{row}:{column}" if interior else None
            edge_id = f"H:{row}:{column}"
            segments, params = (_connector(seed_text, edge_id, "H", start, end)
                                if interior else (_straight(start, end), None))
            edges.append(EdgeRecord(edge_id, "H", start, end, segments, a, b, interior, params))
    for row in range(ROWS):
        for column in range(COLUMNS + 1):
            start = Point(_q(ox + column * CELL_WIDTH_MM), _q(oy + row * CELL_HEIGHT_MM))
            end = Point(start.x, _q(start.y + CELL_HEIGHT_MM))
            interior = 0 < column < COLUMNS
            a = f"P:{row}:{column - 1}" if interior else None
            b = f"P:{row}:{column}" if interior else None
            edge_id = f"V:{row}:{column}"
            segments, params = (_connector(seed_text, edge_id, "V", start, end)
                                if interior else (_straight(start, end), None))
            edges.append(EdgeRecord(edge_id, "V", start, end, segments, a, b, interior, params))
    return PuzzleGeometry(SCHEMA_VERSION, seed_text, COLUMNS, ROWS, SCENE_WIDTH_MM,
                          SCENE_HEIGHT_MM, 1.0, Point(*GRID_ORIGIN_MM), CELL_WIDTH_MM,
                          CELL_HEIGHT_MM, pieces, tuple(edges))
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
