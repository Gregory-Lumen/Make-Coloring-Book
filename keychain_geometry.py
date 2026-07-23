"""Raster union for extending artwork into a keychain tab."""

from __future__ import annotations

from math import ceil, isfinite

from PIL import Image, ImageDraw, ImageFilter

from contour_geometry import boundary_loops, simplify_closed
from geometry_support import ImpossibleKeychainError, MeasuredContour, Point
from keychain_shape import smooth_closed_path, tab_lobe


KEYCHAIN_RASTER_SCALE = 24.0
KEYCHAIN_RASTER_PADDING_PIXELS = 64
MAX_KEYCHAIN_RASTER_AXIS_PIXELS = 4096
MAX_KEYCHAIN_RASTER_PIXELS = 16_000_000
MAX_CUT_SMOOTHING_MM = 2.0
CUT_SMOOTHING_RATIO = 0.08
CUT_SIMPLIFY_MM = 0.15


def _checked_raster_size(width: int, height: int) -> tuple[int, int]:
    if (
        isinstance(width, bool)
        or isinstance(height, bool)
        or not isinstance(width, int)
        or not isinstance(height, int)
        or width <= 0
        or height <= 0
        or width > MAX_KEYCHAIN_RASTER_AXIS_PIXELS
        or height > MAX_KEYCHAIN_RASTER_AXIS_PIXELS
        or width * height > MAX_KEYCHAIN_RASTER_PIXELS
    ):
        raise ImpossibleKeychainError(
            "The keychain raster exceeds the supported axis or pixel limit"
        )
    return width, height


def _raster_dimensions(
    envelope: tuple[float, float, float, float], scale: float
) -> tuple[int, int]:
    min_x, min_y, max_x, max_y = envelope
    width_mm, height_mm = max_x - min_x, max_y - min_y
    if (
        not all(isfinite(value) for value in envelope)
        or width_mm <= 0
        or height_mm <= 0
        or not isfinite(scale)
        or scale <= 0
    ):
        raise ImpossibleKeychainError("The keychain raster envelope is invalid")

    overhead = 2 * KEYCHAIN_RASTER_PADDING_PIXELS + 3
    maximum_span = (MAX_KEYCHAIN_RASTER_AXIS_PIXELS - overhead) / 4.0
    if width_mm > maximum_span or height_mm > maximum_span:
        raise ImpossibleKeychainError(
            "The keychain raster envelope exceeds the supported axis limit"
        )

    width = ceil(width_mm * scale) + overhead
    height = ceil(height_mm * scale) + overhead
    return _checked_raster_size(width, height)


def _shape_bounds(
    body: MeasuredContour,
    body_offset: Point,
    tab_center: Point,
    tab_radius: float,
) -> tuple[float, float, float, float]:
    return (
        min(body_offset[0], tab_center[0] - tab_radius),
        min(body_offset[1], tab_center[1] - tab_radius),
        max(body_offset[0] + body.width_mm, tab_center[0] + tab_radius),
        max(body_offset[1] + body.height_mm, tab_center[1] + tab_radius),
    )


def _assert_inside(
    shape: tuple[float, float, float, float],
    envelope: tuple[float, float, float, float],
) -> None:
    tolerance = 1e-9
    if (
        shape[0] < envelope[0] - tolerance
        or shape[1] < envelope[1] - tolerance
        or shape[2] > envelope[2] + tolerance
        or shape[3] > envelope[3] + tolerance
    ):
        raise ImpossibleKeychainError(
            "The keychain tab or artwork would leave its finished envelope"
        )


def union_tab_and_body(
    body: MeasuredContour,
    body_offset: Point,
    tab_center: Point,
    tab_radius: float,
    bridge_width: float,
    envelope: tuple[float, float, float, float] | None = None,
) -> tuple[tuple[Point, ...], tuple[float, float, float, float]]:
    """Union the artwork with a centered tab extension."""
    if (
        not all(
            isfinite(value)
            for point in (body_offset, tab_center)
            for value in point
        )
        or not isfinite(tab_radius)
        or not isfinite(bridge_width)
        or tab_radius <= 0
        or bridge_width <= 0
    ):
        raise ImpossibleKeychainError("The keychain tab dimensions are invalid")

    shape = _shape_bounds(body, body_offset, tab_center, tab_radius)
    target = envelope or shape
    _assert_inside(shape, target)
    target_width = target[2] - target[0]
    target_height = target[3] - target[1]
    span = max(target_width, target_height)
    scale = min(KEYCHAIN_RASTER_SCALE, max(4.0, 2000.0 / span))
    raster_width, raster_height = _raster_dimensions(target, scale)

    try:
        image = Image.new("L", (raster_width, raster_height), 0)
        draw = ImageDraw.Draw(image)

        def pixel(point: Point) -> tuple[float, float]:
            return (
                (point[0] - target[0]) * scale
                + KEYCHAIN_RASTER_PADDING_PIXELS,
                (point[1] - target[1]) * scale
                + KEYCHAIN_RASTER_PADDING_PIXELS,
            )

        draw.polygon(
            [
                pixel((body_offset[0] + x, body_offset[1] + y))
                for x, y in body.path
            ],
            fill=255,
        )
        draw.polygon(
            [
                pixel(point)
                for point in tab_lobe(
                    body,
                    body_offset,
                    tab_center,
                    tab_radius,
                    bridge_width,
                )
            ],
            fill=255,
        )
        smoothing_mm = min(
            MAX_CUT_SMOOTHING_MM,
            body.width_mm * CUT_SMOOTHING_RATIO,
            body.height_mm * CUT_SMOOTHING_RATIO,
        )
        image = image.filter(
            ImageFilter.GaussianBlur(radius=smoothing_mm * scale)
        ).point(
            lambda value: 255 if value >= 112 else 0,
            mode="1",
        )
        pixels = image.load()
        mask = [
            [bool(pixels[x, y]) for x in range(image.width)]
            for y in range(image.height)
        ]
        loops = boundary_loops(mask)
    except MemoryError as exc:
        raise ImpossibleKeychainError(
            "The keychain raster exceeded the supported memory limit"
        ) from exc

    if len(loops) != 1:
        raise ImpossibleKeychainError(
            "The tab extension did not form one connected external cut path"
        )

    try:
        raw = tuple(
            (
                x / scale
                + target[0]
                - KEYCHAIN_RASTER_PADDING_PIXELS / scale,
                y / scale
                + target[1]
                - KEYCHAIN_RASTER_PADDING_PIXELS / scale,
            )
            for x, y in loops[0]
        )
        raw_min_x = min(point[0] for point in raw)
        raw_max_x = max(point[0] for point in raw)
        raw_min_y = min(point[1] for point in raw)
        raw_max_y = max(point[1] for point in raw)
        raw_width = raw_max_x - raw_min_x
        raw_height = raw_max_y - raw_min_y
        if raw_width <= 0 or raw_height <= 0:
            raise ImpossibleKeychainError(
                "The traced keychain path has no measurable bounds"
            )

        normalized = [
            (
                (x - raw_min_x) / raw_width * target_width,
                (y - raw_min_y) / raw_height * target_height,
            )
            for x, y in raw
        ]
        simplified = simplify_closed(normalized, CUT_SIMPLIFY_MM)
        if simplified[0] != simplified[-1]:
            simplified.append(simplified[0])
        simplified = smooth_closed_path(simplified)
        min_x = min(x for x, _ in simplified)
        max_x = max(x for x, _ in simplified)
        min_y = min(y for _, y in simplified)
        max_y = max(y for _, y in simplified)
        simplified_width = max_x - min_x
        simplified_height = max_y - min_y
        if simplified_width <= 0 or simplified_height <= 0:
            raise ImpossibleKeychainError(
                "The smoothed keychain path has no measurable bounds"
            )
        return (
            tuple(
                (
                    (x - min_x) / simplified_width * target_width,
                    (y - min_y) / simplified_height * target_height,
                )
                for x, y in simplified
            ),
            target,
        )
    except MemoryError as exc:
        raise ImpossibleKeychainError(
            "The traced keychain path exceeded the supported memory limit"
        ) from exc
