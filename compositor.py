"""Deterministic composition of canonical character reference PNGs."""

from __future__ import annotations

from io import BytesIO
from os import PathLike
from pathlib import Path
from typing import Mapping, Sequence

from PIL import Image, ImageDraw, ImageFont


class ReferenceCompositionError(ValueError):
    """Base error for invalid reference-sheet inputs."""


class MissingReferenceAssetError(ReferenceCompositionError):
    """Raised when a requested character has no reference asset."""


class CorruptReferenceAssetError(ReferenceCompositionError):
    """Raised when a reference asset cannot be decoded as a PNG."""


def _read_png(value: bytes | bytearray | memoryview | str | PathLike[str], name: str) -> Image.Image:
    if isinstance(value, (str, PathLike)):
        try:
            data = Path(value).read_bytes()
        except OSError as exc:
            raise MissingReferenceAssetError(
                f"Reference asset for '{name}' could not be read"
            ) from exc
    else:
        data = bytes(value)
    try:
        with Image.open(BytesIO(data)) as source:
            if source.format != "PNG":
                raise CorruptReferenceAssetError(
                    f"Reference asset for '{name}' is not a PNG"
                )
            source.verify()
        with Image.open(BytesIO(data)) as source:
            image = source.convert("RGBA")
            image.load()
            return image
    except CorruptReferenceAssetError:
        raise
    except Exception as exc:
        raise CorruptReferenceAssetError(
            f"Reference asset for '{name}' is not a readable PNG"
        ) from exc


def compose_reference_strip(
    char_images: Mapping[str, bytes | bytearray | memoryview | str | PathLike[str]],
    char_names: Sequence[str],
    randomize: bool = True,
) -> bytes:
    """Build a stable, labeled PNG reference sheet for an isolated edit request.

    ``randomize`` defaults to the original randomized reference-mode behavior.
    Callers that need stable ordering must opt into deterministic composition.
    """
    names = list(char_names)
    if not names:
        raise ReferenceCompositionError("No character images to compose")
    if len(set(names)) != len(names):
        raise ReferenceCompositionError("Reference-sheet character names must be unique")
    missing = [name for name in names if name not in char_images]
    if missing:
        raise MissingReferenceAssetError(
            f"Missing reference asset(s): {', '.join(missing)}"
        )
    if randomize:
        import random

        random.shuffle(names)

    panels = [_read_png(char_images[name], name) for name in names]
    max_height = max(panel.height for panel in panels)
    label_height = 40
    padding = 20
    scaled: list[Image.Image] = []
    for panel in panels:
        if panel.height == max_height:
            scaled.append(panel)
            continue
        ratio = max_height / panel.height
        scaled.append(
            panel.resize((round(panel.width * ratio), max_height), Image.Resampling.LANCZOS)
        )

    total_width = sum(panel.width for panel in scaled) + padding * (len(scaled) + 1)
    total_height = max_height + label_height + padding * 2
    sheet = Image.new("RGB", (total_width, total_height), "white")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()

    x = padding
    for name, panel in zip(names, scaled):
        sheet.paste(panel, (x, padding), panel)
        box = draw.textbbox((0, 0), name, font=font)
        text_width = box[2] - box[0]
        draw.text((x + (panel.width - text_width) // 2, padding + max_height + 4), name,
                  fill="black", font=font)
        x += panel.width + padding

    result = BytesIO()
    sheet.save(result, format="PNG")
    return result.getvalue()


def compose_reference_sheet(
    names: Sequence[str],
    assets: Mapping[str, bytes | bytearray | memoryview | str | PathLike[str]],
) -> bytes:
    """Named public alias for deterministic reference composition."""
    return compose_reference_strip(assets, names, randomize=False)
