"""Cached black-and-white symbol assets for the birthday lock puzzle."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Callable, Protocol

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from .catalog import CATALOG, CATALOG_DIGEST, CATALOG_IDS

PROMPT_VERSION = "birthday-lock-symbol-prompt-v1"
NORMALIZATION_VERSION = "birthday-lock-symbol-normalization-v1"
MANIFEST_VERSION = "birthday-lock-symbol-manifest-v1"
NORMALIZATION_SIZE = (1024, 1024)
NORMALIZATION_THRESHOLD = 200
DEFAULT_DEPLOYMENT = "gpt-image-1.5"

SYMBOL_NAMES = CATALOG_IDS
CATALOG_PROMPTS = {item.id: item.icon_prompt for item in CATALOG}


class ImageGenerator(Protocol):
    """The only image-generation capability needed by this module."""

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        ...


class LazyImageGenerator:
    """Create the root ImageClient only if a cache miss needs an image."""

    def __init__(
        self,
        factory: Callable[[], ImageGenerator] | None = None,
        deployment: str | None = None,
    ) -> None:
        self._factory = factory or self._default_factory
        self._client: ImageGenerator | None = None
        self.deployment = deployment or os.environ.get(
            "IMAGE_DEPLOYMENT", DEFAULT_DEPLOYMENT
        )

    def _default_factory(self) -> ImageGenerator:
        from client import ImageClient

        return ImageClient(deployment=self.deployment)

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        if self._client is None:
            self._client = self._factory()
        return self._client.generate_image(prompt, size=size)


def make_image_generator(
    factory: Callable[[], ImageGenerator] | None = None,
    deployment: str | None = None,
) -> LazyImageGenerator:
    return LazyImageGenerator(factory=factory, deployment=deployment)


def build_symbol_prompt(symbol: str) -> str:
    try:
        subject = CATALOG_PROMPTS[symbol]
    except KeyError as exc:
        raise ValueError(f"Unknown birthday lock symbol: {symbol!r}") from exc
    return (
        f"Birthday lock catalog symbol {symbol!r}: {subject}. "
        "Draw one centered, isolated, recognizable icon. "
        "Use bold, clean, closed black outlines on a plain white background. "
        "Use only pure black and pure white: no text, letters, numbers, border, "
        "scenery, background objects, shading, gradients, gray, or color. "
        "Leave generous white space around the icon."
    )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_png_bytes(data: bytes) -> None:
    """Raise ValueError unless data is a readable PNG with no deferred errors."""
    if not isinstance(data, bytes) or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Generated symbol is not PNG bytes")
    try:
        with Image.open(BytesIO(data)) as image:
            if image.format != "PNG":
                raise ValueError("Generated symbol is not a PNG image")
            image.verify()
        with Image.open(BytesIO(data)) as image:
            image.load()
    except ValueError:
        raise
    except (OSError, SyntaxError) as exc:
        raise ValueError("Generated symbol PNG is corrupt or unreadable") from exc


def normalize_png(data: bytes) -> bytes:
    """Normalize a valid PNG into deterministic 1024x1024 one-bit PNG bytes."""
    validate_png_bytes(data)
    with Image.open(BytesIO(data)) as source:
        rgba = source.convert("RGBA")
        if rgba.size != NORMALIZATION_SIZE:
            rgba = rgba.resize(NORMALIZATION_SIZE, Image.Resampling.LANCZOS)
        white = Image.new("RGBA", NORMALIZATION_SIZE, (255, 255, 255, 255))
        composited = Image.alpha_composite(white, rgba).convert("L")
    binary = composited.point(
        lambda value: 255 if value >= NORMALIZATION_THRESHOLD else 0,
        mode="1",
    )
    output = BytesIO()
    binary.save(
        output,
        format="PNG",
        optimize=False,
        compress_level=9,
        pnginfo=PngInfo(),
    )
    normalized = output.getvalue()
    with Image.open(BytesIO(normalized)) as image:
        if image.size != NORMALIZATION_SIZE or image.mode != "1":
            raise ValueError("Normalization did not produce a 1024x1024 mode-1 PNG")
    return normalized


@dataclass(frozen=True)
class SymbolAsset:
    name: str
    raw_path: Path
    normalized_path: Path


def generate_symbols(*args, **kwargs):
    from .assets import generate_symbols as implementation

    return implementation(*args, **kwargs)


def regenerate_symbol(*args, **kwargs):
    from .assets import regenerate_symbol as implementation

    return implementation(*args, **kwargs)


def generate_contact_sheet(*args, **kwargs):
    from .assets import generate_contact_sheet as implementation

    return implementation(*args, **kwargs)


make_symbol_assets = generate_symbols
make_contact_sheet = generate_contact_sheet
build_prompt = build_symbol_prompt
normalize_image = normalize_png
generate_all_symbols = generate_symbols
create_contact_sheet = generate_contact_sheet
SYMBOL_CATALOG = CATALOG_PROMPTS
SYMBOLS = SYMBOL_NAMES
