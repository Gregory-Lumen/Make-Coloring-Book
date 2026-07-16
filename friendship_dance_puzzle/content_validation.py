"""Semantic content checks and deterministic ownership heatmaps for posters."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Iterable, Mapping

from .artifact_io import canonical_json
from .poster import (
    MIN_EFFECTIVE_PPI,
    MIN_PATH_CLEARANCE_MM,
    MIN_TEXT_SIZE_MM,
    POSTER_PIXELS_PER_MM,
    POSTER_REVIEW_HEIGHT_PX,
    POSTER_REVIEW_WIDTH_PX,
    POSTER_HEIGHT_MM,
    POSTER_TITLE,
    POSTER_WIDTH_MM,
    SECONDARY_MOTIF_CAP,
    PosterComposition,
    PosterSize,
    SemanticMask,
    caption_rects,
)
from .spec import MOVE_ORDER, build_spec, move_label, validate_spec


@dataclass(frozen=True)
class PieceContentScore:
    owner: str
    figure_ink: float
    number_ink: float
    label_ink: float
    eroded_core_area_mm2: float

    @property
    def total(self) -> float:
        return self.figure_ink + self.number_ink + self.label_ink

    def as_dict(self) -> dict[str, Any]:
        return {"owner": self.owner, "figure_ink": self.figure_ink,
                "number_ink": self.number_ink, "label_ink": self.label_ink,
                "eroded_core_area_mm2": self.eroded_core_area_mm2,
                "total": self.total}


@dataclass(frozen=True)
class ContentValidation:
    valid: bool
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    scores: tuple[PieceContentScore, ...]
    ownership: Mapping[str, tuple[str, ...]]

    def as_dict(self) -> dict[str, Any]:
        return {"valid": self.valid, "errors": list(self.errors),
                "warnings": list(self.warnings),
                "scores": [score.as_dict() for score in self.scores],
                "ownership": {key: list(value) for key, value in self.ownership.items()}}


def reconstruct_ownership(source: PosterComposition | Iterable[SemanticMask]) -> dict[str, tuple[str, ...]]:
    """Rebuild semantic ownership from masks instead of trusting draw order."""
    masks = source.masks if isinstance(source, PosterComposition) else tuple(source)
    ownership: dict[str, list[str]] = {}
    for mask in masks:
        ownership.setdefault(mask.owner, []).append(mask.kind)
    return {owner: tuple(kinds) for owner, kinds in sorted(ownership.items())}


def _scores(poster: PosterComposition) -> tuple[PieceContentScore, ...]:
    by_owner: dict[str, dict[str, SemanticMask]] = {}
    for mask in poster.masks:
        if mask.primary and mask.owner.startswith("piece-"):
            by_owner.setdefault(mask.owner, {})[mask.kind] = mask
    result: list[PieceContentScore] = []
    assets = {asset.occurrence: asset for asset in poster.assets}
    placements = {f"piece-{placement.sequence:02d}": placement
                  for placement in poster.geometry.figures}
    for owner in sorted(by_owner):
        masks = by_owner[owner]
        placement = placements.get(owner)
        if placement is None:
            raise ValueError(f"semantic mask owner has no figure placement: {owner}")
        asset = assets.get(placement.occurrence)
        figure_ink = asset.ink_ratio if asset is not None else 0.0
        result.append(PieceContentScore(
            owner, figure_ink,
            masks.get("number", SemanticMask("", "", poster.geometry.title_rect)).ink_score,
            masks.get("label", SemanticMask("", "", poster.geometry.title_rect)).ink_score,
            masks.get("figure", SemanticMask("", "", poster.geometry.title_rect)).eroded_core_area_mm2))
    return tuple(result)


def _structural_errors(poster: PosterComposition) -> list[str]:
    errors: list[str] = []
    manifest = poster.manifest
    geometry = poster.geometry
    if manifest.title != POSTER_TITLE:
        errors.append("poster title must be exactly Friendship Dance!")
    if manifest.size.width_mm >= manifest.size.height_mm:
        errors.append("poster must be portrait")
    if len(geometry.figures) != 15:
        errors.append("poster must contain exactly fifteen figures")
        return errors
    if tuple((p.row, p.column) for p in geometry.figures) != tuple(
        (row, column) for row in range(5) for column in range(3)
    ):
        errors.append("figures must use the exact 3x5 row-major layout")
    if tuple(p.move for p in geometry.figures) != tuple(move.value for move in MOVE_ORDER):
        errors.append("figure move order does not match the canonical dance")
    if abs(geometry.third_column_offset_mm) > 1e-9:
        errors.append("third dance column must not receive a special seam offset")
    if geometry.motif_rects or manifest.motif_bindings or manifest.motif_placements:
        errors.append("portrait poster must not contain decorative symbols or a border")
    if len({p.asset_id for p in geometry.figures}) != 15:
        errors.append("figure asset identities must be distinct")
    if len(manifest.occurrence_bindings) != 15:
        errors.append("manifest must bind all fifteen occurrences")
    for placement in geometry.figures:
        if not placement.rect.within(manifest.size):
            errors.append(f"piece-{placement.sequence:02d} is outside the poster")
        if placement.path_clearance_mm < MIN_PATH_CLEARANCE_MM:
            errors.append(f"piece-{placement.sequence:02d} lacks path clearance")
    centres_x = [placement.rect.x_mm + placement.rect.width_mm / 2 for placement in geometry.figures[:3]]
    centres_y = [
        geometry.figures[index].rect.y_mm + geometry.figures[index].rect.height_mm / 2
        for index in (0, 3, 6, 9, 12)
    ]
    if len({round(centres_x[index + 1] - centres_x[index], 6) for index in range(2)}) != 1:
        errors.append("figure columns are not evenly spaced")
    if len({round(centres_y[index + 1] - centres_y[index], 6) for index in range(4)}) != 1:
        errors.append("figure rows are not evenly spaced")
    if abs(centres_x[1] - geometry.center_seam_mm) > 1e-6:
        errors.append("middle figure column is not centered on the seam")
    if len({round(placement.rect.height_mm, 6) for placement in geometry.figures}) != 1:
        errors.append("figures do not share one common foreground height")
    if not 164.5 <= geometry.common_ink_height_mm <= 165.5:
        errors.append("common foreground height must be 165mm plus or minus 0.5mm")
    if geometry.figures[0].rect.y_mm != 186.0:
        errors.append("first figure row must start at 186mm")
    if geometry.figures[-1].rect.bottom_mm > 1363.5:
        errors.append("last figure row exceeds the portrait layout bound")
    for first, second in zip(geometry.figures, geometry.figures[3:]):
        _, first_caption = caption_rects(first, geometry.center_seam_mm)
        if second.rect.y_mm - first_caption.bottom_mm > 45.0:
            errors.append("inter-row content gap exceeds 45mm")
            break
    expected_captions = tuple(f"{item.occurrence} {move_label(item.move)}" for item in build_spec().occurrences)
    texts = tuple(item.text for item in manifest.text_items)
    if (
        texts.count(POSTER_TITLE) != 1
        or tuple(item.text for item in manifest.text_items if item.role.startswith("caption-")) != expected_captions
        or len(texts) != 16
    ):
        errors.append("poster text does not match the approved allowlist")
    metadata = manifest.render_metadata
    if (
        metadata.get("pixels_per_mm") != POSTER_PIXELS_PER_MM
        or metadata.get("width_px") != POSTER_REVIEW_WIDTH_PX
        or metadata.get("height_px") != POSTER_REVIEW_HEIGHT_PX
        or metadata.get("mode") != "1"
        or metadata.get("resample") != "lanczos"
        or metadata.get("dither") != "none"
        or metadata.get("minimum_effective_ppi") != MIN_EFFECTIVE_PPI
    ):
        errors.append("poster render metadata is invalid")
    if len(metadata.get("fonts", ())) != 2:
        errors.append("poster font provenance is incomplete")
    if metadata.get("caption_font_size_mm") != 36.0 or metadata.get("title_font_size_mm") != 96.0:
        errors.append("poster natural typography metadata is invalid")
    expected_mapping = {
        sequence: 10 if sequence == 3 else 3 if sequence == 10 else sequence
        for sequence in range(1, 16)
    }
    if len(manifest.display_mapping) != 15:
        errors.append("portrait presentation mapping is incomplete")
    for placement in geometry.figures:
        ppi = min(
            1024 * 25.4 / placement.rect.width_mm,
            1536 * 25.4 / placement.rect.height_mm,
        )
        if ppi < MIN_EFFECTIVE_PPI:
            errors.append(f"piece-{placement.sequence:02d} has insufficient source PPI")
        if placement.display_occurrence != expected_mapping[placement.sequence]:
            errors.append(f"piece-{placement.sequence:02d} has an invalid display mapping")
    for mask in manifest.masks:
        if not mask.rect.within(manifest.size):
            errors.append(f"mask {mask.owner}/{mask.kind} is outside the poster")
    return errors


def validate_content(poster: PosterComposition, *, strict: bool = True) -> ContentValidation:
    """Validate content ownership, non-blank pieces, and safe semantic spacing."""
    if not isinstance(poster, PosterComposition):
        raise TypeError("validate_content expects PosterComposition")
    errors = _structural_errors(poster)
    warnings: list[str] = []
    expected_kinds = {"figure", "number", "label"}
    ownership = reconstruct_ownership(poster)
    scores = _scores(poster)
    for sequence in range(1, 16):
        owner = f"piece-{sequence:02d}"
        kinds = set(ownership.get(owner, ()))
        if not expected_kinds <= kinds:
            errors.append(f"{owner} is missing a primary figure, number, or label mask")
        score = next((item for item in scores if item.owner == owner), None)
        if score is None or score.eroded_core_area_mm2 <= 0 or score.total <= 0:
            errors.append(f"{owner} is blank or decoration-only")
        elif score.figure_ink <= 0:
            errors.append(f"{owner} is blank or decoration-only in its eroded core")
    primary_kinds = {mask.kind for mask in poster.masks if mask.primary}
    if not {"figure", "title", "number", "label"} <= primary_kinds:
        errors.append("semantic primary masks must cover figures, title, numbers, and labels")
    if any(mask.kind == "secondary-motif" for mask in poster.masks):
        errors.append("portrait poster must not contain secondary motif masks")
    if any(mask.kind in {"number", "label"} and mask.rect.height_mm < MIN_TEXT_SIZE_MM
           for mask in poster.masks):
        errors.append("labels and sequence numbers must be at least 6mm high")
    bindings = {int(item["occurrence"]): item for item in poster.manifest.occurrence_bindings}
    assets = {asset.occurrence: asset for asset in poster.assets}
    spec = build_spec()
    expected_occurrences = {item.occurrence: item for item in spec.occurrences}
    for occurrence in range(1, 16):
        binding = bindings.get(occurrence)
        asset = assets.get(occurrence)
        if binding is None or asset is None:
            errors.append(f"occurrence {occurrence} has no approved asset binding")
        elif not asset.approved or binding.get("sha256") != asset.sha256:
            errors.append(f"occurrence {occurrence} has an unapproved or changed asset")
        elif (
            asset.orientation != expected_occurrences[occurrence].metadata.orientation.value
            or asset.profile_id != expected_occurrences[occurrence].metadata.profile_ids[0]
        ):
            errors.append(f"occurrence {occurrence} has changed identity metadata")
    for placement in poster.geometry.figures:
        binding = bindings.get(placement.display_occurrence)
        if binding is None or placement.asset_id != binding.get("asset_id"):
            errors.append(f"piece-{placement.sequence:02d} is not bound to its manifest asset")
    report = ContentValidation(not errors, tuple(errors), tuple(warnings), scores, ownership)
    if strict and errors:
        raise ValueError("; ".join(errors))
    return report


def validate_poster(poster: PosterComposition, *, strict: bool = True) -> ContentValidation:
    return validate_content(poster, strict=strict)


def validate_poster_content(poster: PosterComposition, *, strict: bool = True) -> ContentValidation:
    return validate_content(poster, strict=strict)


def score_ink(poster: PosterComposition) -> tuple[PieceContentScore, ...]:
    return _scores(poster)


def heatmap_data(poster: PosterComposition) -> dict[str, Any]:
    report = validate_content(poster, strict=False)
    return {"schema_version": 1, "width_mm": poster.geometry.size.width_mm,
            "height_mm": poster.geometry.size.height_mm,
            "pieces": [score.as_dict() for score in report.scores]}


def render_heatmap_json(poster: PosterComposition, destination: str | None = None) -> str:
    output = canonical_json(heatmap_data(poster))
    if destination is not None:
        with open(destination, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(output)
    return output


def render_heatmap_svg(poster: PosterComposition, destination: str | None = None) -> str:
    report = validate_content(poster, strict=False)
    score_by_owner = {score.owner: score.total for score in report.scores}
    maximum = max(score_by_owner.values(), default=1.0)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{poster.geometry.size.width_mm:g}mm" '
             f'height="{poster.geometry.size.height_mm:g}mm" viewBox="0 0 '
             f'{poster.geometry.size.width_mm:g} {poster.geometry.size.height_mm:g}">']
    for placement in poster.geometry.figures:
        ratio = score_by_owner.get(f"piece-{placement.sequence:02d}", 0.0) / maximum
        shade = max(0, min(255, int(255 - ratio * 220)))
        rect = placement.rect
        parts.append(f'<rect x="{rect.x_mm:g}" y="{rect.y_mm:g}" width="{rect.width_mm:g}" '
                     f'height="{rect.height_mm:g}" fill="rgb({shade},{shade},{shade})" '
                     f'data-owner="piece-{placement.sequence:02d}"/>')
    parts.append("</svg>")
    output = "".join(parts)
    if destination is not None:
        with open(destination, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(output)
    return output


def serialize_validation(report: ContentValidation) -> str:
    return canonical_json(report.as_dict())


# Aliases make the validation surface discoverable without adding CLI coupling.
validate = validate_content
content_validation = validate_content
validate_poster_layout = validate_content
reconstruct_mask_ownership = reconstruct_ownership
ink_scores = score_ink
heatmap_json = render_heatmap_json
heatmap_svg = render_heatmap_svg
