"""Measured two-strip triangular standee geometry."""

from __future__ import annotations

from math import hypot

from contour import ContourResult
from geometry_support import (
    ImpossibleStandeeError,
    InvalidGeometryRequestError,
    MeasuredContour,
)
from standee_base import (
    extend_flat_base,
    nonnegative_measure,
    polygon_centroid_x,
    positive_measure,
)
from standee_domain import (
    DEFAULT_ANCHOR_SPAN_MM,
    DEFAULT_BORDER_MARGIN_MM,
    DEFAULT_FORWARD_DEPTH_MM,
    DEFAULT_REAR_OVERHANG_MM,
    DEFAULT_STAND_DEPTH_MM,
    DEFAULT_STRIP_HEIGHT_MM,
    MAX_STANDEE_AXIS_MM,
    TWO_STAND_RECOMMENDATION_WIDTH_MM,
    StandSlot,
    StandStrip,
    StandeeGeometry,
    StandeeRequest,
)
from standee_envelope import create_cuttable_envelope

_MINIMUM_STRIP_END_MATERIAL_MM = 2.0


def recommend_stand_count(width_mm: float) -> int:
    """Use two fixed-size stands when the body is wider than 100 mm."""
    width = positive_measure("width_mm", width_mm)
    return 2 if width > TWO_STAND_RECOMMENDATION_WIDTH_MM else 1


def _slot_centers(
    width: float,
    stand_centers: tuple[float, ...],
    anchor_span: float,
    slot_width: float,
    minimum: float,
) -> tuple[float, ...]:
    centers = tuple(
        anchor
        for stand_center in stand_centers
        for anchor in (
            stand_center - anchor_span / 2,
            stand_center + anchor_span / 2,
        )
    )
    if centers[0] - slot_width / 2 < minimum:
        raise ImpossibleStandeeError("The first body slot is too close to the edge")
    if width - centers[-1] - slot_width / 2 < minimum:
        raise ImpossibleStandeeError("The last body slot is too close to the edge")
    if any(
        right - left < slot_width + 2 * minimum
        for left, right in zip(centers, centers[1:])
    ):
        raise ImpossibleStandeeError("The body slots do not have safe spacing")
    return centers


def _base_and_stand_centers(
    body: MeasuredContour,
    count: int,
    anchor_span: float,
    slot_width: float,
    minimum: float,
    base_height: float,
):
    if count == 1:
        required_half_width = anchor_span / 2 + slot_width / 2 + minimum
        initial_center = polygon_centroid_x(body.path)
        initial = extend_flat_base(
            body,
            initial_center,
            required_half_width,
            base_height,
        )
        adjusted_center = (
            polygon_centroid_x(initial.contour.path)
            - initial.artwork_offset_x_mm
        )
        base = extend_flat_base(
            body,
            adjusted_center,
            required_half_width,
            base_height,
        )
        return base, (polygon_centroid_x(base.contour.path),)

    nominal_stand_centers = (body.width_mm * 0.25, body.width_mm * 0.75)
    nominal_slots = tuple(
        anchor
        for stand_center in nominal_stand_centers
        for anchor in (
            stand_center - anchor_span / 2,
            stand_center + anchor_span / 2,
        )
    )
    base_center = body.width_mm / 2
    required_half_width = (
        max(abs(center - base_center) for center in nominal_slots)
        + slot_width / 2
        + minimum
    )
    base = extend_flat_base(
        body,
        base_center,
        required_half_width,
        base_height,
    )
    return base, tuple(
        center + base.artwork_offset_x_mm
        for center in nominal_stand_centers
    )


def _build_strips(
    count: int,
    anchor_span: float,
    stand_depth: float,
    forward_depth: float,
    rear_overhang: float,
    strip_height: float,
    body_slot_width: float,
    rear_slot_width: float,
    minimum: float,
) -> tuple[StandStrip, ...]:
    body_to_joint = hypot(stand_depth, anchor_span / 2)
    front_length = body_to_joint * forward_depth / stand_depth
    strip_length = front_length + body_to_joint + rear_overhang
    if front_length < body_slot_width / 2 + minimum:
        raise ImpossibleStandeeError("The strip has too little material ahead of the body")
    if rear_overhang < rear_slot_width / 2 + _MINIMUM_STRIP_END_MATERIAL_MM:
        raise ImpossibleStandeeError("The strip has too little rear joint overhang")
    body_slot = StandSlot(
        front_length,
        body_slot_width,
        strip_height / 2,
        "top",
    )
    rear_center = front_length + body_to_joint
    strips = []
    for stand_number in range(1, count + 1):
        for side, rear_opening in (("left", "top"), ("right", "bottom")):
            rear_slot = StandSlot(
                rear_center,
                rear_slot_width,
                strip_height / 2,
                rear_opening,
            )
            strips.append(
                StandStrip(
                    strip_length,
                    strip_height,
                    (body_slot, rear_slot),
                    stand_number,
                    side,
                )
            )
    return tuple(strips)


def build_standee(
    contour: ContourResult,
    request: StandeeRequest,
) -> StandeeGeometry:
    width = positive_measure("width_mm", request.width_mm)
    height = positive_measure("height_mm", request.height_mm)
    if width > MAX_STANDEE_AXIS_MM or height > MAX_STANDEE_AXIS_MM:
        raise InvalidGeometryRequestError(
            f"Standee dimensions may not exceed {MAX_STANDEE_AXIS_MM:g} mm"
        )
    thickness = positive_measure("thickness_mm", request.thickness_mm)
    allowance = nonnegative_measure(
        "fit_allowance_mm",
        request.fit_allowance_mm,
    )
    stand_depth = positive_measure("stand_depth_mm", request.stand_depth_mm)
    forward_depth = nonnegative_measure(
        "forward_depth_mm",
        request.forward_depth_mm,
    )
    strip_height = positive_measure("strip_height_mm", request.strip_height_mm)
    anchor_span = positive_measure("anchor_span_mm", request.anchor_span_mm)
    rear_overhang = positive_measure(
        "rear_overhang_mm",
        request.rear_overhang_mm,
    )
    border_margin = positive_measure(
        "border_margin_mm",
        request.border_margin_mm,
    )
    minimum = positive_measure(
        "minimum_material_mm",
        request.minimum_material_mm,
    )
    if request.stand_count not in (None, 1, 2):
        raise InvalidGeometryRequestError("stand_count must be 1, 2, or None")
    if height <= strip_height / 2 + minimum:
        raise ImpossibleStandeeError("The body is too short for its stand notches")

    recommended = recommend_stand_count(width)
    count = recommended if request.stand_count is None else request.stand_count
    body_to_joint = hypot(stand_depth, anchor_span / 2)
    body_slot_width = thickness * body_to_joint / stand_depth + allowance
    crossing_sine = (
        anchor_span
        * stand_depth
        / (stand_depth * stand_depth + (anchor_span / 2) ** 2)
    )
    rear_slot_width = thickness / crossing_sine + allowance
    measured = MeasuredContour.from_contour(contour, width, height)
    envelope = create_cuttable_envelope(measured, border_margin)
    base, stand_centers = _base_and_stand_centers(
        envelope.contour,
        count,
        anchor_span,
        body_slot_width,
        minimum,
        strip_height / 2,
    )
    centers = _slot_centers(
        base.contour.width_mm,
        stand_centers,
        anchor_span,
        body_slot_width,
        minimum,
    )
    slots = tuple(
        StandSlot(center, body_slot_width, strip_height / 2, "bottom")
        for center in centers
    )
    strips = _build_strips(
        count,
        anchor_span,
        stand_depth,
        forward_depth,
        rear_overhang,
        strip_height,
        body_slot_width,
        rear_slot_width,
        minimum,
    )
    artwork_offset = (
        base.artwork_offset_x_mm + envelope.artwork_offset_mm[0],
        envelope.artwork_offset_mm[1],
    )
    if not all(
        base.contour.contains(
            (artwork_offset[0] + x, artwork_offset[1] + y)
        )
        for x, y in measured.path
    ):
        raise ImpossibleStandeeError(
            "The finished standee contour does not enclose its artwork"
        )
    return StandeeGeometry(
        contour=base.contour,
        artwork_contour=measured,
        artwork_offset_mm=artwork_offset,
        artwork_crop=contour.subject_bounds,
        slots=slots,
        strips=strips,
        recommended_stand_count=recommended,
        stand_count=count,
        thickness_mm=thickness,
        fit_allowance_mm=allowance,
        stand_depth_mm=stand_depth,
        forward_depth_mm=forward_depth,
        strip_height_mm=strip_height,
        anchor_span_mm=anchor_span,
        rear_overhang_mm=rear_overhang,
        border_margin_mm=border_margin,
    )


create_standee_geometry = build_standee
