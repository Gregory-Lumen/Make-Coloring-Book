"""Deterministic external contour extraction for generated artwork."""

from __future__ import annotations

import base64
import math
from collections import deque
from dataclasses import dataclass
from io import BytesIO
from PIL import Image, ImageDraw
from contour_geometry import boundary_polygon, pad_polygon, simplify_closed


class ContourError(ValueError):
    """Base error for unusable artwork or contour settings."""


class InvalidContourOptionsError(ContourError):
    """Raised when a contour control is outside its supported range."""


class CorruptImageError(ContourError):
    """Raised when artwork cannot be decoded."""


class EmptySubjectError(ContourError):
    """Raised when isolation finds no subject."""


class EdgeClippedSubjectError(ContourError):
    """Raised when the subject touches the image edge."""


class FragmentedSubjectError(ContourError):
    """Raised when isolation produces too many disconnected components."""


class TinySubjectError(ContourError):
    """Raised when the isolated subject is implausibly small."""


def _validate_integer_range(name: str, value: object, minimum: int, maximum: int) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise InvalidContourOptionsError(
            f"{name} must be between {minimum} and {maximum}"
        )


def _validate_fraction(name: str, value: object) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or not 0 <= value <= 1
    ):
        raise InvalidContourOptionsError(
            f"{name} must be between zero and one"
        )


@dataclass(frozen=True)
class ContourOptions:
    """Image-independent contour controls expressed as fractions of image size."""

    isolation_mode: str = "alpha"
    alpha_threshold: int = 8
    white_tolerance: int = 12
    simplify_tolerance: float = 0.002
    padding: float = 0.0
    min_subject_fraction: float = 0.005
    max_components: int = 8

    def __post_init__(self) -> None:
        if not isinstance(self.isolation_mode, str) or self.isolation_mode not in {
            "alpha",
            "opaque-white",
        }:
            raise InvalidContourOptionsError(
                "isolation_mode must be 'alpha' or 'opaque-white'"
            )
        _validate_integer_range("alpha_threshold", self.alpha_threshold, 0, 255)
        _validate_integer_range("white_tolerance", self.white_tolerance, 0, 255)
        _validate_fraction("simplify_tolerance", self.simplify_tolerance)
        _validate_fraction("padding", self.padding)
        if (
            isinstance(self.min_subject_fraction, bool)
            or not isinstance(self.min_subject_fraction, (int, float))
            or not math.isfinite(float(self.min_subject_fraction))
            or not 0 < self.min_subject_fraction <= 1
        ):
            raise InvalidContourOptionsError(
                "min_subject_fraction must be greater than zero and at most one"
            )
        if (
            isinstance(self.max_components, bool)
            or not isinstance(self.max_components, int)
            or self.max_components < 1
        ):
            raise InvalidContourOptionsError("max_components must be positive")


@dataclass(frozen=True)
class ContourResult:
    """Normalized closed path and filled mask suitable for a later preview."""

    width: int
    height: int
    isolation_mode: str
    path: tuple[tuple[float, float], ...]
    mask_png: bytes

    @property
    def closed_path(self) -> tuple[tuple[float, float], ...]:
        return self.path

    @property
    def mask(self) -> bytes:
        return self.mask_png

    @property
    def subject_bounds(self) -> tuple[float, float, float, float]:
        return (
            min(x for x, _ in self.path),
            min(y for _, y in self.path),
            max(x for x, _ in self.path),
            max(y for _, y in self.path),
        )

    @property
    def subject_aspect_ratio(self) -> float:
        left, top, right, bottom = self.subject_bounds
        return ((right - left) * self.width) / ((bottom - top) * self.height)

    def to_dict(self) -> dict[str, object]:
        return {
            "width": self.width,
            "height": self.height,
            "isolation_mode": self.isolation_mode,
            "path": [list(point) for point in self.path],
            "mask_png_base64": base64.b64encode(self.mask_png).decode("ascii"),
        }


class ContourExtractor:
    """Extract one practical enclosing contour without tracing interior line art."""

    def __init__(self, options: ContourOptions | None = None, **overrides: object):
        if options is not None and overrides:
            raise ValueError("Use either options or keyword contour controls, not both")
        self.options = options or ContourOptions(**overrides)

    def extract(
        self,
        image_bytes: bytes,
        *,
        isolation_mode: str | None = None,
        simplify_tolerance: float | None = None,
        padding: float | None = None,
    ) -> ContourResult:
        image = self._decode(image_bytes)
        selected_mode = (
            self.options.isolation_mode if isolation_mode is None else isolation_mode
        )
        options = ContourOptions(
            isolation_mode=selected_mode,
            alpha_threshold=self.options.alpha_threshold,
            white_tolerance=self.options.white_tolerance,
            simplify_tolerance=(
                self.options.simplify_tolerance
                if simplify_tolerance is None
                else simplify_tolerance
            ),
            padding=self.options.padding if padding is None else padding,
            min_subject_fraction=self.options.min_subject_fraction,
            max_components=self.options.max_components,
        )
        mask = self._isolate(image, options)
        self._validate_mask(mask, options)
        try:
            polygon = boundary_polygon(mask)
        except ValueError as exc:
            raise FragmentedSubjectError(
                "Isolated subject does not have one connected external contour"
            ) from exc
        if len(polygon) < 4:
            raise EmptySubjectError("Isolated subject has no usable external contour")
        polygon = pad_polygon(polygon, min(image.size), options.padding)
        polygon = [
            (
                max(0.0, min(float(image.width), x)),
                max(0.0, min(float(image.height), y)),
            )
            for x, y in polygon
        ]
        polygon = simplify_closed(polygon, options.simplify_tolerance * min(image.size))
        if len(polygon) < 3:
            raise EmptySubjectError("Contour simplification removed the subject")
        normalized = tuple((x / image.width, y / image.height) for x, y in polygon)
        if normalized[0] != normalized[-1]:
            normalized += (normalized[0],)
        mask_png = self._mask_png(image.size, polygon)
        return ContourResult(image.width, image.height, selected_mode, normalized, mask_png)

    @staticmethod
    def _decode(data: bytes) -> Image.Image:
        try:
            with Image.open(BytesIO(data)) as source:
                source.verify()
            with Image.open(BytesIO(data)) as source:
                image = source.convert("RGBA")
                image.load()
                return image
        except Exception as exc:
            raise CorruptImageError("Artwork is not a readable image") from exc

    @staticmethod
    def _isolate(image: Image.Image, options: ContourOptions) -> list[list[bool]]:
        width, height = image.size
        pixels = image.load()
        if options.isolation_mode == "alpha":
            initial = [
                [pixels[x, y][3] >= options.alpha_threshold for x in range(width)]
                for y in range(height)
            ]
        else:
            white = [
                [
                    all(channel >= 255 - options.white_tolerance for channel in pixels[x, y][:3])
                    for x in range(width)
                ]
                for y in range(height)
            ]
            background = ContourExtractor._edge_reachable(white)
            initial = [[not background[y][x] for x in range(width)] for y in range(height)]
        return ContourExtractor._fill_holes(initial)

    @staticmethod
    def _edge_reachable(mask: list[list[bool]]) -> list[list[bool]]:
        height, width = len(mask), len(mask[0])
        reached = [[False] * width for _ in range(height)]
        queue: deque[tuple[int, int]] = deque()
        for x in range(width):
            if mask[0][x]:
                queue.append((x, 0))
            if mask[-1][x]:
                queue.append((x, height - 1))
        for y in range(height):
            if mask[y][0]:
                queue.append((0, y))
            if mask[y][-1]:
                queue.append((width - 1, y))
        while queue:
            x, y = queue.popleft()
            if reached[y][x] or not mask[y][x]:
                continue
            reached[y][x] = True
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if 0 <= nx < width and 0 <= ny < height and not reached[ny][nx]:
                    queue.append((nx, ny))
        return reached

    @staticmethod
    def _fill_holes(mask: list[list[bool]]) -> list[list[bool]]:
        inverse = [[not value for value in row] for row in mask]
        outside = ContourExtractor._edge_reachable(inverse)
        return [[value or not outside[y][x] for x, value in enumerate(row)]
                for y, row in enumerate(mask)]

    @staticmethod
    def _components(mask: list[list[bool]]) -> list[int]:
        height, width = len(mask), len(mask[0])
        seen = [[False] * width for _ in range(height)]
        sizes: list[int] = []
        for y in range(height):
            for x in range(width):
                if not mask[y][x] or seen[y][x]:
                    continue
                queue = [(x, y)]
                seen[y][x] = True
                size = 0
                while queue:
                    cx, cy = queue.pop()
                    size += 1
                    for nx in range(cx - 1, cx + 2):
                        for ny in range(cy - 1, cy + 2):
                            if (0 <= nx < width and 0 <= ny < height and
                                    mask[ny][nx] and not seen[ny][nx]):
                                seen[ny][nx] = True
                                queue.append((nx, ny))
                sizes.append(size)
        return sizes

    @staticmethod
    def _validate_mask(mask: list[list[bool]], options: ContourOptions) -> None:
        height, width = len(mask), len(mask[0])
        area = sum(sum(row) for row in mask)
        if not area:
            raise EmptySubjectError("No subject was found after background isolation")
        if any(mask[0]) or any(mask[-1]) or any(row[0] or row[-1] for row in mask):
            raise EdgeClippedSubjectError("Subject touches the image edge")
        components = ContourExtractor._components(mask)
        if len(components) > options.max_components:
            raise FragmentedSubjectError(
                f"Subject is badly fragmented ({len(components)} components)"
            )
        if area / (width * height) < options.min_subject_fraction:
            raise TinySubjectError("Subject occupies an implausibly small image area")

    @staticmethod
    def _boundary_points(mask: list[list[bool]]) -> list[tuple[float, float]]:
        height, width = len(mask), len(mask[0])
        points: list[tuple[float, float]] = []
        for y, row in enumerate(mask):
            for x, value in enumerate(row):
                if not value:
                    continue
                neighbors = (
                    y == 0 or not mask[y - 1][x],
                    y == height - 1 or not mask[y + 1][x],
                    x == 0 or not row[x - 1],
                    x == width - 1 or not row[x + 1],
                )
                if any(neighbors):
                    points.extend(((x, y), (x + 1, y), (x + 1, y + 1), (x, y + 1)))
        return points

    @staticmethod
    def _mask_png(size: tuple[int, int], polygon: list[tuple[float, float]]) -> bytes:
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).polygon(polygon, fill=255)
        output = BytesIO()
        mask.save(output, format="PNG")
        return output.getvalue()


ContourExtractionResult = ContourResult
ContourConfig = ContourOptions
