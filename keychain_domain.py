"""Validated keychain request and geometry data objects."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import NamedTuple

from geometry_support import InvalidGeometryRequestError, MeasuredContour, Point
from keychain_dimensions import keychain_finished_dimensions, nonnegative, positive
from keychain_limits import (
    MAX_KEYCHAIN_HOLE_DIAMETER_MM,
    MAX_KEYCHAIN_MM,
    MAX_KEYCHAIN_SAFE_WEB_MM,
)


class Bounds(NamedTuple):
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float

    @property
    def right_mm(self) -> float:
        return self.x_mm + self.width_mm

    @property
    def bottom_mm(self) -> float:
        return self.y_mm + self.height_mm

    @property
    def left_mm(self) -> float:
        return self.x_mm

    @property
    def top_mm(self) -> float:
        return self.y_mm


@dataclass(frozen=True)
class HoleGeometry:
    center_mm: Point
    diameter_mm: float
    safe_web_mm: float

    def __post_init__(self) -> None:
        try:
            valid_center = (
                isinstance(self.center_mm, (tuple, list))
                and len(self.center_mm) == 2
                and all(
                    not isinstance(value, bool)
                    and isinstance(value, (int, float))
                    and isfinite(float(value))
                    for value in self.center_mm
                )
            )
        except (TypeError, ValueError, OverflowError):
            valid_center = False
        if not valid_center:
            raise InvalidGeometryRequestError("The hole center must be finite")
        object.__setattr__(
            self,
            "diameter_mm",
            positive(
                "hole_diameter_mm",
                self.diameter_mm,
                MAX_KEYCHAIN_HOLE_DIAMETER_MM,
            ),
        )
        object.__setattr__(
            self,
            "safe_web_mm",
            nonnegative("safe_web_mm", self.safe_web_mm, MAX_KEYCHAIN_SAFE_WEB_MM),
        )

    @property
    def radius_mm(self) -> float:
        return self.diameter_mm / 2

    @property
    def envelope_radius_mm(self) -> float:
        return self.radius_mm + self.safe_web_mm

    @property
    def safe_radius_mm(self) -> float:
        return self.envelope_radius_mm

    @property
    def envelope_bounds_mm(self) -> tuple[float, float, float, float]:
        radius = self.envelope_radius_mm
        return (
            self.center_mm[0] - radius,
            self.center_mm[1] - radius,
            self.center_mm[0] + radius,
            self.center_mm[1] + radius,
        )


@dataclass(frozen=True)
class KeychainRequest:
    width_mm: float | None = None
    height_mm: float | None = None
    hole_diameter_mm: float = 6.0
    safe_web_mm: float = 2.0
    artwork_width_mm: float | None = None
    artwork_height_mm: float | None = None

    def __post_init__(self) -> None:
        for primary, alias, name in (
            ("width_mm", "artwork_width_mm", "width_mm"),
            ("height_mm", "artwork_height_mm", "height_mm"),
        ):
            value = getattr(self, primary)
            alternate = getattr(self, alias)
            if value is not None:
                value = positive(name, value, MAX_KEYCHAIN_MM)
                object.__setattr__(self, primary, value)
            if alternate is not None:
                alternate = positive(
                    f"artwork_{name.removesuffix('_mm')}_mm",
                    alternate,
                    MAX_KEYCHAIN_MM,
                )
                object.__setattr__(self, alias, alternate)
            if value is not None and alternate is not None and value != alternate:
                raise InvalidGeometryRequestError(
                    f"{name} and artwork_{name.removesuffix('_mm')}_mm disagree"
                )
            if value is None and alternate is not None:
                object.__setattr__(self, primary, alternate)
            elif alternate is None and value is not None:
                object.__setattr__(self, alias, value)
        positive(
            "hole_diameter_mm",
            self.hole_diameter_mm,
            MAX_KEYCHAIN_HOLE_DIAMETER_MM,
        )
        nonnegative("safe_web_mm", self.safe_web_mm, MAX_KEYCHAIN_SAFE_WEB_MM)
        if self.width_mm is not None and self.height_mm is not None:
            keychain_finished_dimensions(
                self.width_mm,
                self.height_mm,
                self.hole_diameter_mm,
                self.safe_web_mm,
            )


@dataclass(frozen=True)
class KeychainGeometry:
    """A finished cut outline plus an independently placed body artwork clip."""

    contour: MeasuredContour
    hole: HoleGeometry
    artwork_contour: MeasuredContour | None = None
    artwork_offset_mm: Point = (0.0, 0.0)
    artwork_crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    artwork_clip_path: tuple[Point, ...] | None = None
    artwork_width_mm: float | None = None
    artwork_height_mm: float | None = None
    tab_center_mm: Point = (0.0, 0.0)
    tab_width_mm: float = 0.0
    tab_height_mm: float = 0.0
    bridge_width_mm: float = 0.0
    extension_height_mm: float = 0.0
    neck_anchor_mm: Point = (0.0, 0.0)

    def __post_init__(self) -> None:
        body = self.artwork_contour or self.contour
        object.__setattr__(self, "artwork_contour", body)
        object.__setattr__(
            self,
            "artwork_width_mm",
            body.width_mm if self.artwork_width_mm is None else self.artwork_width_mm,
        )
        object.__setattr__(
            self,
            "artwork_height_mm",
            body.height_mm if self.artwork_height_mm is None else self.artwork_height_mm,
        )
        if self.artwork_clip_path is None:
            object.__setattr__(
                self,
                "artwork_clip_path",
                tuple(
                    (self.artwork_offset_mm[0] + x, self.artwork_offset_mm[1] + y)
                    for x, y in body.path
                ),
            )

    @property
    def width_mm(self) -> float:
        return self.contour.width_mm

    @property
    def height_mm(self) -> float:
        return self.contour.height_mm

    @property
    def finished_width_mm(self) -> float:
        return self.width_mm

    @property
    def finished_height_mm(self) -> float:
        return self.height_mm

    @property
    def final_width_mm(self) -> float:
        return self.width_mm

    @property
    def final_height_mm(self) -> float:
        return self.height_mm

    @property
    def finished_bounds(self) -> Bounds:
        return Bounds(0.0, 0.0, self.width_mm, self.height_mm)

    @property
    def final_bounds(self) -> Bounds:
        return self.finished_bounds

    @property
    def artwork_bounds(self) -> Bounds:
        return Bounds(
            self.artwork_offset_mm[0],
            self.artwork_offset_mm[1],
            float(self.artwork_width_mm),
            float(self.artwork_height_mm),
        )

    @property
    def artwork_bounds_mm(self) -> Bounds:
        return self.artwork_bounds

    @property
    def artwork_path(self) -> tuple[Point, ...]:
        return self.artwork_clip_path or ()

    @property
    def body_contour(self) -> MeasuredContour:
        return self.artwork_contour

    @property
    def cut_contour(self) -> MeasuredContour:
        return self.contour

    @property
    def outer_contour(self) -> MeasuredContour:
        return self.contour

    @property
    def path(self) -> tuple[Point, ...]:
        return self.contour.path

    @property
    def outer_path(self) -> tuple[Point, ...]:
        return self.contour.path

    @property
    def cut_path(self) -> tuple[Point, ...]:
        return self.contour.path

    @property
    def tab_extension_mm(self) -> float:
        return self.extension_height_mm

    @property
    def anchor_mm(self) -> Point:
        return self.neck_anchor_mm
