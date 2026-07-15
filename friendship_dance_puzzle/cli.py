"""Explicit, gated, offline-first Friendship Dance publication pipeline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Iterable

from .approvals import (
    ApprovalError,
    ApprovalStage,
    UpstreamRelease,
    create_approval,
    load_approval,
    save_approval,
    verify_approval,
)
from .artifact_io import (
    ArtifactError,
    atomic_write_bytes,
    canonical_json,
    sha256_bytes,
    sha256_json,
)
from .geometry import (
    generate_geometry,
    geometry_from_dict,
    serialize_geometry,
)
from .geometry_validation import validate_geometry
from .images import generate_dance_images
from .image_backend import FixtureDanceBackend, LazyAzureImageBackend
from .manifests import (
    AssetManifest,
    AssetRecord,
    AssetRole,
    load_manifest,
    make_asset_manifest,
    save_manifest,
    verify_manifest_assets,
)
from .poster import (
    OccurrenceAsset,
    compose_poster,
    render_preview_png,
    render_poster_svg,
    serialize_poster,
)
from .render_pdf import build_pdf
from .render_preview import make_overlay_review
from .spec import DanceMove, build_spec, validate_spec
from .verify import verify_package

DEFAULT_OUTPUT = Path("output/friendship-dance-puzzle")
NORMALIZER = "friendship-dance-mode1-v1"


class PipelineError(ValueError):
    """A missing, stale, or otherwise invalid pipeline stage."""


def _write_once(path: Path, data: bytes) -> None:
    if path.exists():
        if path.read_bytes() != data:
            raise PipelineError(f"artifact is stale or tampered: {path}")
        return
    atomic_write_bytes(path, data, replace=False)


def _write_explicit(path: Path, data: bytes) -> None:
    """Replace only when the caller supplied an explicit regeneration selector."""
    atomic_write_bytes(path, data, replace=True)


def _root(args: argparse.Namespace) -> Path:
    return args.output_dir.expanduser()


def _manifest(root: Path, name: str, count: int | None = None) -> AssetManifest:
    path = root / name
    if not path.is_file():
        raise PipelineError(f"missing upstream stage: {path}")
    result = load_manifest(path)
    verify_manifest_assets(result, root)
    if count is not None and len(result.assets) != count:
        raise PipelineError(f"incomplete stage {name}: expected {count} assets")
    return result


def _release(manifest: AssetManifest) -> UpstreamRelease:
    return UpstreamRelease(manifest.release_id, sha256_json(manifest.as_dict()))


def _check_approval(
    root: Path, name: str, manifest: AssetManifest, version: str,
    stage: ApprovalStage, upstream: Iterable[UpstreamRelease] = (),
) -> None:
    path = root / name
    if not path.is_file():
        raise PipelineError(f"missing approval: {path}")
    approval = load_approval(path)
    if approval.stage is not stage:
        raise PipelineError(f"approval has the wrong stage: {path}")
    verify_approval(approval, manifest.as_dict(), manifest.assets, upstream,
                    artifact_version=version)


def _image_backend(args: argparse.Namespace) -> Any:
    return LazyAzureImageBackend(deployment=args.deployment) if args.online else FixtureDanceBackend()


def _cache_is_sound(
    root: Path, allow_moves: Iterable[str] = (), allow_occurrences: Iterable[int] = ()
) -> None:
    index = root / "images" / "manifest.json"
    if not index.exists():
        return
    try:
        data = json.loads(index.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise PipelineError("image cache manifest is not an object")
        for group in ("candidates", "occurrences"):
            if not isinstance(data.get(group, {}), dict):
                raise PipelineError(f"image cache manifest {group} records are not an object")
        allowed_moves = set(allow_moves)
        allowed_occurrences = {str(item) for item in allow_occurrences}
        for group in ("candidates", "occurrences"):
            for key, entry in data.get(group, {}).items():
                if ((group == "candidates" and key in allowed_moves) or
                        (group == "occurrences" and key in allowed_occurrences)):
                    continue
                if not isinstance(entry, dict):
                    raise PipelineError("image cache manifest record is invalid")
                path = root / "images" / group / str(entry["path"])
                if not path.is_file() or sha256_bytes(path.read_bytes()) != entry["sha256"]:
                    raise PipelineError(f"image cache asset is missing or tampered: {path}")
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise PipelineError("image cache manifest is malformed") from error


def _image_manifests(root: Path, image_set: Any, online: bool) -> tuple[AssetManifest, AssetManifest]:
    candidates = tuple(image_set.candidates)
    occurrences = tuple(image_set.occurrences)
    canonical = make_asset_manifest(
        "canonicals-v1",
        tuple(AssetRecord(item.move.value, AssetRole.POSE_REFERENCE,
                          str(item.path.relative_to(root)).replace("\\", "/"),
                          item.sha256, "image/png") for item in candidates),
        model="azure" if online else "fixture",
        api_version="azure" if online else "offline",
        normalizer_version=NORMALIZER,
    )
    occurrence = make_asset_manifest(
        "occurrences-v1",
        tuple(AssetRecord(f"occurrence-{item.occurrence:02d}", AssetRole.CHILD_REFERENCE,
                          str(item.path.relative_to(root)).replace("\\", "/"),
                          item.sha256, "image/png") for item in occurrences),
        model=canonical.model, api_version=canonical.api_version,
        normalizer_version=NORMALIZER,
    )
    return canonical, occurrence


def _generate_images(args: argparse.Namespace) -> int:
    root = _root(args)
    move = getattr(args, "move", None)
    occurrence_number = getattr(args, "occurrence", None)
    moves = (move,) if move else ()
    occurrences = (occurrence_number,) if occurrence_number else ()
    _cache_is_sound(root, moves, occurrences)
    if move:
        try:
            DanceMove(move)
        except ValueError as error:
            raise PipelineError(f"unknown move: {move}") from error
    if occurrence_number is not None and not 1 <= occurrence_number <= 15:
        raise PipelineError("occurrence must be between 1 and 15")
    result = generate_dance_images(
        root / "images", _image_backend(args),
        regenerate_poses=moves, regenerate_occurrences=occurrences)
    canonical, occurrence = _image_manifests(root, result, args.online)
    writer = _write_explicit if moves or occurrences else _write_once
    writer(root / "canonical-sheet.png", result.canonical_contact_sheet)
    writer(root / "occurrence-sheet.png", result.occurrence_contact_sheet)
    _write_manifest(root, "canonical-manifest.json", canonical, replace=bool(moves or occurrences))
    _write_manifest(root, "occurrence-manifest.json", occurrence, replace=bool(moves or occurrences))
    print(f"Image assets ready: {len(result.candidates)} canonicals, {len(result.occurrences)} occurrences")
    return 0


def _write_manifest(root: Path, name: str, manifest: AssetManifest, *, replace: bool = False) -> None:
    target = root / name
    serialized = canonical_json(manifest.as_dict())
    if target.exists() and not replace and target.read_text(encoding="utf-8") != serialized:
        raise PipelineError(f"manifest is stale or tampered: {target}")
    if replace or not target.exists():
        save_manifest(target, manifest)


def _approve(args: argparse.Namespace, stage: ApprovalStage) -> int:
    root = _root(args)
    canonical = _manifest(root, "canonical-manifest.json", 9)
    if not (root / "canonical-sheet.png").is_file():
        raise PipelineError("missing canonical-sheet.png")
    if stage is ApprovalStage.CANONICALS:
        manifest, version, upstream = canonical, "canonicals-v1", ()
        name = "canonical-approval.json"
    else:
        occurrence = _manifest(root, "occurrence-manifest.json", 15)
        if stage is ApprovalStage.OCCURRENCES:
            _check_approval(root, "canonical-approval.json", canonical, "canonicals-v1",
                            ApprovalStage.CANONICALS)
            if not (root / "occurrence-sheet.png").is_file():
                raise PipelineError("missing occurrence-sheet.png")
            manifest, version, upstream = occurrence, "occurrences-v1", (_release(canonical),)
            name = "occurrence-approval.json"
        elif stage is ApprovalStage.POSTER:
            manifest = _manifest(root, "poster-manifest.json", 3)
            _check_approval(root, "occurrence-approval.json", occurrence, "occurrences-v1",
                            ApprovalStage.OCCURRENCES, (_release(canonical),))
            version, upstream, name = "poster-v1", (_release(occurrence),), "poster-approval.json"
        else:
            manifest = _manifest(root, "overlay-manifest.json", 6)
            geometry = _manifest(root, "geometry-manifest.json", 1)
            poster = _manifest(root, "poster-manifest.json", 3)
            _check_approval(root, "poster-approval.json", poster, "poster-v1",
                            ApprovalStage.POSTER, (_release(occurrence),))
            version, upstream, name = "overlay-v1", (_release(geometry), _release(poster)), "overlay-approval.json"
    target = root / name
    if target.exists():
        existing = load_approval(target)
        if existing.stage is not stage:
            raise PipelineError(f"approval has the wrong stage: {target}")
        verify_approval(
            existing,
            manifest.as_dict(),
            manifest.assets,
            upstream,
            artifact_version=version,
        )
        print(f"Approved {stage.value}")
        return 0
    approval = create_approval(
        manifest.as_dict(), manifest.assets, upstream, artifact_version=version,
        reviewer=args.reviewer, model=manifest.model, api_version=manifest.api_version,
        normalizer_version=manifest.normalizer_version, stage=stage)
    save_approval(target, approval)
    print(f"Approved {stage.value}")
    return 0


def _geometry(args: argparse.Namespace) -> int:
    root = _root(args)
    occurrence = _manifest(root, "occurrence-manifest.json", 15)
    canonical = _manifest(root, "canonical-manifest.json", 9)
    _check_approval(root, "occurrence-approval.json", occurrence, "occurrences-v1",
                    ApprovalStage.OCCURRENCES, (_release(canonical),))
    geometry = generate_geometry()
    report = validate_geometry(geometry, strict=True)
    del report
    _write_once(root / "geometry.json", (serialize_geometry(geometry) + "\n").encode())
    manifest = make_asset_manifest(
        "geometry-v1",
        (AssetRecord("geometry", AssetRole.OTHER, "geometry.json",
                     sha256_bytes((serialize_geometry(geometry) + "\n").encode()),
                     "application/json"),),
        model="geometry", api_version="offline", normalizer_version="geometry-v1")
    _write_manifest(root, "geometry-manifest.json", manifest)
    print("Geometry ready")
    return 0


def _load_geometry(root: Path) -> Any:
    path = root / "geometry.json"
    if not path.is_file():
        raise PipelineError(f"missing upstream stage: {path}")
    try:
        geometry = geometry_from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise PipelineError(f"geometry artifact is invalid: {path}") from error
    validate_geometry(geometry, strict=True)
    return geometry


def _poster(args: argparse.Namespace) -> int:
    root = _root(args)
    geometry = _manifest(root, "geometry-manifest.json", 1)
    occurrence = _manifest(root, "occurrence-manifest.json", 15)
    canonical = _manifest(root, "canonical-manifest.json", 9)
    _check_approval(root, "occurrence-approval.json", occurrence, "occurrences-v1",
                    ApprovalStage.OCCURRENCES, (_release(canonical),))
    spec = build_spec()
    occurrence_assets: dict[int, AssetRecord] = {}
    for item in occurrence.assets:
        prefix, _, suffix = item.asset_id.rpartition("-")
        if prefix != "occurrence" or not suffix.isdigit():
            raise PipelineError(f"invalid occurrence asset identifier: {item.asset_id}")
        number = int(suffix)
        if number in occurrence_assets or not 1 <= number <= 15:
            raise PipelineError(f"duplicate or out-of-range occurrence asset: {item.asset_id}")
        occurrence_assets[number] = item
    if set(occurrence_assets) != set(range(1, 16)):
        raise PipelineError("occurrence manifest does not cover every occurrence")
    assets = tuple(
        OccurrenceAsset(index, occurrence_assets[index].asset_id,
                        (root / occurrence_assets[index].path).read_bytes(), True,
                        spec.occurrences[index - 1].metadata.orientation.value,
                        spec.occurrences[index - 1].metadata.profile_ids[0])
        for index in range(1, 16)
    )
    poster = compose_poster(assets, spec=spec)
    _write_once(root / "poster.json", (serialize_poster(poster) + "\n").encode())
    _write_once(root / "poster.svg", render_poster_svg(poster).encode())
    _write_once(root / "poster.png", render_preview_png(poster))
    files = ("poster.json", "poster.svg", "poster.png")
    manifest = make_asset_manifest(
        "poster-v1", tuple(AssetRecord(name, AssetRole.POSTER, name,
                                       sha256_bytes((root / name).read_bytes()),
                                       "image/png" if name.endswith(".png") else "application/json")
                           for name in files),
        model="poster", api_version="offline", normalizer_version="poster-v1")
    _write_manifest(root, "poster-manifest.json", manifest)
    print("Poster ready")
    return 0


def _overlay(args: argparse.Namespace) -> int:
    root = _root(args)
    poster_manifest = _manifest(root, "poster-manifest.json", 3)
    geometry = _manifest(root, "geometry-manifest.json", 1)
    occurrence = _manifest(root, "occurrence-manifest.json", 15)
    _check_approval(root, "poster-approval.json", poster_manifest, "poster-v1",
                    ApprovalStage.POSTER, (_release(occurrence),))
    review = make_overlay_review(root / "poster.png", geometry=_load_geometry(root))
    for name, content in review.files().items():
        _write_once(root / name, content)
    manifest = make_asset_manifest(
        "overlay-v1", tuple(AssetRecord(name, AssetRole.OTHER, name,
                                        sha256_bytes((root / name).read_bytes()),
                                        "image/png" if name.endswith(".png") else "text/plain")
                            for name in review.files()),
        model="overlay", api_version="offline", normalizer_version="overlay-v1")
    _write_manifest(root, "overlay-manifest.json", manifest)
    print("Overlay review ready")
    return 0


def _pdf(args: argparse.Namespace) -> int:
    root = _root(args)
    overlay = _manifest(root, "overlay-manifest.json", 6)
    poster = _manifest(root, "poster-manifest.json", 3)
    geometry = _manifest(root, "geometry-manifest.json", 1)
    _check_approval(root, "overlay-approval.json", overlay, "overlay-v1",
                    ApprovalStage.OVERLAY, (_release(geometry), _release(poster)))
    review = _review(root)
    _write_once(root / "friendship-dance.pdf", build_pdf(review))
    print("PDF ready")
    return 0


def _review(root: Path) -> Any:
    review = make_overlay_review(root / "poster.png", geometry=_load_geometry(root))
    for name, content in review.files().items():
        path = root / name
        if not path.is_file() or path.read_bytes() != content:
            raise PipelineError(f"approved overlay artifact is stale or tampered: {path}")
    return review


def _verify(args: argparse.Namespace) -> int:
    root = _root(args)
    canonical = _manifest(root, "canonical-manifest.json", 9)
    _check_approval(root, "canonical-approval.json", canonical, "canonicals-v1", ApprovalStage.CANONICALS)
    occurrence = _manifest(root, "occurrence-manifest.json", 15)
    _check_approval(root, "occurrence-approval.json", occurrence, "occurrences-v1",
                    ApprovalStage.OCCURRENCES, (_release(canonical),))
    poster = _manifest(root, "poster-manifest.json", 3)
    _check_approval(root, "poster-approval.json", poster, "poster-v1",
                    ApprovalStage.POSTER, (_release(occurrence),))
    geometry = _manifest(root, "geometry-manifest.json", 1)
    overlay = _manifest(root, "overlay-manifest.json", 6)
    _check_approval(root, "overlay-approval.json", overlay, "overlay-v1",
                    ApprovalStage.OVERLAY, (_release(geometry), _release(poster)))
    result = verify_package(root)
    if not result.ok:
        raise PipelineError("; ".join(result.errors))
    validate_spec(build_spec())
    print("Friendship Dance pipeline is valid")
    return 0


def _status(args: argparse.Namespace) -> int:
    root = _root(args)
    for name in ("canonicals", "occurrences", "geometry", "poster", "overlay", "pdf"):
        marker = {
            "canonicals": "canonical-approval.json", "occurrences": "occurrence-approval.json",
            "geometry": "geometry-manifest.json", "poster": "poster-approval.json",
            "overlay": "overlay-approval.json", "pdf": "friendship-dance.pdf",
        }[name]
        print(f"{name}: {'ready' if (root / marker).exists() else 'missing'}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="friendship-dance-puzzle")
    commands = parser.add_subparsers(dest="command", required=True)

    def common(command: argparse.ArgumentParser, generation: bool = False) -> None:
        command.add_argument("--output-dir", "--output", type=Path, default=DEFAULT_OUTPUT)
        command.add_argument("--reviewer", default="cli-reviewer")
        if generation:
            mode = command.add_mutually_exclusive_group()
            mode.add_argument("--offline", action="store_true", help="Use fixtures (default).")
            mode.add_argument("--online", action="store_true", help="Use Azure on cache misses.")
            command.add_argument("--deployment")

    handlers = {
        "status": _status, "make-canonical-sheet": lambda a: _existing_sheet(a, "canonical"),
        "make-occurrence-sheet": lambda a: _existing_sheet(a, "occurrence"),
        "approve-canonicals": lambda a: _approve(a, ApprovalStage.CANONICALS),
        "approve-occurrences": lambda a: _approve(a, ApprovalStage.OCCURRENCES),
        "approve-poster": lambda a: _approve(a, ApprovalStage.POSTER),
        "make-overlay-review": _overlay, "approve-overlay": lambda a: _approve(a, ApprovalStage.OVERLAY),
        "build-pdf": _pdf, "verify": _verify, "generate-geometry": _geometry,
        "compose-poster": _poster,
    }
    for name, handler in handlers.items():
        command = commands.add_parser(name)
        common(command)
        command.set_defaults(handler=handler)
    canonical = commands.add_parser("generate-canonicals")
    common(canonical, True)
    canonical.add_argument("--move")
    canonical.set_defaults(handler=_generate_images)
    occurrences = commands.add_parser("generate-occurrences")
    common(occurrences, True)
    occurrences.add_argument("--occurrence", type=int)
    occurrences.set_defaults(handler=_generate_images)
    return parser


def _existing_sheet(args: argparse.Namespace, kind: str) -> int:
    root = _root(args)
    name = "canonical-sheet.png" if kind == "canonical" else "occurrence-sheet.png"
    manifest = _manifest(
        root, "canonical-manifest.json" if kind == "canonical" else "occurrence-manifest.json",
        9 if kind == "canonical" else 15)
    from .images import canonical_contact_sheet_bytes, occurrence_contact_sheet_bytes
    if kind == "canonical":
        data = canonical_contact_sheet_bytes({
            item.asset_id: (root / item.path).read_bytes() for item in manifest.assets})
    else:
        data = occurrence_contact_sheet_bytes({
            index: (root / item.path).read_bytes() for index, item in enumerate(manifest.assets, 1)})
    _write_once(root / name, data)
    print(f"Sheet ready: {root / name}")
    return 0


def main(argv: Iterable[str] | None = None) -> int:
    args = _parser().parse_args(list(argv) if argv is not None else None)
    args.online = getattr(args, "online", False)
    try:
        return args.handler(args)
    except (ArtifactError, ApprovalError, OSError, RuntimeError, TypeError, ValueError) as error:
        print(f"friendship-dance-puzzle: error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
