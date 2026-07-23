"""Shared measured polygon primitives."""

from __future__ import annotations

from dataclasses import dataclass
from math import hypot, isfinite
from typing import Iterable

from contour import ContourResult

Point = tuple[float, float]


class GeometryError(ValueError):
    """Base error for impossible or unsafe measured geometry."""


class InvalidGeometryRequestError(GeometryError):
    """Raised when a request contains invalid measured dimensions."""


class UnsafeHoleError(GeometryError):
    """Raised when a keychain hole cannot be safely contained."""


class ImpossibleKeychainError(GeometryError):
    """Raised when a connected keychain tab cannot be constructed safely."""


class ImpossibleStandeeError(GeometryError):
    """Raised when a standee body slot or stand strip cannot be manufactured."""


class PolygonError(GeometryError):
    """Raised for malformed contour polygons."""


def bounds(points: Iterable[Point]) -> tuple[float, float, float, float]:
    values = tuple(points)
    if len(values) < 3:
        raise PolygonError("A contour must contain at least three points")
    if any(not all(isfinite(value) for value in point) for point in values):
        raise PolygonError("A contour contains a non-finite coordinate")
    return (
        min(point[0] for point in values),
        min(point[1] for point in values),
        max(point[0] for point in values),
        max(point[1] for point in values),
    )


def point_on_segment(point: Point, first: Point, second: Point, epsilon: float) -> bool:
    cross = (point[0] - first[0]) * (second[1] - first[1]) - (
        point[1] - first[1]
    ) * (second[0] - first[0])
    if abs(cross) > epsilon:
        return False
    return (
        min(first[0], second[0]) - epsilon <= point[0] <= max(first[0], second[0]) + epsilon
        and min(first[1], second[1]) - epsilon
        <= point[1]
        <= max(first[1], second[1]) + epsilon
    )


def contains(polygon: tuple[Point, ...], point: Point, epsilon: float = 1e-7) -> bool:
    inside = False
    for first, second in zip(polygon, polygon[1:] + polygon[:1]):
        if point_on_segment(point, first, second, epsilon):
            return True
        if (first[1] > point[1]) != (second[1] > point[1]):
            crossing = (second[0] - first[0]) * (point[1] - first[1]) / (
                second[1] - first[1]
            ) + first[0]
            if point[0] < crossing:
                inside = not inside
    return inside


def segment_distance(point: Point, first: Point, second: Point) -> float:
    dx, dy = second[0] - first[0], second[1] - first[1]
    if dx == dy == 0:
        return hypot(point[0] - first[0], point[1] - first[1])
    scale = ((point[0] - first[0]) * dx + (point[1] - first[1]) * dy) / (
        dx * dx + dy * dy
    )
    scale = max(0.0, min(1.0, scale))
    return hypot(
        point[0] - (first[0] + scale * dx),
        point[1] - (first[1] + scale * dy),
    )


def polygon_path(points: Iterable[Point]) -> str:
    values = tuple(points)
    return " ".join(
        f"{'M' if index == 0 else 'L'} {x:.4f} {y:.4f}"
        for index, (x, y) in enumerate(values)
    ) + " Z"


@dataclass(frozen=True)
class MeasuredContour:
    """A contour whose bounding box is exactly the requested millimetres."""

    width_mm: float
    height_mm: float
    path: tuple[Point, ...]

    @classmethod
    def from_contour(
        cls, contour: ContourResult, width_mm: float, height_mm: float
    ) -> "MeasuredContour":
        if width_mm <= 0 or height_mm <= 0 or not all(
            isfinite(value) for value in (width_mm, height_mm)
        ):
            raise GeometryError("Measured contour dimensions must be positive")
        source = tuple(contour.path)
        min_x, min_y, max_x, max_y = bounds(source)
        source_width, source_height = max_x - min_x, max_y - min_y
        if source_width <= 0 or source_height <= 0:
            raise PolygonError("Contour has no measurable bounding box")
        mapped = tuple(
            (
                (x - min_x) / source_width * width_mm,
                (y - min_y) / source_height * height_mm,
            )
            for x, y in source
        )
        if mapped[0] != mapped[-1]:
            mapped += (mapped[0],)
        return cls(width_mm, height_mm, mapped)

    @property
    def closed_path(self) -> tuple[Point, ...]:
        return self.path

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        return bounds(self.path)

    def contains(self, point: Point, margin_mm: float = 0.0) -> bool:
        if margin_mm <= 0:
            return contains(self.path, point)
        return contains(self.path, point) and min(
            segment_distance(point, first, second)
            for first, second in zip(self.path, self.path[1:])
        ) >= margin_mm - 1e-7

    def svg_path(self, x_mm: float = 0, y_mm: float = 0) -> str:
        return polygon_path((x_mm + x, y_mm + y) for x, y in self.path)
