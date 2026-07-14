"""Deterministic local image sources for CLI fixture runs."""

from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path


class FixtureGenerator:
    deployment = "fixture"

    def __init__(self, fixture_dir: Path | None = None, offline: bool = False) -> None:
        self.fixture_dir = fixture_dir
        self.offline = offline

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        from .symbols import SYMBOL_NAMES

        symbol = next((name for name in SYMBOL_NAMES if name in prompt), None)
        if symbol is None:
            raise ValueError("Could not identify a symbol in the generation prompt.")
        if self.fixture_dir is not None:
            candidates = sorted(
                (
                    path
                    for path in self.fixture_dir.iterdir()
                    if path.is_file()
                    and path.stem.casefold() == symbol.casefold()
                    and path.suffix.casefold() in {".png", ".jpg", ".jpeg"}
                ),
                key=lambda path: path.name.casefold(),
            )
            if not candidates:
                raise FileNotFoundError(
                    f"Fixture image not found for {symbol}: {self.fixture_dir}"
                )
            if len(candidates) > 1:
                raise ValueError(
                    f"Multiple fixture images found for {symbol}: {self.fixture_dir}"
                )
            data = candidates[0].read_bytes()
            if candidates[0].suffix.casefold() == ".png":
                return data
            from PIL import Image

            with Image.open(BytesIO(data)) as image:
                converted = BytesIO()
                image.save(converted, format="PNG")
                return converted.getvalue()
        if self.offline:
            return _placeholder(symbol)
        raise RuntimeError("No local image source was configured.")


def _placeholder(symbol: str) -> bytes:
    from PIL import Image, ImageDraw

    digest = hashlib.sha256(symbol.encode()).digest()
    image = Image.new("RGB", (128, 128), tuple(220 + byte % 30 for byte in digest[:3]))
    draw = ImageDraw.Draw(image)
    draw.ellipse((12, 12, 116, 116), outline="black", width=3)
    draw.text((20, 58), symbol.replace("_", " ").title(), fill="black")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()
