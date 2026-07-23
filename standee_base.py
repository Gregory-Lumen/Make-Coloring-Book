"""Balanced flat-base construction and measured-value validation."""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil, isfinite

from PIL import Image, ImageDraw

from contour_geometry import boundary_loops, simplify_closed
from geometry_support import (
    ImpossibleStandeeError,
    InvalidGeometryRequestError,
    MeasuredContour,
    Point,
)

BASE_RASTER_SCALE = 6.0
BASE_RASTER_PADDING = 2


@dataclass(frozen=True)
class FlatBaseResult:
    contour: MeasuredContour
    artwork_offset_x_mm: float
    base_left_mm: float
    base_right_mm: float


def positive_measure(name: str, value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not isfinite(float(value))
        or float(value) <= 0
    ):
        raise InvalidGeometryRequestError(f"{name} must be a positive number")
    return float(value)


def nonnegative_measure(name: str, value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not isfinite(float(value))
        or float(value) < 0
    ):
        raise InvalidGeometryRequestError(f"{name} must be zero or greater")
    return float(value)


def polygon_centroid_x(points: tuple[Point, ...]) -> float:
    cross_sum = sum(
        first[0] * second[1] - second[0] * first[1]
        for first, second in zip(points, points[1:])
    )
    if abs(cross_sum) < 1e-9:
        raise ImpossibleStandeeError("The standee body has no measurable area")
    weighted_x = sum(
        (first[0] + second[0])
        * (first[0] * second[1] - second[0] * first[1])
        for first, second in zip(points, points[1:])
    )
    return weighted_x / (3 * cross_sum)


def _polygon_area(points: tuple[Point, ...]) -> float:
    return abs(
        sum(
            first[0] * second[1] - second[0] * first[1]
            for first, second in zip(points, points[1:])
        )
        / 2
    )


def _smooth_open_path(points: list[Point], rounds: int = 2) -> list[Point]:
    values = points
    for _ in range(rounds):
        rounded = [values[0]]
        for first, second in zip(values, values[1:]):
            rounded.extend(
                (
                    (
                        first[0] * 0.75 + second[0] * 0.25,
                        first[1] * 0.75 + second[1] * 0.25,
                    ),
                    (
                        first[0] * 0.25 + second[0] * 0.75,
                        first[1] * 0.25 + second[1] * 0.75,
                    ),
                )
            )
        rounded.append(values[-1])
        values = rounded
    return values


def _smooth_above_flat_base(points: list[Point], bottom: float) -> list[Point]:
    values = points[:-1] if points[0] == points[-1] else points
    bottom_indices = [
        index
        for index, (_, y) in enumerate(values)
        if abs(y - bottom) < 1e-7
    ]
    if len(bottom_indices) != 2:
        raise ImpossibleStandeeError(
            "The standee body must have one perfectly flat bottom edge"
        )
    left = min(bottom_indices, key=lambda index: values[index][0])
    right = max(bottom_indices, key=lambda index: values[index][0])

    forward = (
        values[left : right + 1]
        if left < right
        else values[left:] + values[: right + 1]
    )
    reverse = (
        values[right : left + 1]
        if right < left
        else values[right:] + values[: left + 1]
    )
    upper = forward if len(forward) > len(reverse) else list(reversed(reverse))
    if upper[0][0] > upper[-1][0]:
        upper.reverse()
    smoothed = _smooth_open_path(upper)
    return smoothed + [smoothed[0]]


def _mapped_loop(
    loop: tuple[Point, ...],
    envelope_left: float,
    body_height: float,
) -> list[Point]:
    scale = BASE_RASTER_SCALE
    padding = BASE_RASTER_PADDING
    return [
        (
            (x - padding) / scale + envelope_left,
            min(body_height, max(0.0, (y - padding) / scale)),
        )
        for x, y in loop
    ]


def _connected_external_loop(
    loops: tuple[tuple[Point, ...], ...],
    envelope_left: float,
    body: MeasuredContour,
    base_left: float,
    base_right: float,
) -> list[Point]:
    tolerance = 2 / BASE_RASTER_SCALE
    candidates = []
    for loop in loops:
        mapped = _mapped_loop(loop, envelope_left, body.height_mm)
        xs = [point[0] for point in mapped]
        ys = [point[1] for point in mapped]
        if (
            min(ys) <= tolerance
            and max(ys) >= body.height_mm - tolerance
            and min(xs) <= base_left + tolerance
            and max(xs) >= base_right - tolerance
        ):
            candidates.append((loop, mapped))
    if not candidates:
        raise ImpossibleStandeeError(
            "The balanced flat base does not connect to the standee body"
        )
    return max(candidates, key=lambda item: _polygon_area(item[0]))[1]


def extend_flat_base(
    body: MeasuredContour,
    center_x_mm: float,
    required_half_width_mm: float,
    base_height_mm: float,
) -> FlatBaseResult:
    blend_top = max(0.0, body.height_mm - 2 * base_height_mm)
    lower_x = [x for x, y in body.path if y >= blend_top]
    lower_radius = max(
        (abs(x - center_x_mm) for x in lower_x),
        default=0.0,
    )
    base_radius = max(required_half_width_mm, lower_radius)
    base_left = center_x_mm - base_radius
    base_right = center_x_mm + base_radius
    envelope_left = min(0.0, base_left)
    envelope_right = max(body.width_mm, base_right)

    scale = BASE_RASTER_SCALE
    padding = BASE_RASTER_PADDING
    raster_width = ceil((envelope_right - envelope_left) * scale) + 2 * padding + 2
    raster_height = ceil(body.height_mm * scale) + 2 * padding + 2
    image = Image.new("1", (raster_width, raster_height), 0)
    draw = ImageDraw.Draw(image)

    def pixel(point: Point) -> Point:
        return (
            (point[0] - envelope_left) * scale + padding,
            point[1] * scale + padding,
        )

    draw.polygon([pixel(point) for point in body.path], fill=1)
    draw.polygon(
        [
            pixel((base_left, blend_top)),
            pixel((base_right, blend_top)),
            pixel((base_right, body.height_mm - base_height_mm)),
            pixel((base_right, body.height_mm)),
            pixel((base_left, body.height_mm)),
            pixel((base_left, body.height_mm - base_height_mm)),
        ],
        fill=1,
    )
    pixels = image.load()
    loops = boundary_loops(
        [
            [bool(pixels[x, y]) for x in range(image.width)]
            for y in range(image.height)
        ]
    )
    mapped = _connected_external_loop(
        loops,
        envelope_left,
        body,
        base_left,
        base_right,
    )
    mapped = simplify_closed(mapped, 0.6)
    mapped = _smooth_above_flat_base(mapped, body.height_mm)
    min_x = min(x for x, _ in mapped)
    max_x = max(x for x, _ in mapped)
    normalized = [(x - min_x, y) for x, y in mapped]
    if normalized[0] != normalized[-1]:
        normalized.append(normalized[0])
    contour = MeasuredContour(
        max_x - min_x,
        body.height_mm,
        tuple(normalized),
    )
    return FlatBaseResult(
        contour,
        -min_x,
        base_left - min_x,
        base_right - min_x,
    )
