"""Vector-first physical composition for the Friendship Dance poster.

This module intentionally stops at poster geometry and SVG.  It does not
generate dance geometry or call an image service: occurrence assets are
approved inputs, and their identity, orientation, and scale are retained.
"""

from __future__ import annotations

from base64 import b64encode, b64decode
from dataclasses import dataclass
from io import BytesIO
import hashlib
import html
from importlib.resources import files
import json
from math import isfinite
from pathlib import Path
from typing import Any, Iterable, Mapping

from PIL import Image, ImageDraw, ImageFont

from .artifact_io import canonical_json, sha256_bytes, sha256_text
from .dimensions import (
    FIGURE_HEIGHT_PX,
    FIGURE_WIDTH_PX,
    SCENE_HEIGHT_MM,
    SCENE_WIDTH_MM,
)
from .spec import FriendshipDanceSpec, build_spec, move_label, validate_spec

POSTER_TITLE = "Friendship Dance!"
PRINTED_LABEL = "Hooray"
POSTER_WIDTH_MM = SCENE_WIDTH_MM
POSTER_HEIGHT_MM = SCENE_HEIGHT_MM
POSTER_SCHEMA_VERSION = 1
SECONDARY_MOTIF_CAP = 12
MIN_TEXT_SIZE_MM = 6.0
MIN_PATH_CLEARANCE_MM = 10.0


@dataclass(frozen=True)
class PosterSize:
    width_mm: float = POSTER_WIDTH_MM
    height_mm: float = POSTER_HEIGHT_MM

    def __post_init__(self) -> None:
        if not all(isfinite(v) and v > 0 for v in (self.width_mm, self.height_mm)):
            raise ValueError("poster dimensions must be positive finite millimetres")

    @property
    def aspect_ratio(self) -> float:
        return self.width_mm / self.height_mm

    @property
    def width(self) -> float:
        return self.width_mm

    @property
    def height(self) -> float:
        return self.height_mm


@dataclass(frozen=True)
class PhysicalRect:
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float

    def __post_init__(self) -> None:
        if not all(isfinite(v) for v in (
            self.x_mm, self.y_mm, self.width_mm, self.height_mm
        )):
            raise ValueError("physical coordinates must be finite")
        if self.width_mm < 0 or self.height_mm < 0:
            raise ValueError("physical dimensions cannot be negative")

    @property
    def right_mm(self) -> float:
        return self.x_mm + self.width_mm

    @property
    def bottom_mm(self) -> float:
        return self.y_mm + self.height_mm

    def within(self, size: PosterSize, tolerance: float = 1e-6) -> bool:
        return (self.x_mm >= -tolerance and self.y_mm >= -tolerance
                and self.right_mm <= size.width_mm + tolerance
                and self.bottom_mm <= size.height_mm + tolerance)

    def overlaps(self, other: "PhysicalRect", tolerance: float = 1e-6) -> bool:
        return (min(self.right_mm, other.right_mm) - max(self.x_mm, other.x_mm) > tolerance
                and min(self.bottom_mm, other.bottom_mm) - max(self.y_mm, other.y_mm) > tolerance)

    def as_dict(self) -> dict[str, float]:
        return {"x_mm": self.x_mm, "y_mm": self.y_mm,
                "width_mm": self.width_mm, "height_mm": self.height_mm}

    x = property(lambda self: self.x_mm)
    y = property(lambda self: self.y_mm)
    width = property(lambda self: self.width_mm)
    height = property(lambda self: self.height_mm)


INSTRUCTION_TEXTS = (
    ("left-instruction", "FOLLOW THE MOVES", PhysicalRect(72.0, 116.0, 288.0, 16.0)),
    ("right-instruction", "DANCE TOGETHER", PhysicalRect(936.0, 116.0, 288.0, 16.0)),
)


@dataclass(frozen=True)
class OccurrenceAsset:
    """An approved, normalized mode-1 PNG bound to one dance occurrence."""

    occurrence: int
    asset_id: str
    data: bytes
    approved: bool = True
    orientation: str = ""
    profile_id: str = ""

    def __post_init__(self) -> None:
        if self.occurrence < 1 or not self.asset_id or not self.data:
            raise ValueError("occurrence assets require an id, occurrence, and PNG bytes")
        with Image.open(BytesIO(self.data)) as image:
            image.verify()
        with Image.open(BytesIO(self.data)) as image:
            if image.format != "PNG" or image.mode != "1":
                raise ValueError("figure assets must be mode-1 PNGs")
            if image.size != (FIGURE_WIDTH_PX, FIGURE_HEIGHT_PX):
                raise ValueError("figure assets must be exactly 1024x1536")

    @property
    def sha256(self) -> str:
        return sha256_bytes(self.data)

    @property
    def mode(self) -> str:
        return "1"

    @property
    def occurrence_id(self) -> int:
        return self.occurrence

    @property
    def ink_ratio(self) -> float:
        with Image.open(BytesIO(self.data)) as image:
            histogram = image.histogram()
        return histogram[0] / max(1, sum(histogram))


@dataclass(frozen=True)
class FigurePlacement:
    sequence: int
    move: str
    name: str
    occurrence: int
    asset_id: str
    rect: PhysicalRect
    row: int
    column: int
    orientation: str
    path_clearance_mm: float = MIN_PATH_CLEARANCE_MM
    profile_id: str = ""

    @property
    def caption(self) -> str:
        return f"{self.sequence:02d} {self.name}"

    x_mm = property(lambda self: self.rect.x_mm)
    y_mm = property(lambda self: self.rect.y_mm)
    width_mm = property(lambda self: self.rect.width_mm)
    height_mm = property(lambda self: self.rect.height_mm)


@dataclass(frozen=True)
class SemanticMask:
    owner: str
    kind: str
    rect: PhysicalRect
    primary: bool = True
    ink_score: float = 0.0
    eroded_core_area_mm2: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {"owner": self.owner, "kind": self.kind, "primary": self.primary,
                "rect": self.rect.as_dict(), "ink_score": self.ink_score,
                "eroded_core_area_mm2": self.eroded_core_area_mm2}


@dataclass(frozen=True)
class PosterGeometry:
    size: PosterSize
    preliminary: tuple[PhysicalRect, ...]
    figures: tuple[FigurePlacement, ...]
    title_rect: PhysicalRect
    motif_rects: tuple[PhysicalRect, ...]
    center_seam_mm: float
    third_column_offset_mm: float


@dataclass(frozen=True)
class PosterManifest:
    schema_version: int
    title: str
    printed_label: str
    size: PosterSize
    geometry: PosterGeometry
    occurrence_bindings: tuple[dict[str, Any], ...]
    masks: tuple[SemanticMask, ...]
    secondary_motif_cap: int = SECONDARY_MOTIF_CAP

    @property
    def geometry_digest(self) -> str:
        return sha256_text(canonical_json({
            "size": {"width_mm": self.size.width_mm, "height_mm": self.size.height_mm},
            "preliminary": [r.as_dict() for r in self.geometry.preliminary],
            "figures": [_placement_dict(p) for p in self.geometry.figures],
            "title_rect": self.geometry.title_rect.as_dict(),
            "motif_rects": [r.as_dict() for r in self.geometry.motif_rects],
            "center_seam_mm": self.geometry.center_seam_mm,
            "third_column_offset_mm": self.geometry.third_column_offset_mm,
        }))

    @property
    def occurrence_digest(self) -> str:
        return sha256_text(canonical_json(self.occurrence_bindings))

    def as_dict(self) -> dict[str, Any]:
        geometry = {
            "size": {"width_mm": self.size.width_mm, "height_mm": self.size.height_mm},
            "preliminary": [r.as_dict() for r in self.geometry.preliminary],
            "figures": [_placement_dict(p) for p in self.geometry.figures],
            "title_rect": self.geometry.title_rect.as_dict(),
            "motif_rects": [r.as_dict() for r in self.geometry.motif_rects],
            "center_seam_mm": self.geometry.center_seam_mm,
            "third_column_offset_mm": self.geometry.third_column_offset_mm,
        }
        return {
            "schema_version": self.schema_version, "title": self.title,
            "printed_label": self.printed_label, "geometry": geometry,
            "geometry_digest": self.geometry_digest,
            "occurrence_digest": self.occurrence_digest,
            "occurrence_bindings": list(self.occurrence_bindings),
            "masks": [mask.as_dict() for mask in self.masks],
            "secondary_motif_cap": self.secondary_motif_cap,
        }


@dataclass(frozen=True)
class PosterComposition:
    manifest: PosterManifest
    assets: tuple[OccurrenceAsset, ...]
    svg: str

    @property
    def geometry(self) -> PosterGeometry:
        return self.manifest.geometry

    @property
    def masks(self) -> tuple[SemanticMask, ...]:
        return self.manifest.masks

    @property
    def digest(self) -> str:
        return poster_digest(self)

    @property
    def asset_manifest(self) -> tuple[dict[str, Any], ...]:
        return self.manifest.occurrence_bindings

    def as_dict(self) -> dict[str, Any]:
        return {
            "manifest": self.manifest.as_dict(),
            "assets": [{"occurrence": a.occurrence, "asset_id": a.asset_id,
                        "approved": a.approved, "orientation": a.orientation,
                            "profile_id": a.profile_id,
                            "sha256": a.sha256, "data": b64encode(a.data).decode("ascii")}
                       for a in self.assets],
            "svg": self.svg,
        }


def _rect(data: Mapping[str, Any]) -> PhysicalRect:
    return PhysicalRect(float(data["x_mm"]), float(data["y_mm"]),
                        float(data["width_mm"]), float(data["height_mm"]))


def _placement_dict(placement: FigurePlacement) -> dict[str, Any]:
    return {"sequence": placement.sequence, "move": placement.move,
            "name": placement.name, "occurrence": placement.occurrence,
            "asset_id": placement.asset_id, "rect": placement.rect.as_dict(),
            "row": placement.row, "column": placement.column,
            "orientation": placement.orientation,
        "path_clearance_mm": placement.path_clearance_mm,
        "profile_id": placement.profile_id}


def _fixture_png(text: str) -> bytes:
    """Create a deterministic approved fixture with a real mode-1 surface."""
    image = Image.new("1", (1024, 1536), 1)
    draw = ImageDraw.Draw(image)
    seed = hashlib.sha256(text.encode("utf-8")).digest()
    left = 430 + seed[0] % 40
    draw.ellipse((left, 130, left + 160, 290), fill=0)
    draw.line((510, 290, 510, 900), fill=0, width=28)
    draw.line((510, 450, 320 + seed[1] % 48, 760), fill=0, width=24)
    draw.line((510, 450, 700 - seed[2] % 48, 760), fill=0, width=24)
    draw.line((510, 900, 360 + seed[3] % 40, 1400), fill=0, width=24)
    draw.line((510, 900, 660 - seed[4] % 40, 1400), fill=0, width=24)
    stream = BytesIO()
    image.save(stream, format="PNG", optimize=False, compress_level=9)
    return stream.getvalue()


def fixture_occurrence_assets(spec: FriendshipDanceSpec | None = None) -> tuple[OccurrenceAsset, ...]:
    value = spec or build_spec()
    validate_spec(value)
    profiles = {p.profile_id: p.name for p in value.profiles}
    return tuple(
        OccurrenceAsset(item.occurrence, f"occurrence-{item.occurrence:02d}",
                        _fixture_png(f"{item.occurrence}:{item.move.value}"),
                        True, item.metadata.orientation.value,
                        item.metadata.profile_ids[0])
        for item in value.occurrences
    )


def _asset_from_value(value: Any, occurrence: int, name: str) -> OccurrenceAsset:
    if isinstance(value, OccurrenceAsset):
        return value
    if isinstance(value, (bytes, bytearray)):
        return OccurrenceAsset(occurrence, f"occurrence-{occurrence:02d}",
                               bytes(value), True)
    if not isinstance(value, Mapping):
        raise TypeError("occurrence assets must be OccurrenceAsset, mapping, or PNG bytes")
    occurrence = int(value.get("occurrence", occurrence))
    asset_id = str(value.get("asset_id", f"occurrence-{occurrence:02d}"))
    raw = value.get("data", value.get("bytes", value.get("png")))
    if raw is None and value.get("path") is not None:
        raw = Path(value["path"]).read_bytes()
    if not isinstance(raw, (bytes, bytearray)):
        raise ValueError(f"approved occurrence {occurrence} has no PNG data")
    return OccurrenceAsset(occurrence, asset_id, bytes(raw),
                           bool(value.get("approved", False)),
                           str(value.get("orientation", "")),
                           str(value.get("profile_id", "")))


def _coerce_assets(values: Any, spec: FriendshipDanceSpec) -> tuple[OccurrenceAsset, ...]:
    expected = {item.occurrence for item in spec.occurrences}
    if values is None:
        return fixture_occurrence_assets(spec)
    if isinstance(values, Mapping):
        values = [dict(item, occurrence=int(number)) if isinstance(item, Mapping)
                  else item for number, item in values.items()]
    records = tuple(_asset_from_value(value, index + 1, "") for index, value in enumerate(values))
    if len(records) != len(expected):
        raise ValueError("poster requires exactly fifteen occurrence assets")
    if {a.occurrence for a in records} != expected:
        raise ValueError("occurrence assets must cover occurrences one through fifteen")
    if len({a.asset_id for a in records}) != len(records):
        raise ValueError("each figure must bind a distinct occurrence asset")
    if not all(a.approved for a in records):
        raise ValueError("every occurrence asset must be explicitly approved")
    expected = {item.occurrence: item.metadata for item in spec.occurrences}
    for asset in records:
        metadata = expected[asset.occurrence]
        if asset.orientation != metadata.orientation.value:
            raise ValueError(
                f"occurrence {asset.occurrence} has a non-canonical orientation"
            )
        if asset.profile_id != metadata.profile_ids[0]:
            raise ValueError(
                f"occurrence {asset.occurrence} has a non-canonical child profile"
            )
    return tuple(sorted(records, key=lambda a: a.occurrence))


def preliminary_geometry(size: PosterSize | None = None,
                         spec: FriendshipDanceSpec | None = None) -> tuple[PhysicalRect, ...]:
    """Return the coarse grid used before final, seam-aware placement."""
    value = spec or build_spec()
    validate_spec(value)
    page = size or PosterSize()
    left, top, cell_w, cell_h = 96.0, 152.0, 205.0, 157.0
    return tuple(PhysicalRect(left + col * cell_w, top + row * cell_h, 160.0, 105.0)
                 for row in range(3) for col in range(5))


def _make_geometry(size: PosterSize, spec: FriendshipDanceSpec) -> PosterGeometry:
    preliminary = preliminary_geometry(size, spec)
    seam = size.width_mm / 2
    column_centres = (184.0, 405.0, seam - 5.0, 891.0, 1112.0)
    row_centres = (195.0, 380.0, 585.0)
    figures: list[FigurePlacement] = []
    poses = {p.move: p for p in spec.poses}
    for index, occurrence in enumerate(spec.occurrences):
        row, column = divmod(index, 5)
        figure_width, figure_height = (210.0, 150.0) if column == 2 else (156.0, 108.0)
        rect = PhysicalRect(
            column_centres[column] - figure_width / 2,
            row_centres[row] - figure_height / 2,
            figure_width,
            figure_height,
        )
        profile_id = occurrence.metadata.profile_ids[0]
        figures.append(FigurePlacement(
            occurrence.occurrence, occurrence.move.value, move_label(occurrence.move),
            occurrence.occurrence, "", rect, row, column,
            poses[occurrence.move].orientation.value,
            profile_id=profile_id))
    return PosterGeometry(
        size, preliminary, tuple(figures),
        PhysicalRect(72.0, 22.0, size.width_mm - 144.0, 78.0),
        (
            PhysicalRect(44.0, 47.0, 16.0, 16.0),
            PhysicalRect(size.width_mm - 60.0, 47.0, 16.0, 16.0),
            PhysicalRect(72.0, 111.0, 108.0, 4.0),
            PhysicalRect(size.width_mm - 180.0, 111.0, 108.0, 4.0),
        ),
        seam, -5.0)


def _masks(geometry: PosterGeometry) -> tuple[SemanticMask, ...]:
    masks: list[SemanticMask] = [
        SemanticMask("poster-title", "title", geometry.title_rect, True),
    ]
    masks.extend(
        SemanticMask(owner, "instruction", rect, True, 0.5, rect.width_mm * rect.height_mm)
        for owner, _, rect in INSTRUCTION_TEXTS
    )
    for placement in geometry.figures:
        owner = f"piece-{placement.sequence:02d}"
        core = max(0.0, (placement.rect.width_mm - 2 * MIN_PATH_CLEARANCE_MM)
                   * (placement.rect.height_mm - 2 * MIN_PATH_CLEARANCE_MM))
        number_rect, label_rect = caption_rects(placement, geometry.center_seam_mm)
        masks.extend((
            SemanticMask(owner, "figure", placement.rect, True, 0.55, core),
            SemanticMask(owner, "number", number_rect, True, 0.8, 190.0),
            SemanticMask(owner, "label", label_rect, True, 0.7, 390.0),
        ))
    for index, rect in enumerate(geometry.motif_rects):
        masks.append(SemanticMask(f"motif-{index + 1}", "secondary-motif",
                                   rect, False, 0.1, 1.0))
    return tuple(masks)


def caption_rects(
    placement: FigurePlacement, center_seam_mm: float
) -> tuple[PhysicalRect, PhysicalRect]:
    if placement.column == 2:
        return (
            PhysicalRect(center_seam_mm - 55.0, placement.rect.bottom_mm + 10.0, 38.0, 12.0),
            PhysicalRect(center_seam_mm + 8.0, placement.rect.bottom_mm + 10.0, 82.0, 12.0),
        )
    return (
        PhysicalRect(placement.rect.x_mm, placement.rect.bottom_mm + 10.0, 38.0, 12.0),
        PhysicalRect(placement.rect.x_mm + 40.0, placement.rect.bottom_mm + 10.0, 82.0, 12.0),
    )


def _svg(composition_manifest: PosterManifest, assets: tuple[OccurrenceAsset, ...]) -> str:
    size = composition_manifest.size
    asset_by_occurrence = {a.occurrence: a for a in assets}
    geometry = composition_manifest.geometry
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{size.width_mm:g}mm" '
             f'height="{size.height_mm:g}mm" viewBox="0 0 {size.width_mm:g} {size.height_mm:g}">',
             '<rect width="100%" height="100%" fill="white"/>',
             '<g fill="black" stroke="black" stroke-width="2">']
    parts.extend(('<circle cx="52" cy="55" r="8" fill="none"/>',
                  f'<circle cx="{size.width_mm - 52:g}" cy="55" r="8" fill="none"/>',
                  '<path d="M72 113 H180 M1116 113 H1224" fill="none"/>'))
    parts.append("</g>")
    parts.append('<text x="648" y="77" text-anchor="middle" fill="black" '
                 'font-family="Fredoka" font-size="36" font-weight="700">Friendship Dance!</text>')
    parts.append('<text x="648" y="116" text-anchor="middle" fill="black" '
                 'font-family="Atkinson Hyperlegible" font-size="14">Hooray</text>')
    for _, text, rect in INSTRUCTION_TEXTS:
        parts.append(
            f'<text x="{rect.x_mm + rect.width_mm / 2:g}" y="{rect.bottom_mm:g}" '
            'text-anchor="middle" fill="black" font-family="Atkinson Hyperlegible" '
            f'font-size="12">{text}</text>'
        )
    for placement in geometry.figures:
        asset = asset_by_occurrence[placement.occurrence]
        rect = placement.rect
        encoded = b64encode(asset.data).decode("ascii")
        parts.append(f'<image x="{rect.x_mm:g}" y="{rect.y_mm:g}" width="{rect.width_mm:g}" '
                     f'height="{rect.height_mm:g}" preserveAspectRatio="xMidYMid meet" '
                     f'href="data:image/png;base64,{encoded}"/>')
        number_rect, label_rect = caption_rects(
            placement, geometry.center_seam_mm
        )
        parts.append(f'<text x="{number_rect.x_mm + 19:g}" y="{number_rect.bottom_mm:g}" '
                     f'fill="black" font-family="Atkinson Hyperlegible" '
                     f'font-size="11">{placement.sequence:02d}</text>')
        parts.append(f'<text x="{label_rect.x_mm:g}" y="{label_rect.bottom_mm:g}" '
                     f'fill="black" font-family="Atkinson Hyperlegible" '
                     f'font-size="11">{html.escape(placement.name)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def compose_poster(approved_occurrences: Any = None, *,
                   spec: FriendshipDanceSpec | None = None,
                   size: PosterSize | None = None,
                   width_mm: float = POSTER_WIDTH_MM,
                   height_mm: float = POSTER_HEIGHT_MM) -> PosterComposition:
    """Compose the canonical 3-by-5 poster from approved mode-1 occurrences."""
    value = spec or build_spec()
    validate_spec(value)
    page = size or PosterSize(width_mm, height_mm)
    assets = _coerce_assets(approved_occurrences, value)
    by_occurrence = {a.occurrence: a for a in assets}
    geometry = _make_geometry(page, value)
    figures = tuple(FigurePlacement(
        p.sequence, p.move, p.name, p.occurrence, by_occurrence[p.occurrence].asset_id,
        p.rect, p.row, p.column, p.orientation, p.path_clearance_mm,
        by_occurrence[p.occurrence].profile_id)
        for p in geometry.figures)
    geometry = PosterGeometry(page, geometry.preliminary, figures, geometry.title_rect,
                              geometry.motif_rects, geometry.center_seam_mm,
                              geometry.third_column_offset_mm)
    bindings = tuple({"occurrence": a.occurrence, "asset_id": a.asset_id,
                      "sha256": a.sha256, "approved": a.approved,
                      "orientation": a.orientation, "profile_id": a.profile_id}
                     for a in assets)
    manifest = PosterManifest(POSTER_SCHEMA_VERSION, POSTER_TITLE, PRINTED_LABEL, page,
                             geometry, bindings, _masks(geometry))
    return PosterComposition(manifest, assets, _svg(manifest, assets))


def serialize_poster(poster: PosterComposition) -> str:
    if not isinstance(poster, PosterComposition):
        raise TypeError("serialize_poster expects PosterComposition")
    return canonical_json(poster.as_dict())


def deserialize_poster(text: str) -> PosterComposition:
    data = json.loads(text)
    if not isinstance(data, Mapping) or "manifest" not in data or "assets" not in data:
        raise ValueError("poster artifact has an invalid shape")
    assets = tuple(OccurrenceAsset(int(a["occurrence"]), str(a["asset_id"]),
                                   b64decode(a["data"]), bool(a["approved"]),
                                   str(a.get("orientation", "")),
                                   str(a.get("profile_id", ""))) for a in data["assets"])
    manifest_data = data["manifest"]
    result = compose_poster(
        assets, width_mm=float(manifest_data["geometry"]["size"]["width_mm"]),
        height_mm=float(manifest_data["geometry"]["size"]["height_mm"]))
    if canonical_json(manifest_data) != canonical_json(result.manifest.as_dict()):
        raise ValueError("poster manifest does not match its approved composition")
    if data.get("svg") != result.svg:
        raise ValueError("poster preview does not match its manifest")
    return result


def poster_digest(poster: PosterComposition) -> str:
    return sha256_text(serialize_poster(poster))


def render_poster_svg(poster: PosterComposition) -> str:
    return poster.svg


def render_preview(poster: PosterComposition, destination: str | Path | None = None) -> bytes:
    output = poster.svg.encode("utf-8")
    if destination is not None:
        Path(destination).write_bytes(output)
    return output


def render_preview_png(poster: PosterComposition, destination: str | Path | None = None,
                       *, width_px: int = 1296, height_px: int = 729) -> bytes:
    """Rasterize the approved poster at a deterministic physical pixel scale."""
    if width_px < 1 or height_px < 1:
        raise ValueError("preview dimensions must be positive")
    image = Image.new("1", (width_px, height_px), 1)
    scale_x = width_px / poster.geometry.size.width_mm
    scale_y = height_px / poster.geometry.size.height_mm
    font_scale = min(scale_x, scale_y)
    font_dir = files("friendship_dance_puzzle").joinpath("data", "fonts")
    title_font = ImageFont.truetype(
        str(font_dir.joinpath("Fredoka-Variable.ttf")), max(1, round(36 * font_scale))
    )
    text_font = ImageFont.truetype(
        str(font_dir.joinpath("AtkinsonHyperlegible-Regular.ttf")),
        max(1, round(11 * font_scale)),
    )
    hooray_font = ImageFont.truetype(
        str(font_dir.joinpath("AtkinsonHyperlegible-Regular.ttf")),
        max(1, round(14 * font_scale)),
    )
    draw = ImageDraw.Draw(image)
    draw.ellipse(
        tuple(round(value) for value in (44 * scale_x, 47 * scale_y, 60 * scale_x, 63 * scale_y)),
        outline=0,
    )
    draw.ellipse(
        tuple(round(value) for value in (
            (poster.geometry.size.width_mm - 60) * scale_x,
            47 * scale_y,
            (poster.geometry.size.width_mm - 44) * scale_x,
            63 * scale_y,
        )),
        outline=0,
    )
    draw.line((round(72 * scale_x), round(113 * scale_y),
               round(180 * scale_x), round(113 * scale_y)), fill=0, width=2)
    draw.line((round(1116 * scale_x), round(113 * scale_y),
               round(1224 * scale_x), round(113 * scale_y)), fill=0, width=2)
    draw.text((width_px // 2, round(64 * scale_y)), POSTER_TITLE, fill=0,
              font=title_font, anchor="mm")
    draw.text((width_px // 2, round(108 * scale_y)), PRINTED_LABEL, fill=0,
              font=hooray_font, anchor="mm")
    for _, text, rect in INSTRUCTION_TEXTS:
        draw.text(
            (
                round((rect.x_mm + rect.width_mm / 2) * scale_x),
                round(rect.bottom_mm * scale_y),
            ),
            text,
            fill=0,
            font=text_font,
            anchor="ms",
        )
    assets = {asset.occurrence: asset for asset in poster.assets}
    for placement in poster.geometry.figures:
        asset = assets[placement.occurrence]
        with Image.open(BytesIO(asset.data)) as source:
            figure_source = source.convert("1")
            fit_scale = min(
                placement.width_mm / figure_source.width,
                placement.height_mm / figure_source.height,
            )
            figure_size = (
                max(1, round(figure_source.width * fit_scale * scale_x)),
                max(1, round(figure_source.height * fit_scale * scale_y)),
            )
            figure = figure_source.resize(figure_size, Image.Resampling.NEAREST)
        x = round((placement.x_mm + (placement.width_mm - figure_size[0] / scale_x) / 2) * scale_x)
        y = round((placement.y_mm + (placement.height_mm - figure_size[1] / scale_y) / 2) * scale_y)
        image.paste(figure, (x, y))
        number_rect, label_rect = caption_rects(
            placement, poster.geometry.center_seam_mm
        )
        draw.text(
            (round((number_rect.x_mm + 19) * scale_x),
             round(number_rect.bottom_mm * scale_y)),
            f"{placement.sequence:02d}",
            fill=0,
            font=text_font,
            anchor="ms",
        )
        draw.text(
            (round(label_rect.x_mm * scale_x), round(label_rect.bottom_mm * scale_y)),
            placement.name,
            fill=0,
            font=text_font,
            anchor="ls",
        )
    stream = BytesIO()
    image.save(stream, format="PNG", optimize=False, compress_level=9)
    output = stream.getvalue()
    if destination is not None:
        Path(destination).write_bytes(output)
    return output


def validate_poster(poster: PosterComposition, *, strict: bool = True) -> Any:
    from .content_validation import validate_poster as _validate
    return _validate(poster, strict=strict)


def validate_content(poster: PosterComposition, *, strict: bool = True) -> Any:
    from .content_validation import validate_content as _validate
    return _validate(poster, strict=strict)


# Friendly names used by callers that treat this artifact as a poster document.
build_poster = compose_poster
compose = compose_poster
serialize = serialize_poster
deserialize = deserialize_poster
digest = poster_digest
render_svg = render_poster_svg
render = render_poster_svg
to_svg = render_poster_svg
preview_bytes = render_preview
preview_png = render_preview_png
render_poster_preview = render_preview
make_fixture_assets = fixture_occurrence_assets
preflight_geometry = preliminary_geometry
PhysicalPlacement = FigurePlacement
MillimetreRect = PhysicalRect
PosterDimensions = PosterSize
