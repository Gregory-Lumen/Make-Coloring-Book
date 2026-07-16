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
POSTER_SCHEMA_VERSION = 2
SECONDARY_MOTIF_CAP = 40
MIN_TEXT_SIZE_MM = 6.0
MIN_PATH_CLEARANCE_MM = 10.0
POSTER_PIXELS_PER_MM = 10
POSTER_REVIEW_WIDTH_PX = int(POSTER_WIDTH_MM * POSTER_PIXELS_PER_MM)
POSTER_REVIEW_HEIGHT_PX = int(POSTER_HEIGHT_MM * POSTER_PIXELS_PER_MM)
POSTER_THRESHOLD = 200
MIN_EFFECTIVE_PPI = 240
Image.MAX_IMAGE_PIXELS = max(
    Image.MAX_IMAGE_PIXELS or 0,
    POSTER_REVIEW_WIDTH_PX * POSTER_REVIEW_HEIGHT_PX,
)
MAX_FIGURE_WIDTH_MM = 160.0
MAX_FOREGROUND_HEIGHT_MM = 130.0
MOTIF_PATHS = (
    ("sun", "birthday_lock_puzzle/assets/symbols/sun.png"),
    ("rainbow", "birthday_lock_puzzle/assets/symbols/rainbow.png"),
    ("heart", "birthday_lock_puzzle/assets/symbols/heart.png"),
    ("star", "birthday_lock_puzzle/assets/symbols/star.png"),
    ("handshake", "birthday_lock_puzzle/assets/symbols/handshake.png"),
    ("smiley_face", "birthday_lock_puzzle/assets/symbols/smiley_face.png"),
    ("flower", "birthday_lock_puzzle/assets/symbols/flower.png"),
    ("balloon", "birthday_lock_puzzle/assets/symbols/balloon.png"),
    ("butterfly", "birthday_lock_puzzle/assets/symbols/butterfly.png"),
    ("gem", "birthday_lock_puzzle/assets/symbols/gem.png"),
)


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
    ("left-border-text", "Follow the Moves", PhysicalRect(18.0, 55.0, 26.0, 180.0), 90),
    ("right-border-text", "Dance Together", PhysicalRect(1252.0, 55.0, 26.0, 180.0), 270),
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
class MotifAsset:
    asset_id: str
    path: str
    data: bytes

    def __post_init__(self) -> None:
        if not self.asset_id or not self.path or not self.data:
            raise ValueError("motif assets require an id, path, and PNG bytes")
        with Image.open(BytesIO(self.data)) as image:
            if image.format != "PNG" or image.mode != "1":
                raise ValueError("motif assets must be mode-1 PNGs")

    @property
    def sha256(self) -> str:
        return sha256_bytes(self.data)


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
        return f"{self.sequence} {self.name}"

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
class TextItem:
    role: str
    text: str
    rect: PhysicalRect
    rotation_degrees: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "text": self.text,
            "rect": self.rect.as_dict(),
            "rotation_degrees": self.rotation_degrees,
        }


@dataclass(frozen=True)
class PosterGeometry:
    size: PosterSize
    preliminary: tuple[PhysicalRect, ...]
    figures: tuple[FigurePlacement, ...]
    title_rect: PhysicalRect
    motif_rects: tuple[PhysicalRect, ...]
    center_seam_mm: float
    third_column_offset_mm: float
    common_ink_height_mm: float
    max_ink_width_mm: float


@dataclass(frozen=True)
class PosterManifest:
    schema_version: int
    title: str
    printed_label: str
    size: PosterSize
    geometry: PosterGeometry
    occurrence_bindings: tuple[dict[str, Any], ...]
    motif_bindings: tuple[dict[str, Any], ...]
    motif_placements: tuple[dict[str, Any], ...]
    text_items: tuple[TextItem, ...]
    render_metadata: Mapping[str, Any]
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
            "common_ink_height_mm": self.geometry.common_ink_height_mm,
            "max_ink_width_mm": self.geometry.max_ink_width_mm,
            "motif_bindings": self.motif_bindings,
            "motif_placements": self.motif_placements,
            "text_items": [item.as_dict() for item in self.text_items],
            "render_metadata": self.render_metadata,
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
            "common_ink_height_mm": self.geometry.common_ink_height_mm,
            "max_ink_width_mm": self.geometry.max_ink_width_mm,
        }
        return {
            "schema_version": self.schema_version, "title": self.title,
            "printed_label": self.printed_label, "geometry": geometry,
            "geometry_digest": self.geometry_digest,
            "occurrence_digest": self.occurrence_digest,
            "occurrence_bindings": list(self.occurrence_bindings),
            "motif_bindings": list(self.motif_bindings),
            "motif_placements": list(self.motif_placements),
            "text_items": [item.as_dict() for item in self.text_items],
            "render_metadata": dict(self.render_metadata),
            "masks": [mask.as_dict() for mask in self.masks],
            "secondary_motif_cap": self.secondary_motif_cap,
        }


@dataclass(frozen=True)
class PosterComposition:
    manifest: PosterManifest
    assets: tuple[OccurrenceAsset, ...]
    motifs: tuple[MotifAsset, ...]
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
            "motifs": [
                {
                    "asset_id": motif.asset_id,
                    "path": motif.path,
                    "sha256": motif.sha256,
                    "data": b64encode(motif.data).decode("ascii"),
                }
                for motif in self.motifs
            ],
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


def _foreground_bounds(asset: OccurrenceAsset) -> tuple[int, int, int, int]:
    with Image.open(BytesIO(asset.data)) as image:
        bounds = image.point(lambda value: 255 if value == 0 else 0).getbbox()
    if bounds is None:
        raise ValueError(f"occurrence {asset.occurrence} has no foreground")
    return bounds


def foreground_png(data: bytes) -> bytes:
    """Crop a normalized figure to its measured ink envelope for every renderer."""
    with Image.open(BytesIO(data)) as source:
        image = source.convert("1")
        bounds = image.point(lambda value: 255 if value == 0 else 0).getbbox()
        if bounds is None:
            raise ValueError("figure has no foreground")
        cropped = image.crop(bounds)
    output = BytesIO()
    cropped.save(output, format="PNG", optimize=False, compress_level=9)
    return output.getvalue()


def _load_motif_assets() -> tuple[MotifAsset, ...]:
    repository = Path(__file__).resolve().parents[1]
    symbol_manifest = json.loads(
        (repository / "birthday_lock_puzzle" / "data" / "symbol-manifest.json").read_text(
            encoding="utf-8"
        )
    )["assets"]
    assets: list[MotifAsset] = []
    for asset_id, relative_path in MOTIF_PATHS:
        record = symbol_manifest.get(asset_id)
        if not isinstance(record, dict) or record.get("state") != "complete":
            raise ValueError(f"approved lock symbol is unavailable: {asset_id}")
        path = repository / relative_path
        data = path.read_bytes()
        if sha256_bytes(data) != record.get("normalized_sha256"):
            raise ValueError(f"approved lock symbol hash changed: {asset_id}")
        assets.append(MotifAsset(asset_id, relative_path, data))
    return tuple(assets)


def _border_rects(size: PosterSize) -> tuple[PhysicalRect, ...]:
    icon = 26.0
    top_x = (56.0, 140.0, 224.0, 1072.0, 1156.0, 1240.0)
    side_y = (142.0, 246.0, 350.0, 454.0, 558.0, 662.0)
    top = tuple(PhysicalRect(x - icon / 2, 26.0, icon, icon) for x in top_x)
    bottom = tuple(
        PhysicalRect(x - icon / 2, size.height_mm - 52.0, icon, icon) for x in top_x
    )
    left = tuple(PhysicalRect(54.0, y - icon / 2, icon, icon) for y in side_y)
    right = tuple(
        PhysicalRect(size.width_mm - 80.0, y - icon / 2, icon, icon) for y in side_y
    )
    return top + bottom + left + right


def _make_geometry(
    size: PosterSize,
    spec: FriendshipDanceSpec,
    assets: tuple[OccurrenceAsset, ...],
) -> PosterGeometry:
    preliminary = preliminary_geometry(size, spec)
    seam = size.width_mm / 2
    by_occurrence = {asset.occurrence: asset for asset in assets}
    bounds = {
        occurrence: _foreground_bounds(asset)
        for occurrence, asset in by_occurrence.items()
    }
    ratios = {
        occurrence: (box[2] - box[0]) / (box[3] - box[1])
        for occurrence, box in bounds.items()
    }
    common_ink_height = min(
        MAX_FOREGROUND_HEIGHT_MM,
        MAX_FIGURE_WIDTH_MM / max(ratios.values()),
        min(
            min(FIGURE_WIDTH_PX / ratio, FIGURE_HEIGHT_PX)
            * 25.4
            / (MIN_EFFECTIVE_PPI + 0.1)
            for ratio in ratios.values()
        ),
    )
    max_ink_width = max(common_ink_height * ratio for ratio in ratios.values())
    column_left, column_right = 160.0, size.width_mm - 160.0
    column_pitch = (column_right - column_left) / 4
    column_centres = tuple(column_left + column_pitch * index for index in range(5))
    baseline_top, baseline_bottom = 230.0, 630.0
    row_pitch = (baseline_bottom - baseline_top) / 2
    baselines = tuple(baseline_top + row_pitch * index for index in range(3))
    figures: list[FigurePlacement] = []
    poses = {p.move: p for p in spec.poses}
    for index, occurrence in enumerate(spec.occurrences):
        row, column = divmod(index, 5)
        figure_height = common_ink_height
        figure_width = figure_height * ratios[occurrence.occurrence]
        rect = PhysicalRect(
            column_centres[column] - figure_width / 2,
            baselines[row] - figure_height,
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
        PhysicalRect(300.0, 16.0, size.width_mm - 600.0, 82.0),
        _border_rects(size),
        seam, 0.0, common_ink_height, max_ink_width)


def _text_items(geometry: PosterGeometry) -> tuple[TextItem, ...]:
    result = [
        TextItem("title", POSTER_TITLE, geometry.title_rect),
        *(
            TextItem(owner, text, rect, rotation)
            for owner, text, rect, rotation in INSTRUCTION_TEXTS
        ),
    ]
    for placement in geometry.figures:
        number_rect, label_rect = caption_rects(placement, geometry.center_seam_mm)
        result.append(
            TextItem(
                f"caption-{placement.sequence}",
                placement.caption,
                PhysicalRect(
                    number_rect.x_mm,
                    number_rect.y_mm,
                    label_rect.right_mm - number_rect.x_mm,
                    max(number_rect.height_mm, label_rect.height_mm),
                ),
            )
        )
    return tuple(result)


def _masks(geometry: PosterGeometry) -> tuple[SemanticMask, ...]:
    masks: list[SemanticMask] = [
        SemanticMask("poster-title", "title", geometry.title_rect, True),
    ]
    masks.extend(
        SemanticMask(owner, "instruction", rect, True, 0.5, rect.width_mm * rect.height_mm)
        for owner, _, rect, _ in INSTRUCTION_TEXTS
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
    _ = center_seam_mm
    return (
        PhysicalRect(placement.rect.x_mm, placement.rect.bottom_mm + 8.0, 28.0, 20.0),
        PhysicalRect(
            placement.rect.x_mm + 30.0,
            placement.rect.bottom_mm + 8.0,
            max(0.0, placement.rect.width_mm - 30.0),
            20.0,
        ),
    )


def _svg(
    composition_manifest: PosterManifest,
    assets: tuple[OccurrenceAsset, ...],
    motifs: tuple[MotifAsset, ...],
) -> str:
    size = composition_manifest.size
    asset_by_occurrence = {a.occurrence: a for a in assets}
    geometry = composition_manifest.geometry
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{size.width_mm:g}mm" '
             f'height="{size.height_mm:g}mm" viewBox="0 0 {size.width_mm:g} {size.height_mm:g}">',
             '<rect width="100%" height="100%" fill="white"/>']
    motif_by_id = {motif.asset_id: motif for motif in motifs}
    for placement in composition_manifest.motif_placements:
        motif = motif_by_id[placement["asset_id"]]
        rect = _rect(placement["rect"])
        encoded = b64encode(motif.data).decode("ascii")
        parts.append(
            f'<image x="{rect.x_mm:g}" y="{rect.y_mm:g}" width="{rect.width_mm:g}" '
            f'height="{rect.height_mm:g}" preserveAspectRatio="xMidYMid meet" '
            f'href="data:image/png;base64,{encoded}"/>'
        )
    parts.append('<text x="648" y="77" text-anchor="middle" fill="white" stroke="black" '
                'stroke-width="2.5" paint-order="stroke" font-family="Fredoka" '
                'font-size="54" font-weight="700">Friendship Dance!</text>')
    for _, text, rect, rotation in INSTRUCTION_TEXTS:
        parts.append(
            f'<text x="{rect.x_mm + rect.width_mm / 2:g}" y="{rect.y_mm + rect.height_mm / 2:g}" '
            f'transform="rotate({rotation:g} {rect.x_mm + rect.width_mm / 2:g} '
            f'{rect.y_mm + rect.height_mm / 2:g})" '
            'text-anchor="middle" fill="black" font-family="Atkinson Hyperlegible" '
            f'font-size="18">{text}</text>'
        )
    for placement in geometry.figures:
        asset = asset_by_occurrence[placement.occurrence]
        rect = placement.rect
        encoded = b64encode(foreground_png(asset.data)).decode("ascii")
        parts.append(f'<image x="{rect.x_mm:g}" y="{rect.y_mm:g}" width="{rect.width_mm:g}" '
                     f'height="{rect.height_mm:g}" preserveAspectRatio="xMidYMid meet" '
                     f'href="data:image/png;base64,{encoded}"/>')
        number_rect, label_rect = caption_rects(placement, geometry.center_seam_mm)
        parts.append(f'<text x="{(number_rect.x_mm + label_rect.right_mm) / 2:g}" '
                     f'y="{number_rect.bottom_mm:g}" text-anchor="middle" '
                     f'fill="black" font-family="Atkinson Hyperlegible" '
                     f'font-size="18">{html.escape(placement.caption)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def compose_poster(
    approved_occurrences: Any = None,
    *,
    spec: FriendshipDanceSpec | None = None,
    size: PosterSize | None = None,
    width_mm: float = POSTER_WIDTH_MM,
    height_mm: float = POSTER_HEIGHT_MM,
    motifs: Iterable[MotifAsset] | None = None,
) -> PosterComposition:
    """Compose the canonical 3-by-5 poster from approved mode-1 occurrences."""
    value = spec or build_spec()
    validate_spec(value)
    page = size or PosterSize(width_mm, height_mm)
    assets = _coerce_assets(approved_occurrences, value)
    by_occurrence = {a.occurrence: a for a in assets}
    motif_assets = tuple(motifs) if motifs is not None else _load_motif_assets()
    if tuple(item.asset_id for item in motif_assets) != tuple(item[0] for item in MOTIF_PATHS):
        raise ValueError("poster requires the approved continuous lock-symbol border")
    geometry = _make_geometry(page, value, assets)
    figures = tuple(FigurePlacement(
        p.sequence, p.move, p.name, p.occurrence, by_occurrence[p.occurrence].asset_id,
        p.rect, p.row, p.column, p.orientation, p.path_clearance_mm,
        by_occurrence[p.occurrence].profile_id)
        for p in geometry.figures)
    geometry = PosterGeometry(page, geometry.preliminary, figures, geometry.title_rect,
                              geometry.motif_rects, geometry.center_seam_mm,
                              geometry.third_column_offset_mm,
                              geometry.common_ink_height_mm,
                              geometry.max_ink_width_mm)
    bindings = tuple({"occurrence": a.occurrence, "asset_id": a.asset_id,
                      "sha256": a.sha256, "approved": a.approved,
                      "orientation": a.orientation, "profile_id": a.profile_id}
                     for a in assets)
    motif_bindings = tuple(
        {"asset_id": motif.asset_id, "path": motif.path, "sha256": motif.sha256}
        for motif in motif_assets
    )
    motif_placements = tuple(
        {"asset_id": motif_assets[index % len(motif_assets)].asset_id, "rect": rect.as_dict()}
        for index, rect in enumerate(geometry.motif_rects)
    )
    repository = Path(__file__).resolve().parents[1]
    font_paths = (
        "friendship_dance_puzzle/data/fonts/Fredoka-Variable.ttf",
        "friendship_dance_puzzle/data/fonts/AtkinsonHyperlegible-Regular.ttf",
    )
    render_metadata = {
        "pixels_per_mm": POSTER_PIXELS_PER_MM,
        "width_px": POSTER_REVIEW_WIDTH_PX,
        "height_px": POSTER_REVIEW_HEIGHT_PX,
        "mode": "1",
        "threshold": POSTER_THRESHOLD,
        "resample": "lanczos",
        "dither": "none",
        "minimum_effective_ppi": MIN_EFFECTIVE_PPI,
        "fonts": [
            {"path": path, "sha256": sha256_bytes((repository / path).read_bytes())}
            for path in font_paths
        ],
    }
    manifest = PosterManifest(
        POSTER_SCHEMA_VERSION,
        POSTER_TITLE,
        PRINTED_LABEL,
        page,
        geometry,
        bindings,
        motif_bindings,
        motif_placements,
        _text_items(geometry),
        render_metadata,
        _masks(geometry),
    )
    return PosterComposition(manifest, assets, motif_assets, _svg(manifest, assets, motif_assets))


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
    motifs = tuple(
        MotifAsset(str(item["asset_id"]), str(item["path"]), b64decode(item["data"]))
        for item in data.get("motifs", ())
    )
    manifest_data = data["manifest"]
    result = compose_poster(
        assets, width_mm=float(manifest_data["geometry"]["size"]["width_mm"]),
        height_mm=float(manifest_data["geometry"]["size"]["height_mm"]),
        motifs=motifs,
    )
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


def _draw_vertical_text(
    image: Image.Image,
    text: str,
    rect: PhysicalRect,
    rotation: int,
    font: ImageFont.FreeTypeFont,
    scale_x: float,
    scale_y: float,
) -> None:
    mask = Image.new(
        "L",
        (max(1, round(rect.height_mm * scale_y)), max(1, round(rect.width_mm * scale_x))),
        0,
    )
    draw = ImageDraw.Draw(mask)
    draw.text((mask.width // 2, mask.height // 2), text, fill=255, font=font, anchor="mm")
    rotated = mask.rotate(rotation, expand=True, resample=Image.Resampling.BICUBIC)
    x = round((rect.x_mm + rect.width_mm / 2) * scale_x - rotated.width / 2)
    y = round((rect.y_mm + rect.height_mm / 2) * scale_y - rotated.height / 2)
    image.paste(0, (x, y), rotated)


def render_preview_png(
    poster: PosterComposition,
    destination: str | Path | None = None,
    *,
    width_px: int = POSTER_REVIEW_WIDTH_PX,
    height_px: int = POSTER_REVIEW_HEIGHT_PX,
) -> bytes:
    """Rasterize at 10px/mm in L, then threshold to a dither-free mode-1 review PNG."""
    if width_px < 1 or height_px < 1:
        raise ValueError("preview dimensions must be positive")
    image = Image.new("L", (width_px, height_px), 255)
    scale_x = width_px / poster.geometry.size.width_mm
    scale_y = height_px / poster.geometry.size.height_mm
    font_scale = min(scale_x, scale_y)
    font_dir = files("friendship_dance_puzzle").joinpath("data", "fonts")
    title_font = ImageFont.truetype(
        str(font_dir.joinpath("Fredoka-Variable.ttf")), max(1, round(54 * font_scale))
    )
    text_font = ImageFont.truetype(
        str(font_dir.joinpath("AtkinsonHyperlegible-Regular.ttf")),
        max(1, round(18 * font_scale)),
    )
    draw = ImageDraw.Draw(image)
    motifs = {motif.asset_id: motif for motif in poster.motifs}
    for placement in poster.manifest.motif_placements:
        motif = motifs[placement["asset_id"]]
        rect = _rect(placement["rect"])
        with Image.open(BytesIO(motif.data)) as source:
            symbol = source.convert("L").resize(
                (round(rect.width_mm * scale_x), round(rect.height_mm * scale_y)),
                Image.Resampling.LANCZOS,
            )
        image.paste(symbol, (round(rect.x_mm * scale_x), round(rect.y_mm * scale_y)))
    draw.text((width_px // 2, round(64 * scale_y)), POSTER_TITLE, fill=255, stroke_width=8,
              stroke_fill=0, font=title_font, anchor="mm")
    for _, text, rect, rotation in INSTRUCTION_TEXTS:
        _draw_vertical_text(image, text, rect, rotation, text_font, scale_x, scale_y)
    assets = {asset.occurrence: asset for asset in poster.assets}
    for placement in poster.geometry.figures:
        asset = assets[placement.occurrence]
        with Image.open(BytesIO(foreground_png(asset.data))) as source:
            figure = source.convert("L").resize(
                (
                    max(1, round(placement.width_mm * scale_x)),
                    max(1, round(placement.height_mm * scale_y)),
                ),
                Image.Resampling.LANCZOS,
            )
        image.paste(figure, (round(placement.x_mm * scale_x), round(placement.y_mm * scale_y)))
        number_rect, label_rect = caption_rects(placement, poster.geometry.center_seam_mm)
        draw.text(
            (
                round(((number_rect.x_mm + label_rect.right_mm) / 2) * scale_x),
                round(number_rect.bottom_mm * scale_y),
            ),
            placement.caption,
            fill=0,
            font=text_font,
            anchor="ms",
        )
    stream = BytesIO()
    image.point(lambda value: 255 if value >= POSTER_THRESHOLD else 0, mode="1").save(
        stream, format="PNG", optimize=False, compress_level=9
    )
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
