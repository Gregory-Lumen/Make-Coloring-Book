"""Validation and nominal-envelope calculations for keychains."""

from __future__ import annotations

from math import isfinite

from geometry_support import InvalidGeometryRequestError
from keychain_limits import (
    A4_PRINTABLE_HEIGHT_MM,
    A4_PRINTABLE_WIDTH_MM,
    KEYCHAIN_BRIDGE_GAP_MIN_MM,
    KEYCHAIN_OUTER_MARGIN_MIN_MM,
    MAX_KEYCHAIN_HOLE_DIAMETER_MM,
    MAX_KEYCHAIN_MM,
    MAX_KEYCHAIN_SAFE_WEB_MM,
)


def positive(name: str, value: object, maximum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidGeometryRequestError(f"{name} must be a positive number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise InvalidGeometryRequestError(f"{name} must be a positive number") from exc
    if not isfinite(number) or number <= 0:
        raise InvalidGeometryRequestError(f"{name} must be a positive number")
    if maximum is not None and number > maximum:
        raise InvalidGeometryRequestError(f"{name} may not exceed {maximum:g}")
    return number


def nonnegative(name: str, value: object, maximum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidGeometryRequestError(f"{name} must be zero or greater")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise InvalidGeometryRequestError(f"{name} must be zero or greater") from exc
    if not isfinite(number) or number < 0:
        raise InvalidGeometryRequestError(f"{name} must be zero or greater")
    if maximum is not None and number > maximum:
        raise InvalidGeometryRequestError(f"{name} may not exceed {maximum:g}")
    return number


def tab_dimensions(diameter: float, web: float) -> tuple[float, float, float]:
    safe_radius = diameter / 2 + web
    outer_margin = max(KEYCHAIN_OUTER_MARGIN_MIN_MM, web)
    tab_radius = safe_radius + outer_margin
    bridge_gap = max(KEYCHAIN_BRIDGE_GAP_MIN_MM, web)
    return tab_radius, 2 * tab_radius, 2 * tab_radius + bridge_gap


def keychain_finished_dimensions(
    artwork_width_mm: float,
    artwork_height_mm: float,
    hole_diameter_mm: float = 6.0,
    safe_web_mm: float = 2.0,
) -> tuple[float, float]:
    """Return the nominal finished envelope used by every keychain output."""
    width = positive("width_mm", artwork_width_mm, MAX_KEYCHAIN_MM)
    height = positive("height_mm", artwork_height_mm, MAX_KEYCHAIN_MM)
    diameter = positive(
        "hole_diameter_mm",
        hole_diameter_mm,
        MAX_KEYCHAIN_HOLE_DIAMETER_MM,
    )
    web = nonnegative("safe_web_mm", safe_web_mm, MAX_KEYCHAIN_SAFE_WEB_MM)
    _, tab_width, extension = tab_dimensions(diameter, web)
    finished_width = max(width, tab_width)
    finished_height = height + extension
    portrait = (
        finished_width <= A4_PRINTABLE_WIDTH_MM + 1e-7
        and finished_height <= A4_PRINTABLE_HEIGHT_MM + 1e-7
    )
    landscape = (
        finished_width <= A4_PRINTABLE_HEIGHT_MM + 1e-7
        and finished_height <= A4_PRINTABLE_WIDTH_MM + 1e-7
    )
    if not portrait and not landscape:
        raise InvalidGeometryRequestError(
            f"Finished keychain {finished_width:g} × {finished_height:g} mm "
            "cannot fit the printable area of an A4 page"
        )
    return finished_width, finished_height
