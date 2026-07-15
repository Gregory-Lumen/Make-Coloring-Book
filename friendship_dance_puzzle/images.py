"""Cached, normalized Friendship Dance candidates and occurrences."""
from __future__ import annotations
from dataclasses import dataclass
from io import BytesIO
import hashlib
import json
import os
from pathlib import Path
from typing import Iterable, Mapping, Sequence
from PIL import Image, ImageDraw, ImageFont
from PIL.PngImagePlugin import PngInfo
from .artifact_io import atomic_write_bytes
from .dimensions import FIGURE_HEIGHT_PX, FIGURE_WIDTH_PX
from .image_backend import (
    CANONICAL_SIZE, BackendIdentity, DanceImageBackend, FixtureDanceBackend,
    LazyAzureImageBackend,
)
from .spec import (
    DanceMove,
    FriendshipDanceSpec,
    MoveOccurrence,
    PoseContract,
    build_spec,
    canonical_spec_slice_digest,
    move_label,
    occurrence_rendering_contract,
    occurrence_spec_slice_digest,
    validate_spec,
)
CANONICAL_DIMENSIONS = (FIGURE_WIDTH_PX, FIGURE_HEIGHT_PX)
NORMALIZATION_THRESHOLD = 200
NORMALIZATION_VERSION = "friendship-dance-mode1-v1"
PROMPT_VERSION = "friendship-dance-canonical-prompt-v2"
OCCURRENCE_PROMPT_VERSION = "friendship-dance-occurrence-prompt-v3"
CACHE_SCHEMA_VERSION = 2
MIN_FRAME_MARGIN = 16
LEGACY_FULL_SPEC_DIGEST = "1a3e8d84aee32c71ca618ee03a4f9b9ccf9e1274024dd270b8420f3b71a56ff0"
BASE_OCCURRENCE_CONTRACT_VERSION = "occurrence-contract-v1"
SHARED_COLORING_STYLE = (
    "Movement and readability are the emphasis: use an energetic action pose with visibly "
    "engaged joints and torso, dynamic asymmetry or weight shift where appropriate, and a "
    "lively expression. Use a consistent simple friendly coloring-book style across every "
    "pose: clean bold black outlines, white interior open coloring areas, consistent line "
    "weight, and consistent child proportions. Never use a silhouette, solid-black body or "
    "clothing mass, large filled region, shading, grayscale, hatching, gradient, scene, "
    "background, floor, shadow, or text. Allow only a few simple outline motion or accent "
    "marks local to the action when useful."
)
CANONICAL_FIGURE_CONSTRAINTS = (
    "Show exactly one full-body human child, from head through both feet, fully visible with "
    "a comfortable white margin. No chair, wheelchair, mobility aid, prop, animal, mascot, "
    "costume, or second figure."
)
class ImageLayerError(ValueError):
    """Base error for invalid image bytes or cache state."""
    def __init__(self, message: str, *, code: str = "image-error", details: Mapping[str, object] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})
class ImageFormatError(ImageLayerError):
    pass
class CacheCorruptionError(ImageLayerError):
    pass
def _read_png(data: bytes) -> Image.Image:
    if not isinstance(data, bytes) or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ImageFormatError("image is not PNG bytes", code="not-png")
    try:
        with Image.open(BytesIO(data)) as image:
            image.verify()
        image = Image.open(BytesIO(data))
        image.load()
        return image
    except (OSError, SyntaxError) as error:
        raise ImageFormatError("PNG is corrupt or unreadable", code="corrupt-png") from error
def _foreground_bbox(image: Image.Image) -> tuple[int, int, int, int]:
    if image.mode != "1":
        raise ImageFormatError("foreground checks require mode-1 PNG", code="wrong-mode")
    bbox = image.point(lambda value: 255 if value == 0 else 0).getbbox()
    if bbox is None:
        raise ImageFormatError("image has no black foreground", code="empty-foreground")
    return bbox
def check_foreground(data: bytes) -> tuple[int, int, int, int]:
    """Return the black foreground box, rejecting empty or non-binary images."""
    image = _read_png(data)
    if image.size != CANONICAL_DIMENSIONS:
        raise ImageFormatError("image is not 1024x1536", code="wrong-dimensions")
    if image.mode != "1":
        raise ImageFormatError("image is not mode-1", code="wrong-mode")
    values = set(image.get_flattened_data())
    if not values <= {0, 255}:
        raise ImageFormatError("image is not pure black and white", code="not-binary")
    return _foreground_bbox(image)
def check_framing(data: bytes, *, margin: int = MIN_FRAME_MARGIN) -> None:
    """Reject foreground cropped by any edge or framed too close to an edge."""
    if margin < 1:
        raise ValueError("framing margin must be positive")
    left, top, right, bottom = check_foreground(data)
    width, height = CANONICAL_DIMENSIONS
    if left < margin or top < margin or right > width - margin or bottom > height - margin:
        raise ImageFormatError("foreground is cropped or lacks framing margin",
                               code="bad-framing", details={"bbox": (left, top, right, bottom)})
def normalize_png(data: bytes) -> bytes:
    """Alpha-composite white and threshold luminance into deterministic mode-1 PNG."""
    image = _read_png(data)
    if image.size != CANONICAL_DIMENSIONS:
        raise ImageFormatError("source must already be exactly 1024x1536",
                               code="wrong-dimensions")
    white = Image.new("RGBA", CANONICAL_DIMENSIONS, (255, 255, 255, 255))
    rgba = image.convert("RGBA")
    binary = Image.alpha_composite(white, rgba).convert("L").point(
        lambda value: 255 if value >= NORMALIZATION_THRESHOLD else 0, mode="1"
    )
    output = BytesIO()
    binary.save(output, format="PNG", optimize=False, compress_level=9, pnginfo=PngInfo())
    normalized = output.getvalue()
    check_framing(normalized)
    return normalized
validate_png_bytes = check_foreground
normalize_image = normalize_png
normalize_dance_png = normalize_png
validate_foreground = check_foreground
validate_crop = check_framing
validate_framing = check_framing
@dataclass(frozen=True)
class CandidateRecord:
    move: DanceMove
    prompt: str
    cache_key: str
    path: Path
    sha256: str
    reference_sha256: str = ""
    @property
    def normalized_path(self) -> Path:
        return self.path
@dataclass(frozen=True)
class OccurrenceRecord:
    occurrence: int
    move: DanceMove
    profile_ids: tuple[str, ...]
    prompt: str
    reference_sha256: str
    cache_key: str
    path: Path
    sha256: str
    @property
    def normalized_path(self) -> Path:
        return self.path
@dataclass(frozen=True)
class DanceImageSet:
    candidates: tuple[CandidateRecord, ...]
    occurrences: tuple[OccurrenceRecord, ...]
    canonical_contact_sheet: bytes
    occurrence_contact_sheet: bytes
    @property
    def poses(self) -> tuple[CandidateRecord, ...]:
        return self.candidates
def build_pose_prompt(pose: PoseContract) -> str:
    exclusions = "; ".join(pose.exclusions)
    return (
        f"Friendship Dance coloring-page pose {pose.move.value}. Pose: {pose.body_action}; "
        f"{pose.arm_action}; {pose.hand_action}; {pose.orientation.value}. "
        f"Support: {pose.support.value}. {pose.accessibility_note} "
        f"{pose.lower_body_action} Never include: {exclusions}. "
        f"{CANONICAL_FIGURE_CONSTRAINTS} {SHARED_COLORING_STYLE}"
    )


def build_occurrence_prompt(spec: FriendshipDanceSpec, occurrence: MoveOccurrence) -> str:
    profiles = {profile.profile_id: profile for profile in spec.profiles}
    descriptions = "; ".join(
        f"{profiles[item].name}: {profiles[item].feature_description}"
        for item in occurrence.metadata.profile_ids
    )
    mobility = (
        "A wheelchair is permitted only because this occurrence profile requests it. "
        if any(profiles[item].wheelchair for item in occurrence.metadata.profile_ids)
        else "No chair, wheelchair, or mobility aid. "
    )
    contract = occurrence_rendering_contract(spec, occurrence)
    correction = f"{contract.instruction} " if contract else ""
    return (
        f"Friendship Dance occurrence {occurrence.occurrence}, {occurrence.move.value}. "
        f"Subject details: {descriptions}. {occurrence.metadata.orientation.value}. "
        f"{occurrence.metadata.accessibility_note} {occurrence.metadata.lower_body_adaptation} "
        "Preserve the approved pose reference's full-body framing and action. "
        f"{mobility}{correction}{SHARED_COLORING_STYLE}"
    )
def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
def _identity(backend: DanceImageBackend) -> BackendIdentity:
    identity = getattr(backend, "identity", None)
    if isinstance(identity, BackendIdentity):
        return identity
    deployment = getattr(backend, "deployment", "unknown")
    return BackendIdentity("custom", str(deployment))
def _atomic_bytes(path: Path, data: bytes) -> None:
    atomic_write_bytes(path, data, replace=True)
def _atomic_json(path: Path, data: object) -> None:
    _atomic_bytes(path, (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode())
def _cached(path: Path, expected: str | None) -> bytes | None:
    if not path.is_file():
        return None
    try:
        data = path.read_bytes()
        check_framing(data)
    except (OSError, ImageLayerError) as error:
        raise CacheCorruptionError(
            f"cached image is corrupt: {path}",
            code="corrupt-cache",
        ) from error
    actual = hashlib.sha256(data).hexdigest()
    if expected is not None and actual != expected:
        raise CacheCorruptionError(
            f"cached image digest changed: {path}",
            code="changed-cache",
        )
    return data
def _entry_path(
    root: Path,
    entry: object,
    folder: str,
    *,
    path_key: str = "path",
    digest_key: str = "sha256",
) -> tuple[Path, str] | None:
    if not isinstance(entry, dict) or not isinstance(entry.get(path_key), str):
        return None
    name = entry[path_key]
    if Path(name).name != name or Path(name).suffix != ".png":
        raise CacheCorruptionError("cache manifest contains an unsafe path",
                                   code="bad-manifest")
    expected = entry.get(digest_key)
    if not isinstance(expected, str) or len(expected) != 64:
        raise CacheCorruptionError("cache manifest contains an invalid digest",
                                   code="bad-manifest")
    if Path(name).stem != expected:
        raise CacheCorruptionError("cache path is not content addressed",
                                   code="bad-manifest")
    return root / folder / name, expected


def _raw_cached(path: Path, expected: str) -> bytes:
    try:
        data = path.read_bytes()
        _read_png(data)
    except (OSError, ImageLayerError) as error:
        raise CacheCorruptionError(
            f"cached raw image is corrupt: {path}",
            code="corrupt-raw-cache",
        ) from error
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        raise CacheCorruptionError(
            f"cached raw image digest changed: {path}",
            code="changed-raw-cache",
        )
    return data
def _sheet(items: Sequence[tuple[str, bytes]], *, columns: int = 5, cell: int = 256) -> bytes:
    if not items:
        raise ValueError("contact sheet needs at least one image")
    rows = (len(items) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * cell, rows * cell), "white")
    font = ImageFont.load_default()
    draw = ImageDraw.Draw(sheet)
    for index, (label, data) in enumerate(items):
        image = _read_png(data).convert("RGB")
        image.thumbnail((cell - 20, cell - 42), Image.Resampling.NEAREST)
        x = (index % columns) * cell + (cell - image.width) // 2
        y = (index // columns) * cell + 8
        sheet.paste(image, (x, y))
        draw.text(((index % columns) * cell + cell // 2,
                   (index // columns + 1) * cell - 18), label,
                  fill="black", font=font, anchor="mm")
    output = BytesIO()
    sheet.save(output, format="PNG", optimize=False, compress_level=9, pnginfo=PngInfo())
    return output.getvalue()
def canonical_contact_sheet_bytes(images: Mapping[str, bytes] | Iterable[tuple[str, bytes]]) -> bytes:
    return _sheet(tuple(images.items()) if isinstance(images, Mapping) else tuple(images))


def occurrence_review_label(occurrence: MoveOccurrence) -> str:
    """Identify an occurrence's sequence, move, and assigned child for review."""
    profiles = ", ".join(occurrence.metadata.profile_ids)
    return f"Occurrence {occurrence.occurrence:02d}: {move_label(occurrence.move)} ({profiles})"


def occurrence_contact_sheet_bytes(
    images: Mapping[int, bytes] | Iterable[tuple[int, bytes]],
    *,
    labels: Mapping[int, str] | None = None,
) -> bytes:
    items = tuple(
        ((labels or {}).get(number, f"Occurrence {number:02d}"), data)
        for number, data in (images.items() if isinstance(images, Mapping) else images)
    )
    return _sheet(items)
def write_contact_sheet(path: str | Path, data: bytes, *, overwrite: bool = True) -> Path:
    destination = Path(path)
    if destination.exists() and not overwrite:
        raise FileExistsError(destination)
    _atomic_bytes(destination, data)
    return destination
def generate_dance_images(
    output_dir: str | Path,
    backend: DanceImageBackend | None = None,
    *,
    spec: FriendshipDanceSpec | None = None,
    regenerate_poses: Iterable[DanceMove | str] = (),
    regenerate_occurrences: Iterable[int] = (),
    include_occurrences: bool = True,
    require_cached_candidates: bool = False,
) -> DanceImageSet:
    """Resume a cache, regenerating only missing, corrupt, or targeted records."""
    dance_spec = spec or build_spec()
    validate_spec(dance_spec)
    canonical_slice_digest = canonical_spec_slice_digest(dance_spec)
    service = backend or LazyAzureImageBackend()
    identity = _identity(service)
    root = Path(output_dir)
    index_path = root / "manifest.json"
    old_index: dict = {}
    if index_path.exists():
        try:
            old_index = json.loads(index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise CacheCorruptionError("dance image manifest is unreadable",
                                       code="bad-manifest") from error
    if not isinstance(old_index, dict):
        raise CacheCorruptionError("dance image manifest is not an object",
                                   code="bad-manifest")
    if old_index and old_index.get("schema_version") != CACHE_SCHEMA_VERSION:
        raise CacheCorruptionError("unsupported dance image manifest", code="bad-manifest")
    if old_index and old_index.get("identity") not in (None, identity.__dict__):
        raise CacheCorruptionError(
            "image cache belongs to a different backend identity",
            code="stale-cache",
        )
    old_index.setdefault("schema_version", CACHE_SCHEMA_VERSION)
    old_index.setdefault("identity", identity.__dict__)
    old_index.setdefault("candidates", {})
    old_index.setdefault("occurrences", {})
    if not isinstance(old_index["candidates"], dict) or not isinstance(old_index["occurrences"], dict):
        raise CacheCorruptionError("dance image manifest records are not objects",
                                   code="bad-manifest")
    forced_poses = {DanceMove(item) for item in regenerate_poses}
    forced_occurrences = {int(item) for item in regenerate_occurrences}
    candidates: dict[DanceMove, CandidateRecord] = {}
    candidate_data: dict[DanceMove, bytes] = {}
    for pose in dance_spec.poses:
        prompt = build_pose_prompt(pose)
        key = _digest(
            f"candidate|{identity.cache_id}|{NORMALIZATION_VERSION}|{PROMPT_VERSION}|"
            f"{canonical_slice_digest}|{prompt}"
        )
        entry = old_index["candidates"].get(pose.move.value)
        cached = _entry_path(root, entry, "candidates")
        raw_cached = _entry_path(
            root,
            entry,
            "raw/candidates",
            path_key="raw_path",
            digest_key="raw_sha256",
        )
        path, expected = cached if cached else (root / "candidates" / "missing.png", "")
        legacy_key = _digest(
            f"candidate|{identity.cache_id}|{NORMALIZATION_VERSION}|{PROMPT_VERSION}|"
            f"{LEGACY_FULL_SPEC_DIGEST}|{prompt}"
        )
        current_key = isinstance(entry, dict) and entry.get("cache_key") == key
        legacy_key_matches = isinstance(entry, dict) and entry.get("cache_key") == legacy_key
        usable = current_key or legacy_key_matches
        normalized = None
        raw_path: Path | None = None
        raw_digest = ""
        if pose.move not in forced_poses and usable and cached is not None:
            if raw_cached is None:
                raise CacheCorruptionError(
                    "cache manifest is missing raw candidate provenance",
                    code="bad-manifest",
                )
            raw_path, raw_digest = raw_cached
            _raw_cached(raw_path, raw_digest)
            normalized = _cached(path, expected)
        if normalized is None:
            if require_cached_candidates:
                raise CacheCorruptionError(
                    f"approved canonical cache is unusable for {pose.move.value}",
                    code="stale-canonical-cache",
                )
            source = service.generate_image(prompt, size=CANONICAL_SIZE)
            raw_digest = hashlib.sha256(source).hexdigest()
            raw_path = root / "raw" / "candidates" / (raw_digest + ".png")
            _atomic_bytes(raw_path, source)
            normalized = normalize_png(source)
            digest = hashlib.sha256(normalized).hexdigest()
            path = root / "candidates" / (digest + ".png")
            _atomic_bytes(path, normalized)
        digest = hashlib.sha256(normalized).hexdigest()
        candidates[pose.move] = CandidateRecord(pose.move, prompt, key, path, digest, digest)
        candidate_data[pose.move] = normalized
        old_index["candidates"][pose.move.value] = {
            "path": path.name,
            "sha256": digest,
            "cache_key": entry["cache_key"] if legacy_key_matches else key,
            "raw_path": raw_path.name,
            "raw_sha256": raw_digest,
        }
        _atomic_json(index_path, old_index)
    occurrences: list[OccurrenceRecord] = []
    occurrence_data: dict[int, bytes] = {}
    for item in dance_spec.occurrences if include_occurrences else ():
        reference = candidates[item.move]
        prompt = build_occurrence_prompt(dance_spec, item)
        prompt_sha256 = _digest(prompt)
        spec_slice_sha256 = occurrence_spec_slice_digest(dance_spec, item)
        contract = occurrence_rendering_contract(dance_spec, item)
        contract_version = contract.version if contract else BASE_OCCURRENCE_CONTRACT_VERSION
        key = _digest(
            f"occurrence|{identity.cache_id}|{NORMALIZATION_VERSION}|"
            f"{OCCURRENCE_PROMPT_VERSION}|{contract_version}|{spec_slice_sha256}|"
            f"{item.occurrence}|{reference.sha256}|{prompt_sha256}"
        )
        entry = old_index["occurrences"].get(str(item.occurrence))
        cached = _entry_path(root, entry, "occurrences")
        raw_cached = _entry_path(
            root,
            entry,
            "raw/occurrences",
            path_key="raw_path",
            digest_key="raw_sha256",
        )
        path, expected = cached if cached else (root / "occurrences" / "missing.png", "")
        legacy_key = _digest(
            f"occurrence|{identity.cache_id}|{NORMALIZATION_VERSION}|{PROMPT_VERSION}|"
            f"{LEGACY_FULL_SPEC_DIGEST}|{item.occurrence}|{reference.sha256}|{prompt}"
        )
        current_key = (
            isinstance(entry, dict)
            and entry.get("cache_key") == key
            and entry.get("prompt_sha256") == prompt_sha256
            and entry.get("spec_slice_sha256") == spec_slice_sha256
            and entry.get("contract_version") == contract_version
            and entry.get("backend_cache_id") == identity.cache_id
        )
        legacy_key_matches = (
            isinstance(entry, dict) and entry.get("cache_key") == legacy_key
        )
        usable = (
            (current_key or legacy_key_matches)
            and isinstance(entry, dict)
            and entry.get("reference_sha256") == reference.sha256
        )
        normalized = None
        raw_path: Path | None = None
        raw_digest = ""
        if item.occurrence not in forced_occurrences and usable and cached is not None:
            if raw_cached is None:
                raise CacheCorruptionError(
                    "cache manifest is missing raw occurrence provenance",
                    code="bad-manifest",
                )
            raw_path, raw_digest = raw_cached
            _raw_cached(raw_path, raw_digest)
            normalized = _cached(path, expected)
        if normalized is None:
            # This is the one and only reference allowed for this occurrence.
            source = service.edit_image(candidate_data[item.move], prompt, size=CANONICAL_SIZE)
            raw_digest = hashlib.sha256(source).hexdigest()
            raw_path = root / "raw" / "occurrences" / (raw_digest + ".png")
            _atomic_bytes(raw_path, source)
            normalized = normalize_png(source)
            digest = hashlib.sha256(normalized).hexdigest()
            path = root / "occurrences" / (digest + ".png")
            _atomic_bytes(path, normalized)
        digest = hashlib.sha256(normalized).hexdigest()
        record = OccurrenceRecord(item.occurrence, item.move, item.metadata.profile_ids,
                                  prompt, reference.sha256, key, path, digest)
        occurrences.append(record)
        occurrence_data[item.occurrence] = normalized
        old_index["occurrences"][str(item.occurrence)] = {
            "path": path.name,
            "sha256": digest,
            "cache_key": entry["cache_key"] if legacy_key_matches else key,
            "reference_sha256": reference.sha256,
            "raw_path": raw_path.name,
            "raw_sha256": raw_digest,
            "prompt_sha256": prompt_sha256,
            "spec_slice_sha256": spec_slice_sha256,
            "contract_version": contract_version,
            "backend_cache_id": identity.cache_id,
        }
        _atomic_json(index_path, old_index)
    canonical = tuple(candidates[pose.move] for pose in dance_spec.poses)
    return DanceImageSet(
        canonical, tuple(occurrences),
        canonical_contact_sheet_bytes({item.move.value: candidate_data[item.move]
                                       for item in canonical}),
        occurrence_contact_sheet_bytes(
            occurrence_data,
            labels={
                item.occurrence: occurrence_review_label(item)
                for item in dance_spec.occurrences
            },
        ) if occurrence_data else b"",
    )
def regenerate_pose(output_dir: str | Path, move: DanceMove | str,
                    backend: DanceImageBackend | None = None) -> DanceImageSet:
    return generate_dance_images(output_dir, backend, regenerate_poses=(DanceMove(move),))
def regenerate_occurrence(output_dir: str | Path, occurrence: int,
                          backend: DanceImageBackend | None = None) -> DanceImageSet:
    return generate_dance_images(output_dir, backend, regenerate_occurrences=(occurrence,))
ensure_dance_images = generate_dance_images
generate_images = generate_dance_images
make_contact_sheet = canonical_contact_sheet_bytes
FixtureImageBackend = FixtureDanceBackend
CanonicalCandidate = CandidateRecord
OccurrenceImage = OccurrenceRecord
ImageSet = DanceImageSet
