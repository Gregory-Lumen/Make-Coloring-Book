"""Offline-first Friendship Dance contracts and release integrity tools."""

from .approvals import (
    Approval,
    ApprovalError,
    ApprovalStage,
    ApprovalStaleError,
    ApprovalTamperedError,
    SelectedAsset,
    UpstreamRelease,
    artifact_digest,
    assert_approval_fresh,
    create_approval,
    verify_approval,
    validate_stage_transition,
)
from .artifact_io import (
    ArtifactError,
    IntegrityError,
    PublishedRelease,
    StaleArtifactError,
    atomic_write_bytes,
    atomic_write_json,
    canonical_json,
    load_current_release,
    load_release,
    publish_release,
    sha256_bytes,
    sha256_json,
)
from .manifests import AssetManifest, AssetRecord, AssetRole, make_asset_manifest
from .geometry import generate_geometry
from .geometry_validation import validate_geometry, wrong_fit_report
from .image_backend import FixtureDanceBackend, DanceImageBackend
from .images import generate_dance_images, normalize_png
from .poster import compose_poster, fixture_occurrence_assets
from .render_pdf import build_pdf
from .verify import verify_package
from .spec import (
    CHILD_PROFILES,
    BodySupport,
    HOORAY,
    MOVE_ORDER,
    OCCURRENCES,
    POSE_CONTRACTS,
    DanceMove,
    FriendshipDanceSpec,
    SubjectOrientation,
    build_spec,
    move_label,
    print_hooray,
    serialize_spec,
    spec_digest,
    validate_spec,
)

__version__ = "0.1.0"

__all__ = [
    "Approval", "ApprovalError", "ApprovalStage", "ApprovalStaleError", "ApprovalTamperedError",
    "AssetManifest", "AssetRecord", "AssetRole", "BodySupport", "CHILD_PROFILES", "DanceMove",
    "DanceImageBackend", "FixtureDanceBackend",
    "FriendshipDanceSpec", "HOORAY", "IntegrityError", "MOVE_ORDER", "OCCURRENCES",
    "POSE_CONTRACTS", "PublishedRelease", "SelectedAsset", "StaleArtifactError",
    "SubjectOrientation", "UpstreamRelease", "artifact_digest", "assert_approval_fresh",
    "atomic_write_bytes", "atomic_write_json", "build_spec", "canonical_json", "create_approval",
    "load_current_release", "load_release", "make_asset_manifest", "move_label", "print_hooray",
    "publish_release", "sha256_bytes", "sha256_json", "validate_geometry", "validate_spec",
    "validate_stage_transition", "verify_approval", "verify_package", "wrong_fit_report",
    "serialize_spec", "spec_digest",
    "build_pdf", "compose_poster", "fixture_occurrence_assets", "generate_dance_images",
    "generate_geometry", "normalize_png",
]
