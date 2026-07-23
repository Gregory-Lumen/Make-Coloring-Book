"""Construction of bounded, centered keychain geometry."""

from __future__ import annotations

from contour import ContourResult
from geometry_support import (
    MeasuredContour,
    UnsafeHoleError,
)
from keychain_dimensions import (
    keychain_finished_dimensions,
    positive,
    nonnegative,
    tab_dimensions,
)
from keychain_domain import HoleGeometry, KeychainGeometry, KeychainRequest
from keychain_geometry import union_tab_and_body
from keychain_limits import (
    MAX_KEYCHAIN_HOLE_DIAMETER_MM,
    MAX_KEYCHAIN_MM,
    MAX_KEYCHAIN_SAFE_WEB_MM,
)


def build_keychain(contour: ContourResult, request: KeychainRequest) -> KeychainGeometry:
    width = positive("width_mm", request.width_mm, MAX_KEYCHAIN_MM)
    height = positive("height_mm", request.height_mm, MAX_KEYCHAIN_MM)
    diameter = positive(
        "hole_diameter_mm",
        request.hole_diameter_mm,
        MAX_KEYCHAIN_HOLE_DIAMETER_MM,
    )
    web = nonnegative("safe_web_mm", request.safe_web_mm, MAX_KEYCHAIN_SAFE_WEB_MM)
    final_width, final_height = keychain_finished_dimensions(
        width, height, diameter, web
    )
    body = MeasuredContour.from_contour(contour, width, height)
    tab_radius, tab_width, extension = tab_dimensions(diameter, web)
    body_x = (final_width - width) / 2
    body_y = extension
    center_x = final_width / 2
    tab_center = (center_x, tab_radius)
    safe_radius = diameter / 2 + web
    hole = HoleGeometry(tab_center, diameter, web)
    if hole.center_mm[1] + safe_radius >= body_y:
        raise UnsafeHoleError("The hole and safe web must remain above the artwork bounds")
    bridge_width = min(
        max(6.0, diameter + 2 * web),
        final_width,
        width,
        tab_width,
        height,
    )
    anchor = (center_x, body_y)
    path, target = union_tab_and_body(
        body,
        (body_x, body_y),
        tab_center,
        tab_radius,
        bridge_width,
        (0.0, 0.0, final_width, final_height),
    )
    shift = (-target[0], -target[1])
    artwork_offset = (body_x + shift[0], body_y + shift[1])
    translated_clip = tuple(
        (artwork_offset[0] + x, artwork_offset[1] + y) for x, y in body.path
    )
    translated_hole = HoleGeometry(
        (hole.center_mm[0] + shift[0], hole.center_mm[1] + shift[1]),
        diameter,
        web,
    )
    final = MeasuredContour(final_width, final_height, path)
    if not final.contains(translated_hole.center_mm, translated_hole.envelope_radius_mm):
        raise UnsafeHoleError("The tab does not leave the requested material web")
    return KeychainGeometry(
        contour=final,
        hole=translated_hole,
        artwork_contour=body,
        artwork_offset_mm=artwork_offset,
        artwork_crop=contour.subject_bounds,
        artwork_clip_path=translated_clip,
        artwork_width_mm=width,
        artwork_height_mm=height,
        tab_center_mm=(tab_center[0] + shift[0], tab_center[1] + shift[1]),
        tab_width_mm=tab_width,
        tab_height_mm=tab_width,
        bridge_width_mm=bridge_width,
        extension_height_mm=artwork_offset[1],
        neck_anchor_mm=(anchor[0] + shift[0], anchor[1] + shift[1]),
    )
