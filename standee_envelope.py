"""Gentle enclosing contours for child-cuttable standee bodies."""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil

from PIL import Image, ImageDraw, ImageFilter

from contour_geometry import boundary_loops, simplify_closed
from geometry_support import ImpossibleStandeeError, MeasuredContour, Point

ENVELOPE_RASTER_SCALE = 6.0
ENVELOPE_ROUNDING_MM = 4.0
ENVELOPE_SIMPLIFY_MM = 1.0


@dataclass(frozen=True)
class CuttableEnvelope:
    contour: MeasuredContour
    artwork_offset_mm: Point


def _mapped_path(
    loop: tuple[Point, ...],
    padding: int,
    scale: float,
    envelope_left: float,
    envelope_top: float,
) -> list[Point]:
    return [
        (
            (x - padding) / scale + envelope_left,
            (y - padding) / scale + envelope_top,
        )
        for x, y in loop
    ]


def create_cuttable_envelope(
    body: MeasuredContour,
    margin_mm: float,
) -> CuttableEnvelope:
    """Round fine silhouette detail while retaining an enclosing outer margin."""
    scale = ENVELOPE_RASTER_SCALE
    margin = margin_mm
    envelope_left = -margin
    envelope_top = -margin
    envelope_right = body.width_mm + margin
    envelope_bottom = body.height_mm + margin
    dilation_pixels = ceil(margin * scale)
    padding = dilation_pixels + 2
    width = ceil((envelope_right - envelope_left) * scale) + 2 * padding + 2
    height = ceil((envelope_bottom - envelope_top) * scale) + 2 * padding + 2

    image = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(image)

    def pixel(point: Point) -> Point:
        return (
            (point[0] - envelope_left) * scale + padding,
            (point[1] - envelope_top) * scale + padding,
        )

    draw.polygon([pixel(point) for point in body.path], fill=255)
    dilated = image.filter(ImageFilter.MaxFilter(2 * dilation_pixels + 1))
    rounding_mm = min(ENVELOPE_ROUNDING_MM, margin * 0.8)
    rounded = dilated.filter(
        ImageFilter.GaussianBlur(radius=rounding_mm * scale)
    ).point(lambda value: 255 if value >= 127 else 0, mode="1")
    pixels = rounded.load()
    loops = boundary_loops(
        [
            [bool(pixels[x, y]) for x in range(rounded.width)]
            for y in range(rounded.height)
        ]
    )
    if len(loops) != 1:
        raise ImpossibleStandeeError(
            "The standee silhouette did not produce one connected cut envelope"
        )

    mapped = _mapped_path(
        loops[0],
        padding,
        scale,
        envelope_left,
        envelope_top,
    )
    mapped = simplify_closed(
        mapped,
        min(ENVELOPE_SIMPLIFY_MM, margin * 0.2),
    )
    min_x = min(x for x, _ in mapped)
    min_y = min(y for _, y in mapped)
    max_x = max(x for x, _ in mapped)
    max_y = max(y for _, y in mapped)
    normalized = [(x - min_x, y - min_y) for x, y in mapped]
    if normalized[0] != normalized[-1]:
        normalized.append(normalized[0])
    contour = MeasuredContour(
        max_x - min_x,
        max_y - min_y,
        tuple(normalized),
    )
    artwork_offset = (-min_x, -min_y)
    if not all(
        contour.contains((artwork_offset[0] + x, artwork_offset[1] + y))
        for x, y in body.path
    ):
        raise ImpossibleStandeeError(
            "The simplified standee cut envelope does not enclose its artwork"
        )
    return CuttableEnvelope(contour, artwork_offset)
