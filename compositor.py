"""Compose per-character reference images into a labeled strip."""

from __future__ import annotations

import random
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont


def compose_reference_strip(
    char_images: dict[str, bytes],
    char_names: list[str],
    randomize: bool = True,
) -> bytes:
    """Combine character reference PNGs side-by-side into a single strip.

    Args:
        char_images: mapping of character name → PNG bytes (all characters).
        char_names:  which characters to include (subset for this page).
        randomize:   shuffle the left-to-right order to reduce positional bias.

    Returns:
        PNG bytes of the composite strip.
    """
    names = list(char_names)
    if randomize:
        random.shuffle(names)

    panels: list[Image.Image] = []
    for name in names:
        img = Image.open(BytesIO(char_images[name])).convert("RGBA")
        panels.append(img)

    if not panels:
        raise ValueError("No character images to compose")

    # Uniform height; scale panels to match the tallest
    max_h = max(p.height for p in panels)
    LABEL_H = 40
    PADDING = 20

    scaled: list[Image.Image] = []
    for p in panels:
        if p.height != max_h:
            ratio = max_h / p.height
            p = p.resize((int(p.width * ratio), max_h), Image.LANCZOS)
        scaled.append(p)

    total_w = sum(p.width for p in scaled) + PADDING * (len(scaled) + 1)
    total_h = max_h + LABEL_H + PADDING * 2

    strip = Image.new("RGB", (total_w, total_h), "white")
    draw = ImageDraw.Draw(strip)

    try:
        font = ImageFont.truetype("arial.ttf", 24)
    except OSError:
        font = ImageFont.load_default()

    x = PADDING
    for name, panel in zip(names, scaled):
        strip.paste(panel, (x, PADDING), panel if panel.mode == "RGBA" else None)
        text_bbox = draw.textbbox((0, 0), name, font=font)
        text_w = text_bbox[2] - text_bbox[0]
        text_x = x + (panel.width - text_w) // 2
        text_y = PADDING + max_h + 4
        draw.text((text_x, text_y), name, fill="black", font=font)
        x += panel.width + PADDING

    buf = BytesIO()
    strip.save(buf, format="PNG")
    return buf.getvalue()
