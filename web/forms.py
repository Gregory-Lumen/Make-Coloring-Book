"""Validated form parsing for project creation and generation controls."""

from __future__ import annotations

from math import isfinite
from typing import Any

from geometry import (
    MAX_KEYCHAIN_HOLE_DIAMETER_MM,
    MAX_KEYCHAIN_MM,
    MAX_KEYCHAIN_SAFE_WEB_MM,
    keychain_finished_dimensions,
)
from geometry_support import GeometryError
from standee_geometry import (
    DEFAULT_ANCHOR_SPAN_MM,
    DEFAULT_BORDER_MARGIN_MM,
    DEFAULT_FORWARD_DEPTH_MM,
    DEFAULT_REAR_OVERHANG_MM,
    DEFAULT_STAND_DEPTH_MM,
    DEFAULT_STRIP_HEIGHT_MM,
)


class FormValidationError(ValueError):
    """A user-correctable form error."""


def _boolean(data: Any, name: str, *, default: bool = False) -> bool:
    raw = data.get(name)
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    value = str(raw).strip().casefold()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off", ""}:
        return False
    raise FormValidationError(
        f"{name.replace('_', ' ').capitalize()} must be true or false."
    )


def _number(
    data: Any,
    name: str,
    *,
    default: float | None = None,
    minimum: float = 0,
    inclusive: bool = False,
    maximum: float | None = None,
) -> float:
    raw = data.get(name)
    if raw is None and default is not None:
        return default
    if raw in (None, ""):
        raise FormValidationError(f"{name.replace('_', ' ').capitalize()} is required.")
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise FormValidationError(f"{name.replace('_', ' ').capitalize()} must be a number.") from exc
    invalid = value < minimum if inclusive else value <= minimum
    if not isfinite(value) or invalid:
        comparator = "greater than or equal to" if inclusive else "greater than"
        raise FormValidationError(f"{name.replace('_', ' ').capitalize()} must be {comparator} {minimum:g}.")
    if maximum is not None and value > maximum:
        raise FormValidationError(
            f"{name.replace('_', ' ').capitalize()} may not exceed {maximum:g}."
        )
    return value


def _fraction(data: Any, primary: str, alias: str, default: float) -> float:
    raw = data.get(primary, data.get(alias, default))
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise FormValidationError(f"{primary.replace('_', ' ').capitalize()} must be between 0 and 1.") from exc
    if not isfinite(value) or not 0 <= value <= 1:
        raise FormValidationError(f"{primary.replace('_', ' ').capitalize()} must be between 0 and 1.")
    return value


def project_inputs(data: Any) -> tuple[str, str, str, dict[str, Any]]:
    project_type = str(data.get("project_type", "")).strip().casefold()
    if project_type not in {"keychain", "standee"}:
        raise FormValidationError("Choose Keychain or Standee.")
    prompt = str(data.get("prompt", "")).strip()
    if not prompt:
        raise FormValidationError("Scene prompt is required.")
    style = str(data.get("style", "")).strip()
    width = _number(data, "width_mm")
    height = _number(data, "height_mm")
    if project_type == "keychain" and (width > MAX_KEYCHAIN_MM or height > MAX_KEYCHAIN_MM):
        raise FormValidationError(
            f"Keychain artwork dimensions may not exceed {MAX_KEYCHAIN_MM:g} mm."
        )
    settings = {
        "width_mm": width,
        "height_mm": height,
        "simplify_tolerance": _fraction(data, "simplify_tolerance", "contour_simplification", 0.002),
        "padding": _fraction(data, "padding", "contour_padding", 0.0),
        "isolation_mode": str(data.get("isolation_mode", "alpha")),
    }
    if settings["isolation_mode"] not in {"alpha", "opaque-white"}:
        raise FormValidationError("Isolation mode must be alpha or opaque-white.")
    if project_type == "keychain":
        settings["hole_diameter_mm"] = _number(
            data,
            "hole_diameter_mm",
            default=6.0,
            maximum=MAX_KEYCHAIN_HOLE_DIAMETER_MM,
        )
        settings["safe_web_mm"] = _number(
            data,
            "safe_web_mm",
            default=2.0,
            inclusive=True,
            maximum=MAX_KEYCHAIN_SAFE_WEB_MM,
        )
        try:
            keychain_finished_dimensions(
                width,
                height,
                settings["hole_diameter_mm"],
                settings["safe_web_mm"],
            )
        except GeometryError as exc:
            raise FormValidationError(str(exc)) from exc
    else:
        settings["thickness_mm"] = _number(data, "thickness_mm", default=3.0)
        settings["fit_allowance_mm"] = _number(data, "fit_allowance_mm", default=1.0)
        settings["stand_depth_mm"] = _number(
            data,
            "stand_depth_mm",
            default=DEFAULT_STAND_DEPTH_MM,
        )
        settings["forward_depth_mm"] = _number(
            data,
            "forward_depth_mm",
            default=DEFAULT_FORWARD_DEPTH_MM,
        )
        settings["strip_height_mm"] = _number(
            data,
            "strip_height_mm",
            default=DEFAULT_STRIP_HEIGHT_MM,
        )
        settings["anchor_span_mm"] = _number(
            data,
            "anchor_span_mm",
            default=DEFAULT_ANCHOR_SPAN_MM,
        )
        settings["rear_overhang_mm"] = _number(
            data,
            "rear_overhang_mm",
            default=DEFAULT_REAR_OVERHANG_MM,
        )
        settings["border_margin_mm"] = _number(
            data,
            "border_margin_mm",
            default=DEFAULT_BORDER_MARGIN_MM,
            maximum=20.0,
        )
        settings["lock_aspect_ratio"] = _boolean(
            data,
            "lock_aspect_ratio",
        )
        stand_count = str(data.get("stand_count", "auto")).casefold()
        if stand_count not in {"auto", "1", "2"}:
            raise FormValidationError("Stand count must be Auto, 1, or 2.")
        settings["stand_count"] = None if stand_count == "auto" else int(stand_count)
    return project_type, prompt, style, settings


def contour_updates(data: Any, current: dict[str, Any]) -> dict[str, Any]:
    """Validate only contour controls for a no-Azure rebuild."""
    settings = dict(current)
    for primary, alias in (("simplify_tolerance", "contour_simplification"), ("padding", "contour_padding")):
        if primary in data or alias in data:
            settings[primary] = _fraction(data, primary, alias, float(settings[primary]))
    if "isolation_mode" in data:
        mode = str(data["isolation_mode"])
        if mode not in {"alpha", "opaque-white"}:
            raise FormValidationError("Isolation mode must be alpha or opaque-white.")
        settings["isolation_mode"] = mode
    return settings
