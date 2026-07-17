"""Explicit, gated, offline-first Friendship Dance publication pipeline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Iterable

from .approvals import (
    ApprovalError,
    ApprovalStaleError,
    ApprovalStage,
    SelectedAsset,
    UpstreamRelease,
    artifact_digest,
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
from .geometry_validation import wrong_fit_report
from .images import (
    canonical_contact_sheet_bytes,
    generate_dance_images,
    occurrence_contact_sheet_bytes,
    occurrence_review_label,
)
from .image_backend import BackendIdentity, FixtureDanceBackend, LazyAzureImageBackend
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
    deserialize_poster,
    render_preview_png,
    render_poster_svg,
    serialize_poster,
)
from .render_pdf import build_pdf
from .render_preview import (
    OverlayReview,
    _geometry_records,
    _poster as _load_poster_image,
    make_overlay_review,
)
from .spec import DanceMove, build_spec, validate_spec
from .content_validation import validate_content
from .stage_release import publish_stage, verify_stage
from .verify import verify_package
from .manual_h_2_1_approval import (
    formalize_manual_h_2_1_candidate,
    manual_override_record,
)

DEFAULT_OUTPUT = Path("output/friendship-dance-puzzle")
NORMALIZER = "friendship-dance-mode1-v1"
SPEC = build_spec()
CANONICAL_COUNT = len(SPEC.poses)
OCCURRENCE_COUNT = len(SPEC.occurrences)
POSTER_ASSET_COUNT = 3
OVERLAY_ASSET_COUNT = 6
GEOMETRY_ASSET_COUNT = 1
PDF_ASSET_COUNT = 1
STAGE_BY_MANIFEST = {
    "canonical-manifest.json": ("canonicals", ("canonical-sheet.png",)),
    "occurrence-manifest.json": ("occurrences", ("occurrence-sheet.png",)),
    "geometry-manifest.json": ("geometry", ()),
    "poster-manifest.json": ("poster", ()),
    "overlay-manifest.json": ("overlay", ()),
    "pdf-manifest.json": ("pdf", ()),
}
APPROVAL_MANIFEST_NAME = {
    ApprovalStage.CANONICALS: "canonical-manifest.json",
    ApprovalStage.OCCURRENCES: "occurrence-manifest.json",
    ApprovalStage.POSTER: "poster-manifest.json",
    ApprovalStage.OVERLAY: "overlay-manifest.json",
}


class PipelineError(ValueError):
    """A missing, stale, or otherwise invalid pipeline stage."""


def _media_type(name: str) -> str:
    suffix = Path(name).suffix.lower()
    return {
        ".csv": "text/csv",
        ".json": "application/json",
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".svg": "image/svg+xml",
    }.get(suffix, "application/octet-stream")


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
    stage, extras = STAGE_BY_MANIFEST[name]
    verify_stage(root, stage, name, result, extra_paths=extras)
    return result


def _release(root: Path, manifest_name: str, manifest: AssetManifest) -> UpstreamRelease:
    stage, extras = STAGE_BY_MANIFEST[manifest_name]
    return verify_stage(root, stage, manifest_name, manifest, extra_paths=extras)


def _occurrence_records(manifest: AssetManifest) -> dict[int, AssetRecord]:
    records: dict[int, AssetRecord] = {}
    for item in manifest.assets:
        prefix, _, suffix = item.asset_id.rpartition("-")
        if prefix != "occurrence" or not suffix.isdigit():
            raise PipelineError(f"invalid occurrence asset identifier: {item.asset_id}")
        number = int(suffix)
        if number in records or not 1 <= number <= OCCURRENCE_COUNT:
            raise PipelineError(
                f"duplicate or out-of-range occurrence asset: {item.asset_id}"
            )
        records[number] = item
    if set(records) != set(range(1, OCCURRENCE_COUNT + 1)):
        raise PipelineError("occurrence manifest does not cover every occurrence")
    return records


def _occurrence_labels() -> dict[int, str]:
    return {
        occurrence.occurrence: occurrence_review_label(occurrence)
        for occurrence in SPEC.occurrences
    }


def _review_sheet(root: Path, stage: ApprovalStage, manifest: AssetManifest) -> bytes | None:
    if stage is ApprovalStage.CANONICALS:
        expected = canonical_contact_sheet_bytes({
            item.asset_id: (root / item.path).read_bytes() for item in manifest.assets
        })
        path = root / "canonical-sheet.png"
    elif stage is ApprovalStage.OCCURRENCES:
        expected = occurrence_contact_sheet_bytes({
            number: (root / item.path).read_bytes()
            for number, item in _occurrence_records(manifest).items()
        }, labels=_occurrence_labels())
        path = root / "occurrence-sheet.png"
    else:
        return None
    if not path.is_file() or path.read_bytes() != expected:
        raise PipelineError(f"review sheet is stale or does not represent its manifest: {path}")
    return expected


def _approval_artifact(
    root: Path, manifest_name: str, manifest: AssetManifest, stage: ApprovalStage
) -> dict[str, Any]:
    release = _release(root, manifest_name, manifest)
    sheet = _review_sheet(root, stage, manifest)
    return {
        "manifest": manifest.as_dict(),
        "published_release": {
            "release_id": release.release_id,
            "release_digest": release.release_digest,
        },
        "review_sheet_sha256": sha256_bytes(sheet) if sheet is not None else None,
    }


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
    verify_approval(
        approval,
        _approval_artifact(
            root, APPROVAL_MANIFEST_NAME[stage], manifest, stage
        ),
        manifest.assets, upstream,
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


def _canonical_manifest(
    root: Path, image_set: Any, identity: BackendIdentity
) -> AssetManifest:
    candidates = tuple(image_set.candidates)
    return make_asset_manifest(
        "canonicals-v1",
        tuple(AssetRecord(item.move.value, AssetRole.POSE_REFERENCE,
                          str(item.path.relative_to(root)).replace("\\", "/"),
                          item.sha256, "image/png") for item in candidates),
        model=f"{identity.provider}:{identity.model or identity.deployment}",
        api_version=identity.api_version,
        normalizer_version=NORMALIZER,
    )


def _occurrence_manifest(
    root: Path, image_set: Any, identity: BackendIdentity
) -> AssetManifest:
    occurrences = tuple(image_set.occurrences)
    return make_asset_manifest(
        "occurrences-v1",
        tuple(AssetRecord(f"occurrence-{item.occurrence:02d}", AssetRole.CHILD_REFERENCE,
                          str(item.path.relative_to(root)).replace("\\", "/"),
                          item.sha256, "image/png") for item in occurrences),
        model=f"{identity.provider}:{identity.model or identity.deployment}",
        api_version=identity.edits_api_version or identity.api_version,
        normalizer_version=NORMALIZER,
    )


def _generate_images(args: argparse.Namespace) -> int:
    root = _root(args)
    move = getattr(args, "move", None)
    occurrence_number = getattr(args, "occurrence", None)
    moves = (move,) if move else ()
    occurrences = (occurrence_number,) if occurrence_number else ()
    if move:
        try:
            DanceMove(move)
        except ValueError as error:
            raise PipelineError(f"unknown move: {move}") from error
    if occurrence_number is not None and not 1 <= occurrence_number <= OCCURRENCE_COUNT:
        raise PipelineError(
            f"occurrence must be between 1 and {OCCURRENCE_COUNT}"
        )
    backend = _image_backend(args)
    identity = backend.identity
    if args.image_stage == "canonicals":
        _cache_is_sound(root, moves, ())
        result = generate_dance_images(
            root / "images",
            backend,
            regenerate_poses=moves,
            include_occurrences=False,
        )
        manifest = _canonical_manifest(root, result, identity)
        writer = _write_explicit if moves else _write_once
        writer(root / "canonical-sheet.png", result.canonical_contact_sheet)
        _write_manifest(
            root, "canonical-manifest.json", manifest, replace=bool(moves)
        )
        publish_stage(
            root,
            "canonicals",
            "canonical-manifest.json",
            manifest,
            extra_paths=("canonical-sheet.png",),
        )
        print(f"Canonical assets ready: {len(result.candidates)}")
        return 0

    _cache_is_sound(root, (), occurrences)
    canonical = _manifest(
        root, "canonical-manifest.json", CANONICAL_COUNT
    )
    _check_approval(
        root,
        "canonical-approval.json",
        canonical,
        "canonicals-v1",
        ApprovalStage.CANONICALS,
    )
    result = generate_dance_images(
        root / "images",
        backend,
        regenerate_occurrences=occurrences,
        require_cached_candidates=True,
    )
    generated_canonical = _canonical_manifest(root, result, identity)
    if generated_canonical.as_dict() != canonical.as_dict():
        raise PipelineError("Gate 2 candidate references differ from approved Gate 1")
    manifest = _occurrence_manifest(root, result, identity)
    writer = _write_explicit if occurrences else _write_once
    writer(root / "occurrence-sheet.png", result.occurrence_contact_sheet)
    _write_manifest(
        root, "occurrence-manifest.json", manifest, replace=bool(occurrences)
    )
    publish_stage(
        root,
        "occurrences",
        "occurrence-manifest.json",
        manifest,
        extra_paths=("occurrence-sheet.png",),
    )
    print(f"Occurrence assets ready: {len(result.occurrences)}")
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
    if not isinstance(args.reviewer, str) or not args.reviewer.strip():
        raise PipelineError("approval requires an explicit non-empty --reviewer")
    canonical = _manifest(root, "canonical-manifest.json", CANONICAL_COUNT)
    if stage is ApprovalStage.CANONICALS:
        manifest, version, upstream = canonical, "canonicals-v1", ()
        name = "canonical-approval.json"
    else:
        occurrence = _manifest(
            root, "occurrence-manifest.json", OCCURRENCE_COUNT
        )
        if stage is ApprovalStage.OCCURRENCES:
            _check_approval(root, "canonical-approval.json", canonical, "canonicals-v1",
                            ApprovalStage.CANONICALS)
            manifest, version, upstream = occurrence, "occurrences-v1", (
                _release(root, "canonical-manifest.json", canonical),
            )
            name = "occurrence-approval.json"
        elif stage is ApprovalStage.POSTER:
            manifest = _manifest(
                root, "poster-manifest.json", POSTER_ASSET_COUNT
            )
            _check_approval(root, "occurrence-approval.json", occurrence, "occurrences-v1",
                            ApprovalStage.OCCURRENCES, (
                                _release(root, "canonical-manifest.json", canonical),
                            ))
            geometry = _manifest(root, "geometry-manifest.json", GEOMETRY_ASSET_COUNT)
            version, upstream, name = "poster-v3", (
                _release(root, "occurrence-manifest.json", occurrence),
                _release(root, "geometry-manifest.json", geometry),
            ), "poster-approval.json"
        else:
            manifest = _manifest(
                root, "overlay-manifest.json", OVERLAY_ASSET_COUNT
            )
            geometry = _manifest(
                root, "geometry-manifest.json", GEOMETRY_ASSET_COUNT
            )
            poster = _manifest(root, "poster-manifest.json", POSTER_ASSET_COUNT)
            _check_approval(root, "poster-approval.json", poster, "poster-v3",
                            ApprovalStage.POSTER, (
                                _release(root, "occurrence-manifest.json", occurrence),
                                _release(root, "geometry-manifest.json", geometry),
                            ))
            version, upstream, name = "overlay-v1", (
                _release(root, "geometry-manifest.json", geometry),
                _release(root, "poster-manifest.json", poster),
            ), "overlay-approval.json"
    target = root / name
    if target.exists():
        existing = load_approval(target)
        if existing.stage is not stage:
            raise PipelineError(f"approval has the wrong stage: {target}")
        artifact = _approval_artifact(
            root,
            APPROVAL_MANIFEST_NAME[stage],
            manifest,
            stage,
        )
        try:
            verify_approval(
                existing,
                artifact,
                manifest.assets,
                upstream,
                artifact_version=version,
            )
            print(f"Approved {stage.value}")
            return 0
        except ApprovalStaleError:
            reason = getattr(args, "reviewer_reason", None)
            if stage is not ApprovalStage.POSTER or not isinstance(reason, str) or not reason.strip():
                raise
            if existing.artifact_sha256 != artifact_digest(artifact):
                raise PipelineError("poster assets changed; a new human review is required")
            if existing.selected_assets != tuple(
                sorted((SelectedAsset.from_record(item) for item in manifest.assets),
                       key=lambda item: item.asset_id)
            ):
                raise PipelineError("poster selected assets changed; a new human review is required")
            reviewer = f"{args.reviewer.strip()} | geometry rebind: {reason.strip()}"
            approval = create_approval(
                artifact,
                manifest.assets,
                upstream,
                artifact_version=version,
                reviewer=reviewer,
                model=manifest.model,
                api_version=manifest.api_version,
                normalizer_version=manifest.normalizer_version,
                stage=stage,
            )
            save_approval(target, approval)
            print(f"Approved {stage.value}")
            return 0
    approval = create_approval(
        _approval_artifact(
            root,
            APPROVAL_MANIFEST_NAME[stage],
            manifest,
            stage,
        ),
        manifest.assets, upstream, artifact_version=version,
        reviewer=args.reviewer, model=manifest.model, api_version=manifest.api_version,
        normalizer_version=manifest.normalizer_version, stage=stage)
    save_approval(target, approval)
    print(f"Approved {stage.value}")
    return 0


def _geometry(args: argparse.Namespace) -> int:
    root = _root(args)
    occurrence = _manifest(
        root, "occurrence-manifest.json", OCCURRENCE_COUNT
    )
    canonical = _manifest(
        root, "canonical-manifest.json", CANONICAL_COUNT
    )
    _check_approval(root, "occurrence-approval.json", occurrence, "occurrences-v1",
                    ApprovalStage.OCCURRENCES, (
                        _release(root, "canonical-manifest.json", canonical),
                    ))
    geometry = generate_geometry()
    validate_geometry(geometry, strict=True)
    if wrong_fit_report(geometry).unsafe_nonmates:
        raise PipelineError("generated geometry has unsafe compatible nonmate edges")
    writer = _write_explicit if args.refresh else _write_once
    writer(root / "geometry.json", (serialize_geometry(geometry) + "\n").encode())
    manifest = make_asset_manifest(
        "geometry-v1",
        (AssetRecord("geometry", AssetRole.OTHER, "geometry.json",
                     sha256_bytes((serialize_geometry(geometry) + "\n").encode()),
                     "application/json"),),
        model="geometry", api_version="offline", normalizer_version="geometry-v1")
    _write_manifest(root, "geometry-manifest.json", manifest, replace=args.refresh)
    publish_stage(root, "geometry", "geometry-manifest.json", manifest)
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
    report_path = root / "geometry-report.json"
    if not report_path.is_file() or manual_override_record(
        json.loads(report_path.read_text(encoding="utf-8"))
    ) is None:
        validate_geometry(geometry, strict=True)
    return geometry


def _poster(args: argparse.Namespace) -> int:
    root = _root(args)
    _manifest(root, "geometry-manifest.json", GEOMETRY_ASSET_COUNT)
    occurrence = _manifest(
        root, "occurrence-manifest.json", OCCURRENCE_COUNT
    )
    canonical = _manifest(
        root, "canonical-manifest.json", CANONICAL_COUNT
    )
    _check_approval(root, "occurrence-approval.json", occurrence, "occurrences-v1",
                    ApprovalStage.OCCURRENCES, (
                        _release(root, "canonical-manifest.json", canonical),
                    ))
    spec = build_spec()
    occurrence_assets = _occurrence_records(occurrence)
    assets = tuple(
        OccurrenceAsset(index, occurrence_assets[index].asset_id,
                        (root / occurrence_assets[index].path).read_bytes(), True,
                        spec.occurrences[index - 1].metadata.orientation.value,
                        spec.occurrences[index - 1].metadata.profile_ids[0])
        for index in range(1, OCCURRENCE_COUNT + 1)
    )
    poster = compose_poster(assets, spec=spec)
    validate_content(poster, strict=True)
    writer = _write_explicit if args.refresh else _write_once
    writer(root / "poster.json", (serialize_poster(poster) + "\n").encode())
    writer(root / "poster.svg", render_poster_svg(poster).encode())
    writer(root / "poster.png", render_preview_png(poster))
    files = ("poster.json", "poster.svg", "poster.png")
    manifest = make_asset_manifest(
        "poster-v3", tuple(AssetRecord(name, AssetRole.POSTER, name,
                                       sha256_bytes((root / name).read_bytes()),
                                       _media_type(name))
                           for name in files),
        model="poster", api_version="offline", normalizer_version="poster-v3")
    _write_manifest(root, "poster-manifest.json", manifest, replace=args.refresh)
    publish_stage(root, "poster", "poster-manifest.json", manifest)
    print("Poster ready")
    return 0


def _overlay(args: argparse.Namespace) -> int:
    root = _root(args)
    poster_manifest = _manifest(
        root, "poster-manifest.json", POSTER_ASSET_COUNT
    )
    occurrence = _manifest(
        root, "occurrence-manifest.json", OCCURRENCE_COUNT
    )
    geometry = _manifest(
        root, "geometry-manifest.json", GEOMETRY_ASSET_COUNT
    )
    _check_approval(root, "poster-approval.json", poster_manifest, "poster-v3",
                    ApprovalStage.POSTER, (
                        _release(root, "occurrence-manifest.json", occurrence),
                        _release(root, "geometry-manifest.json", geometry),
                    ))
    composition = deserialize_poster(
        (root / "poster.json").read_text(encoding="utf-8")
    )
    validate_content(composition, strict=True)
    review = make_overlay_review(
        root / "poster.png",
        geometry=_load_geometry(root),
        semantic_masks=composition.masks,
    )
    for name, content in review.files().items():
        writer = _write_explicit if args.refresh else _write_once
        writer(root / name, content)
    manifest = make_asset_manifest(
        "overlay-v1", tuple(AssetRecord(name, AssetRole.OTHER, name,
                                        sha256_bytes((root / name).read_bytes()),
                                        _media_type(name))
                            for name in review.files()),
        model="overlay", api_version="offline", normalizer_version="overlay-v1")
    _write_manifest(root, "overlay-manifest.json", manifest, replace=args.refresh)
    publish_stage(root, "overlay", "overlay-manifest.json", manifest)
    print("Overlay review ready")
    return 0


def _pdf(args: argparse.Namespace) -> int:
    root = _root(args)
    overlay = _manifest(
        root, "overlay-manifest.json", OVERLAY_ASSET_COUNT
    )
    poster = _manifest(
        root, "poster-manifest.json", POSTER_ASSET_COUNT
    )
    geometry = _manifest(
        root, "geometry-manifest.json", GEOMETRY_ASSET_COUNT
    )
    _check_approval(root, "overlay-approval.json", overlay, "overlay-v1",
                    ApprovalStage.OVERLAY, (
                        _release(root, "geometry-manifest.json", geometry),
                        _release(root, "poster-manifest.json", poster),
                    ))
    review = _review(root)
    composition = deserialize_poster(
        (root / "poster.json").read_text(encoding="utf-8")
    )
    pdf = build_pdf(
        review,
        composition,
        approved_poster_png=(root / "poster.png").read_bytes(),
    )
    writer = _write_explicit if args.refresh else _write_once
    writer(root / "friendship-dance.pdf", pdf)
    manifest = make_asset_manifest(
        "pdf-v1",
        (
            AssetRecord(
                "friendship-dance-pdf",
                AssetRole.PDF,
                "friendship-dance.pdf",
                sha256_bytes(pdf),
                "application/pdf",
            ),
        ),
        model="reportlab",
        api_version="offline",
        normalizer_version="pdf-v1",
    )
    _write_manifest(root, "pdf-manifest.json", manifest, replace=args.refresh)
    publish_stage(root, "pdf", "pdf-manifest.json", manifest)
    print("PDF ready")
    return 0


def _review(root: Path) -> Any:
    report_path = root / "geometry-report.json"
    report_raw = report_path.read_bytes()
    report = json.loads(report_raw)
    if manual_override_record(report) is not None:
        poster = _load_poster_image(root / "poster.png")
        geometry = _load_geometry(root)
        return OverlayReview(
            poster,
            _geometry_records(geometry, poster),
            report["poster_digest"],
            report["geometry_digest"],
            (root / "overlay.png").read_bytes(),
            (root / "cut-paths.svg").read_text(encoding="utf-8"),
            (root / "content-heatmap.png").read_bytes(),
            (root / "content-heatmap.json").read_text(encoding="utf-8"),
            (root / "wrong-fit.csv").read_text(encoding="utf-8"),
            report_raw.decode("utf-8"),
        )
    composition = deserialize_poster(
        (root / "poster.json").read_text(encoding="utf-8")
    )
    review = make_overlay_review(
        root / "poster.png",
        geometry=_load_geometry(root),
        semantic_masks=composition.masks,
    )
    for name, content in review.files().items():
        path = root / name
        if not path.is_file() or path.read_bytes() != content:
            raise PipelineError(f"approved overlay artifact is stale or tampered: {path}")
    return review


def _formalize_manual_override(args: argparse.Namespace) -> int:
    formalize_manual_h_2_1_candidate(
        _root(args),
        args.candidate_dir,
        args.parent_overlay_dir,
        source_commit=args.source_commit,
    )
    print("Manual H:2:1 geometry and overlay releases ready")
    return 0


def _verify(args: argparse.Namespace) -> int:
    root = _root(args)
    canonical = _manifest(
        root, "canonical-manifest.json", CANONICAL_COUNT
    )
    _check_approval(root, "canonical-approval.json", canonical, "canonicals-v1", ApprovalStage.CANONICALS)
    occurrence = _manifest(
        root, "occurrence-manifest.json", OCCURRENCE_COUNT
    )
    _check_approval(root, "occurrence-approval.json", occurrence, "occurrences-v1",
                    ApprovalStage.OCCURRENCES, (
                        _release(root, "canonical-manifest.json", canonical),
                    ))
    geometry = _manifest(root, "geometry-manifest.json", GEOMETRY_ASSET_COUNT)
    poster = _manifest(
        root, "poster-manifest.json", POSTER_ASSET_COUNT
    )
    _check_approval(root, "poster-approval.json", poster, "poster-v3",
                    ApprovalStage.POSTER, (
                        _release(root, "occurrence-manifest.json", occurrence),
                        _release(root, "geometry-manifest.json", geometry),
                    ))
    geometry = _manifest(
        root, "geometry-manifest.json", GEOMETRY_ASSET_COUNT
    )
    overlay = _manifest(
        root, "overlay-manifest.json", OVERLAY_ASSET_COUNT
    )
    _check_approval(root, "overlay-approval.json", overlay, "overlay-v1",
                    ApprovalStage.OVERLAY, (
                        _release(root, "geometry-manifest.json", geometry),
                        _release(root, "poster-manifest.json", poster),
                    ))
    _manifest(root, "pdf-manifest.json", PDF_ASSET_COUNT)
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
        command.add_argument("--reviewer")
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
        "compose-poster": _poster, "formalize-manual-h-2-1": _formalize_manual_override,
    }
    for name, handler in handlers.items():
        command = commands.add_parser(name)
        common(command)
        if name in {"make-canonical-sheet", "make-occurrence-sheet"}:
            command.add_argument(
                "--refresh",
                action="store_true",
                help="Explicitly rebuild and republish the current stage review sheet.",
            )
        if name in {"generate-geometry", "compose-poster"}:
            command.add_argument(
                "--refresh",
                action="store_true",
                help="Explicitly replace and republish the current unapproved stage.",
            )
        if name == "approve-poster":
            command.add_argument(
                "--reviewer-reason",
                help="Required when rebinding an unchanged approved poster to new geometry.",
            )
        if name == "make-overlay-review":
            command.add_argument(
                "--refresh",
                action="store_true",
                help="Explicitly rebuild and republish current unapproved review artifacts.",
            )
        if name == "build-pdf":
            command.add_argument(
                "--refresh",
                action="store_true",
                help="Explicitly replace and republish the final PDF.",
            )
        if name == "formalize-manual-h-2-1":
            command.add_argument("--candidate-dir", type=Path, required=True)
            command.add_argument("--parent-overlay-dir", type=Path, required=True)
            command.add_argument("--source-commit", required=True)
        command.set_defaults(handler=handler)
    canonical = commands.add_parser("generate-canonicals")
    common(canonical, True)
    canonical.add_argument("--move")
    canonical.set_defaults(handler=_generate_images, image_stage="canonicals")
    occurrences = commands.add_parser("generate-occurrences")
    common(occurrences, True)
    occurrences.add_argument("--occurrence", type=int)
    occurrences.set_defaults(handler=_generate_images, image_stage="occurrences")
    return parser


def _existing_sheet(args: argparse.Namespace, kind: str) -> int:
    root = _root(args)
    name = "canonical-sheet.png" if kind == "canonical" else "occurrence-sheet.png"
    manifest_name = (
        "canonical-manifest.json" if kind == "canonical" else "occurrence-manifest.json"
    )
    count = CANONICAL_COUNT if kind == "canonical" else OCCURRENCE_COUNT
    if args.refresh:
        path = root / manifest_name
        if not path.is_file():
            raise PipelineError(f"missing upstream stage: {path}")
        manifest = load_manifest(path)
        verify_manifest_assets(manifest, root)
        if len(manifest.assets) != count:
            raise PipelineError(f"incomplete stage {manifest_name}: expected {count} assets")
    else:
        manifest = _manifest(root, manifest_name, count)
    if kind == "canonical":
        data = canonical_contact_sheet_bytes({
            item.asset_id: (root / item.path).read_bytes() for item in manifest.assets})
    else:
        data = occurrence_contact_sheet_bytes({
            number: (root / item.path).read_bytes()
            for number, item in _occurrence_records(manifest).items()
        }, labels=_occurrence_labels())
    writer = _write_explicit if args.refresh else _write_once
    writer(root / name, data)
    stage, _ = STAGE_BY_MANIFEST[manifest_name]
    publish_stage(root, stage, manifest_name, manifest, extra_paths=(name,))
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
