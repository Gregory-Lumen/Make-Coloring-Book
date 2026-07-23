"""Coordinate-safe cropping for artwork fitted to measured subject bounds."""

from __future__ import annotations

from io import BytesIO
from math import ceil, floor, isfinite

from PIL import Image

NormalizedBounds = tuple[float, float, float, float]


def decode_cropped_artwork(
    image_bytes: bytes | bytearray | memoryview,
    crop_bounds: NormalizedBounds,
) -> Image.Image:
    if (
        len(crop_bounds) != 4
        or not all(isfinite(value) for value in crop_bounds)
        or not 0 <= crop_bounds[0] < crop_bounds[2] <= 1
        or not 0 <= crop_bounds[1] < crop_bounds[3] <= 1
    ):
        raise ValueError("Artwork crop bounds must be finite normalized coordinates")
    try:
        with Image.open(BytesIO(bytes(image_bytes))) as source:
            source.load()
            image = source.convert("RGBA")
    except Exception as exc:
        raise ValueError("Artwork is not a readable image") from exc

    left = max(0, floor(crop_bounds[0] * image.width))
    top = max(0, floor(crop_bounds[1] * image.height))
    right = min(image.width, ceil(crop_bounds[2] * image.width))
    bottom = min(image.height, ceil(crop_bounds[3] * image.height))
    if right <= left or bottom <= top:
        raise ValueError("Artwork crop bounds select no image pixels")
    return image.crop((left, top, right, bottom))
