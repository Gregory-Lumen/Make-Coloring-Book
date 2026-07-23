"""Standee dimension derivation for aspect-ratio-locked forms."""

from __future__ import annotations

from math import floor

from keychain_limits import A4_PRINTABLE_HEIGHT_MM, A4_PRINTABLE_WIDTH_MM
from web.forms import FormValidationError

CUT_ENVELOPE_HEADROOM_MM = 0.5


def _rounded(value: float) -> float:
    return round(value, 1)


def apply_locked_aspect_ratio(
    submitted: dict[str, object],
    aspect_ratio: float,
) -> None:
    locked = str(submitted.get("lock_aspect_ratio", "")).casefold() in {
        "1",
        "true",
        "yes",
        "on",
    }
    driver = str(submitted.get("aspect_ratio_driver", "")).casefold()
    if not locked or driver not in {"width", "height"}:
        return
    try:
        if driver == "width":
            submitted["height_mm"] = str(
                _rounded(float(submitted["width_mm"]) / aspect_ratio)
            )
        else:
            submitted["width_mm"] = str(
                _rounded(float(submitted["height_mm"]) * aspect_ratio)
            )
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
        raise FormValidationError(
            "Locked aspect ratio requires a valid width or height."
        ) from exc


def _fit_to_printable_page(
    width_mm: float,
    height_mm: float,
    border_margin_mm: float,
) -> tuple[float, float]:
    orientations = (
        (
            A4_PRINTABLE_WIDTH_MM
            - 2 * border_margin_mm
            - CUT_ENVELOPE_HEADROOM_MM,
            A4_PRINTABLE_HEIGHT_MM
            - 2 * border_margin_mm
            - CUT_ENVELOPE_HEADROOM_MM,
        ),
        (
            A4_PRINTABLE_HEIGHT_MM
            - 2 * border_margin_mm
            - CUT_ENVELOPE_HEADROOM_MM,
            A4_PRINTABLE_WIDTH_MM
            - 2 * border_margin_mm
            - CUT_ENVELOPE_HEADROOM_MM,
        ),
    )
    if any(width <= 0 or height <= 0 for width, height in orientations):
        raise FormValidationError("The standee border margin leaves no printable area.")

    maximum_width, maximum_height = max(
        orientations,
        key=lambda bounds: min(
            1.0,
            bounds[0] / width_mm,
            bounds[1] / height_mm,
        ),
    )
    scale = min(
        1.0,
        maximum_width / width_mm,
        maximum_height / height_mm,
    )
    scaled_width = width_mm * scale
    scaled_height = height_mm * scale
    rounded_width = _rounded(scaled_width)
    rounded_height = _rounded(scaled_height)
    if rounded_width > maximum_width:
        rounded_width = floor(scaled_width * 10) / 10
    if rounded_height > maximum_height:
        rounded_height = floor(scaled_height * 10) / 10
    return rounded_width, rounded_height


def resolve_standee_settings(
    settings: dict[str, object],
    aspect_ratio: float,
) -> dict[str, object]:
    resolved = dict(settings)
    try:
        width = float(resolved["width_mm"])
        height = float(resolved["height_mm"])
        border_margin = float(resolved.get("border_margin_mm", 7.0))
    except (KeyError, TypeError, ValueError) as exc:
        raise FormValidationError("Standee dimensions must be valid numbers.") from exc
    if width <= 0 or height <= 0 or border_margin <= 0:
        raise FormValidationError("Standee dimensions and border margin must be positive.")
    if bool(resolved.get("lock_aspect_ratio", False)):
        if aspect_ratio <= 0:
            raise FormValidationError("The artwork aspect ratio must be positive.")
        width = height * aspect_ratio
    width, height = _fit_to_printable_page(width, height, border_margin)
    resolved["width_mm"] = width
    resolved["height_mm"] = height
    return resolved
