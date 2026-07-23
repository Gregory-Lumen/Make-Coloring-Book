"""Requests and measured geometry records for two-strip standees."""

from __future__ import annotations

from dataclasses import dataclass

from geometry_support import MeasuredContour, Point

TWO_STAND_RECOMMENDATION_WIDTH_MM = 100.0
DEFAULT_STAND_DEPTH_MM = 35.0
DEFAULT_FORWARD_DEPTH_MM = 10.0
DEFAULT_STRIP_HEIGHT_MM = 20.0
DEFAULT_ANCHOR_SPAN_MM = 30.0
DEFAULT_REAR_OVERHANG_MM = 5.0
DEFAULT_BORDER_MARGIN_MM = 7.0
MAX_STANDEE_AXIS_MM = 300.0


@dataclass(frozen=True)
class StandeeRequest:
    width_mm: float
    height_mm: float
    thickness_mm: float = 3.0
    fit_allowance_mm: float = 1.0
    stand_count: int | None = None
    stand_depth_mm: float = DEFAULT_STAND_DEPTH_MM
    forward_depth_mm: float = DEFAULT_FORWARD_DEPTH_MM
    strip_height_mm: float = DEFAULT_STRIP_HEIGHT_MM
    anchor_span_mm: float = DEFAULT_ANCHOR_SPAN_MM
    rear_overhang_mm: float = DEFAULT_REAR_OVERHANG_MM
    border_margin_mm: float = DEFAULT_BORDER_MARGIN_MM
    minimum_material_mm: float = 3.0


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
class StandStrip:
    width_mm: float
    height_mm: float
    slots: tuple[StandSlot, StandSlot]
    stand_number: int
    side: str

    @property
    def outline(self) -> tuple[Point, ...]:
        return (
            (0.0, 0.0),
            (self.width_mm, 0.0),
            (self.width_mm, self.height_mm),
            (0.0, self.height_mm),
            (0.0, 0.0),
        )

    @property
    def path(self) -> tuple[Point, ...]:
        return self.outline


@dataclass(frozen=True)
class StandeeGeometry:
    contour: MeasuredContour
    artwork_contour: MeasuredContour
    artwork_offset_mm: Point
    artwork_crop: tuple[float, float, float, float]
    slots: tuple[StandSlot, ...]
    strips: tuple[StandStrip, ...]
    recommended_stand_count: int
    stand_count: int
    thickness_mm: float
    fit_allowance_mm: float
    stand_depth_mm: float
    forward_depth_mm: float
    strip_height_mm: float
    anchor_span_mm: float
    rear_overhang_mm: float
    border_margin_mm: float

    @property
    def slot_width_mm(self) -> float:
        return self.slots[0].width_mm

    @property
    def rear_slot_width_mm(self) -> float:
        return self.strips[0].slots[1].width_mm

    @property
    def notch_depth_mm(self) -> float:
        return self.strip_height_mm / 2

    @property
    def artwork_width_mm(self) -> float:
        return self.artwork_contour.width_mm

    @property
    def artwork_height_mm(self) -> float:
        return self.artwork_contour.height_mm

    @property
    def artwork_clip_path(self) -> tuple[Point, ...]:
        offset_x, offset_y = self.artwork_offset_mm
        return tuple(
            (offset_x + x, offset_y + y)
            for x, y in self.artwork_contour.path
        )
