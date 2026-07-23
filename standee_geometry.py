"""Measured perpendicular-slot standee geometry."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

from contour import ContourResult
from geometry_support import (
    ImpossibleStandeeError,
    InvalidGeometryRequestError,
    MeasuredContour,
    Point,
    contains,
)

TWO_FOOT_RECOMMENDATION_WIDTH_MM = 120.0
_BOUNDARY_EPSILON_MM = 1e-7


def _positive(name: str, value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not isfinite(float(value))
        or float(value) <= 0
    ):
        raise InvalidGeometryRequestError(f"{name} must be a positive number")
    return float(value)


def _nonnegative(name: str, value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not isfinite(float(value))
        or float(value) < 0
    ):
        raise InvalidGeometryRequestError(f"{name} must be zero or greater")
    return float(value)


@dataclass(frozen=True)
class StandeeRequest:
    width_mm: float
    height_mm: float
    thickness_mm: float = 3.0
    fit_allowance_mm: float = 1.0
    stand_count: int | None = None
    minimum_material_mm: float = 3.0
    edge_margin_mm: float = 10.0
    minimum_foot_spacing_mm: float = 20.0


@dataclass(frozen=True)
class StandSlot:
    center_x_mm: float
    width_mm: float
    depth_mm: float
    opening: str

    @property
    def left_mm(self) -> float:
        return self.center_x_mm - self.width_mm / 2

    @property
    def right_mm(self) -> float:
        return self.center_x_mm + self.width_mm / 2


@dataclass(frozen=True)
class FootGeometry:
    width_mm: float
    height_mm: float
    slot: StandSlot
    angle_degrees: int = 90

    @property
    def outline(self) -> tuple[Point, ...]:
        return (
            (0.0, self.height_mm),
            (self.width_mm, self.height_mm),
            (self.width_mm / 2, 0.0),
            (0.0, self.height_mm),
        )

    @property
    def path(self) -> tuple[Point, ...]:
        return self.outline


@dataclass(frozen=True)
class StandeeGeometry:
    contour: MeasuredContour
    slots: tuple[StandSlot, ...]
    feet: tuple[FootGeometry, ...]
    recommended_stand_count: int
    stand_count: int
    thickness_mm: float
    fit_allowance_mm: float

    @property
    def slot_width_mm(self) -> float:
        return self.thickness_mm + self.fit_allowance_mm


def recommend_stand_count(width_mm: float) -> int:
    """Use two feet at 120 mm and above; keep this threshold easy to tune."""
    width = _positive("width_mm", width_mm)
    return 2 if width >= TWO_FOOT_RECOMMENDATION_WIDTH_MM else 1


def _segment_intersects_rectangle(
    first: Point,
    second: Point,
    left: float,
    top: float,
    right: float,
    bottom: float,
) -> bool:
    """Return whether a segment intersects a closed axis-aligned rectangle."""
    dx = second[0] - first[0]
    dy = second[1] - first[1]
    lower, upper = 0.0, 1.0
    for direction, offset in (
        (-dx, first[0] - left),
        (dx, right - first[0]),
        (-dy, first[1] - top),
        (dy, bottom - first[1]),
    ):
        if abs(direction) <= _BOUNDARY_EPSILON_MM:
            if offset < -_BOUNDARY_EPSILON_MM:
                return False
            continue
        ratio = offset / direction
        if direction < 0:
            if ratio > upper + _BOUNDARY_EPSILON_MM:
                return False
            lower = max(lower, ratio)
        else:
            if ratio < lower - _BOUNDARY_EPSILON_MM:
                return False
            upper = min(upper, ratio)
    return lower <= upper + _BOUNDARY_EPSILON_MM


def _validate_slot_region(
    contour: MeasuredContour, slot: StandSlot, minimum_material: float
) -> None:
    top = contour.height_mm - slot.depth_mm
    # Leave a small physical mouth tolerance for raster-traced rounded bottoms.
    bottom_probe = contour.height_mm - min(0.1, contour.height_mm / 100)
    corners = (
        (slot.left_mm, top),
        (slot.right_mm, top),
        (slot.left_mm, bottom_probe),
        (slot.right_mm, bottom_probe),
    )
    if any(not contains(contour.path, point) for point in corners):
        raise ImpossibleStandeeError(
            "A body slot would leave the standee contour or intersect its edge"
        )
    if top < minimum_material:
        raise ImpossibleStandeeError("The body slot leaves too little material")

    # The bottom edge is the only boundary allowed to meet the slot. Removing
    # a tiny physical tolerance from it leaves the intended exterior mouth
    # outside this intersection test.
    for first, second in zip(contour.path, contour.path[1:]):
        if _segment_intersects_rectangle(
            first,
            second,
            slot.left_mm,
            top,
            slot.right_mm,
            bottom_probe,
        ):
            raise ImpossibleStandeeError(
                "A body slot intersects a contour edge inside its mating channel"
            )


def _validate_body_slot(
    contour: MeasuredContour, slot: StandSlot, minimum_material: float
) -> None:
    _validate_slot_region(contour, slot, minimum_material)


def _make_foot(width: float, height: float, slot_width: float, minimum: float) -> FootGeometry:
    depth = height / 2
    width_at_slot = width * depth / height
    if width_at_slot < slot_width + 2 * minimum:
        raise ImpossibleStandeeError("A foot slot leaves too little triangular material")
    return FootGeometry(width, height, StandSlot(width / 2, slot_width, depth, "top"))


def build_standee(
    contour: ContourResult, request: StandeeRequest
) -> StandeeGeometry:
    width = _positive("width_mm", request.width_mm)
    height = _positive("height_mm", request.height_mm)
    thickness = _positive("thickness_mm", request.thickness_mm)
    allowance = _nonnegative("fit_allowance_mm", request.fit_allowance_mm)
    minimum = _positive("minimum_material_mm", request.minimum_material_mm)
    edge = _positive("edge_margin_mm", request.edge_margin_mm)
    spacing = _positive("minimum_foot_spacing_mm", request.minimum_foot_spacing_mm)
    if request.stand_count not in (None, 1, 2):
        raise InvalidGeometryRequestError("stand_count must be 1, 2, or None")
    measured = MeasuredContour.from_contour(contour, width, height)
    slot_width = thickness + allowance
    recommended = recommend_stand_count(width)
    count = recommended if request.stand_count is None else request.stand_count
    if width < slot_width + 2 * edge:
        raise ImpossibleStandeeError("The body is too narrow for a safe slot")
    if height < 2 * minimum:
        raise ImpossibleStandeeError("The body is too short for a half-depth slot")

    if count == 1:
        centers = (width / 2,)
    else:
        centers = (width * 0.25, width * 0.75)
        if centers[0] - slot_width / 2 < edge or width - centers[-1] - slot_width / 2 < edge:
            raise ImpossibleStandeeError("Two feet do not have safe edge margins")
        if centers[1] - centers[0] < slot_width + spacing:
            raise ImpossibleStandeeError("Two feet do not have safe spacing")
    slots = tuple(
        StandSlot(center, slot_width, height / 2, "bottom") for center in centers
    )
    for slot in slots:
        _validate_body_slot(measured, slot, minimum)

    foot_height = max(30.0, min(60.0, height * 0.35))
    foot_width = max(28.0, min(48.0, width / (count + 1)))
    feet = tuple(_make_foot(foot_width, foot_height, slot_width, minimum) for _ in centers)
    return StandeeGeometry(
        measured, slots, feet, recommended, count, thickness, allowance
    )


create_standee_geometry = build_standee
