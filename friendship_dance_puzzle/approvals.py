"""Review approvals bound to exact artifacts, assets, releases, and provenance."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import hashlib
import hmac
import json
from pathlib import Path
import re
from typing import Any, Iterable, Mapping

from .artifact_io import atomic_write_json, canonical_json
from .manifests import AssetRecord


APPROVAL_SCHEMA_VERSION = 1
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class ApprovalStage(str, Enum):
    """The only permitted review transitions in the release state machine."""

    CANONICALS = "gate-1-canonicals"
    OCCURRENCES = "gate-2-occurrences"
    POSTER = "gate-3-poster"
    OVERLAY = "gate-4-overlay"


APPROVAL_STAGES = tuple(ApprovalStage)
REQUIRED_UPSTREAM_COUNTS = {
    ApprovalStage.CANONICALS: 0,
    ApprovalStage.OCCURRENCES: 1,
    ApprovalStage.POSTER: 1,
    ApprovalStage.OVERLAY: 2,
}


class ApprovalError(ValueError):
    pass


class ApprovalTamperedError(ApprovalError):
    pass


class ApprovalStaleError(ApprovalError):
    pass


def validate_stage_transition(
    stage: ApprovalStage, upstream_releases: Iterable[UpstreamRelease]
) -> tuple[UpstreamRelease, ...]:
    """Require the exact predecessor count for each immutable gate."""

    if not isinstance(stage, ApprovalStage):
        raise ApprovalError("approval stage is invalid")
    releases = tuple(upstream_releases)
    expected = REQUIRED_UPSTREAM_COUNTS[stage]
    if len(releases) != expected:
        raise ApprovalError(
            f"{stage.value} requires exactly {expected} upstream release(s)"
        )
    return releases


@dataclass(frozen=True)
class SelectedAsset:
    asset_id: str
    path: str
    sha256: str

    @classmethod
    def from_record(cls, asset: AssetRecord) -> "SelectedAsset":
        return cls(asset.asset_id, asset.path, asset.sha256)

    @property
    def digest(self) -> str:
        return self.sha256


@dataclass(frozen=True)
class UpstreamRelease:
    release_id: str
    release_digest: str

    @property
    def sha256(self) -> str:
        return self.release_digest


@dataclass(frozen=True)
class Approval:
    schema_version: int
    artifact_version: str
    artifact_sha256: str
    selected_assets: tuple[SelectedAsset, ...]
    upstream_releases: tuple[UpstreamRelease, ...]
    reviewer: str
    reviewed_at: str
    model: str
    api_version: str
    normalizer_version: str
    approval_sha256: str
    stage: ApprovalStage = ApprovalStage.CANONICALS

    def unsigned_dict(self) -> dict[str, Any]:
        return _unsigned_dict(self)

    def as_dict(self) -> dict[str, Any]:
        result = self.unsigned_dict()
        result["approval_sha256"] = self.approval_sha256
        return result


def _unsigned_dict(approval: Approval) -> dict[str, Any]:
    return {
        "schema_version": approval.schema_version,
        "artifact_version": approval.artifact_version,
        "artifact_sha256": approval.artifact_sha256,
        "selected_assets": [
            {"asset_id": item.asset_id, "path": item.path, "sha256": item.sha256}
            for item in approval.selected_assets
        ],
        "upstream_releases": [
            {"release_id": item.release_id, "release_digest": item.release_digest}
            for item in approval.upstream_releases
        ],
        "reviewer": approval.reviewer,
        "reviewed_at": approval.reviewed_at,
        "provenance": {
            "model": approval.model,
            "api_version": approval.api_version,
            "normalizer_version": approval.normalizer_version,
        },
        "stage": approval.stage.value,
    }


def _digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def artifact_digest(artifact: bytes | str | Mapping[str, Any]) -> str:
    if isinstance(artifact, bytes):
        return hashlib.sha256(artifact).hexdigest()
    if isinstance(artifact, str):
        return hashlib.sha256(artifact.encode("utf-8")).hexdigest()
    return _digest(artifact)


def _selected(value: SelectedAsset | AssetRecord | Mapping[str, Any]) -> SelectedAsset:
    if isinstance(value, SelectedAsset):
        return value
    if isinstance(value, AssetRecord):
        return SelectedAsset.from_record(value)
    if isinstance(value, Mapping):
        try:
            digest = value.get("sha256", value.get("digest"))
            return SelectedAsset(value["asset_id"], value["path"], digest)
        except (KeyError, TypeError) as error:
            raise ApprovalError("selected asset has an invalid shape") from error
    raise ApprovalError("selected asset has an unsupported type")


def _upstream(value: UpstreamRelease | Mapping[str, Any]) -> UpstreamRelease:
    if isinstance(value, UpstreamRelease):
        return value
    if isinstance(value, Mapping):
        try:
            digest = value.get("release_digest", value.get("sha256"))
            return UpstreamRelease(value["release_id"], digest)
        except (KeyError, TypeError) as error:
            raise ApprovalError("upstream release has an invalid shape") from error
    raise ApprovalError("upstream release has an unsupported type")


def _timestamp(value: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ApprovalError("reviewed_at must be an ISO-8601 UTC timestamp")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as error:
        raise ApprovalError("reviewed_at is not a valid timestamp") from error
    if parsed.tzinfo != timezone.utc:
        raise ApprovalError("reviewed_at must be in UTC")
    return parsed


def _validate(approval: Approval) -> None:
    if approval.schema_version != APPROVAL_SCHEMA_VERSION:
        raise ApprovalStaleError("unsupported approval schema version")
    for field in ("artifact_version", "artifact_sha256", "reviewer", "model",
                  "api_version", "normalizer_version"):
        if not isinstance(getattr(approval, field), str) or not getattr(approval, field):
            raise ApprovalError(f"{field} must be non-empty text")
    if not SHA256_PATTERN.fullmatch(approval.artifact_sha256):
        raise ApprovalError("artifact_sha256 must be SHA-256")
    if not isinstance(approval.approval_sha256, str) or not SHA256_PATTERN.fullmatch(
        approval.approval_sha256
    ):
        raise ApprovalError("approval_sha256 must be SHA-256")
    if not isinstance(approval.stage, ApprovalStage):
        raise ApprovalError("approval stage is invalid")
    _timestamp(approval.reviewed_at)
    if len({item.asset_id for item in approval.selected_assets}) != len(approval.selected_assets):
        raise ApprovalError("selected asset identifiers must be unique")
    if len({item.release_id for item in approval.upstream_releases}) != len(approval.upstream_releases):
        raise ApprovalError("upstream release identifiers must be unique")
    for item in approval.selected_assets:
        if not all(isinstance(value, str) and value for value in
                   (item.asset_id, item.path, item.sha256)):
            raise ApprovalError("selected asset fields must be non-empty text")
        if not SHA256_PATTERN.fullmatch(item.sha256):
            raise ApprovalError("selected asset hash must be SHA-256")
    for item in approval.upstream_releases:
        if not isinstance(item.release_id, str) or not item.release_id:
            raise ApprovalError("upstream release id must be non-empty text")
        if not isinstance(item.release_digest, str) or not SHA256_PATTERN.fullmatch(
            item.release_digest
        ):
            raise ApprovalError("upstream release digest must be SHA-256")


def create_approval(
    artifact: bytes | str | Mapping[str, Any],
    selected_assets: Iterable[SelectedAsset | AssetRecord | Mapping[str, Any]],
    upstream_releases: Iterable[UpstreamRelease | Mapping[str, Any]],
    *,
    artifact_version: str,
    reviewer: str,
    model: str,
    api_version: str,
    normalizer_version: str,
    stage: ApprovalStage = ApprovalStage.CANONICALS,
    reviewed_at: str | None = None,
) -> Approval:
    timestamp = reviewed_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )
    upstream = tuple(_upstream(item) for item in upstream_releases)
    validate_stage_transition(stage, upstream)
    provisional = Approval(
        APPROVAL_SCHEMA_VERSION, artifact_version, artifact_digest(artifact),
        tuple(sorted((_selected(item) for item in selected_assets), key=lambda item: item.asset_id)),
        tuple(sorted(upstream, key=lambda item: item.release_id)),
        reviewer, timestamp, model, api_version, normalizer_version, "",
        stage,
    )
    result = Approval(**{**provisional.__dict__,
                         "approval_sha256": _digest(provisional.unsigned_dict())})
    _validate(result)
    return result


def verify_approval(
    approval: Approval,
    artifact: bytes | str | Mapping[str, Any],
    selected_assets: Iterable[SelectedAsset | AssetRecord | Mapping[str, Any]],
    upstream_releases: Iterable[UpstreamRelease | Mapping[str, Any]],
    *,
    artifact_version: str,
    now: datetime | None = None,
    max_age: timedelta | None = None,
) -> None:
    """Raise rather than falling back when an approval is stale or altered."""

    _validate(approval)
    expected_approval_hash = _digest(approval.unsigned_dict())
    if not hmac.compare_digest(approval.approval_sha256, expected_approval_hash):
        raise ApprovalTamperedError("approval digest does not match its contents")
    if approval.artifact_version != artifact_version:
        raise ApprovalStaleError("approval belongs to another artifact version")
    if not hmac.compare_digest(approval.artifact_sha256, artifact_digest(artifact)):
        raise ApprovalStaleError("approval belongs to another artifact")
    expected_assets = tuple(sorted((_selected(item) for item in selected_assets),
                                   key=lambda item: item.asset_id))
    expected_releases = tuple(sorted((_upstream(item) for item in upstream_releases),
                                     key=lambda item: item.release_id))
    validate_stage_transition(approval.stage, expected_releases)
    if approval.selected_assets != expected_assets:
        raise ApprovalStaleError("selected assets differ from the approved set")
    if approval.upstream_releases != expected_releases:
        raise ApprovalStaleError("upstream release digests differ from the approved set")
    if max_age is not None:
        reference = now or datetime.now(timezone.utc)
        if reference - _timestamp(approval.reviewed_at) > max_age:
            raise ApprovalStaleError("approval has expired")


def approval_from_dict(data: Any) -> Approval:
    if not isinstance(data, dict) or set(data) != {
        "schema_version", "artifact_version", "artifact_sha256", "selected_assets",
        "upstream_releases", "reviewer", "reviewed_at", "provenance", "approval_sha256",
        "stage",
    }:
        raise ApprovalError("approval has an invalid shape")
    provenance = data["provenance"]
    if not isinstance(provenance, dict) or set(provenance) != {
        "model", "api_version", "normalizer_version"
    }:
        raise ApprovalError("approval provenance has an invalid shape")
    try:
        result = Approval(
            data["schema_version"], data["artifact_version"], data["artifact_sha256"],
            tuple(_selected(item) for item in data["selected_assets"]),
            tuple(_upstream(item) for item in data["upstream_releases"]),
            data["reviewer"], data["reviewed_at"], provenance["model"],
            provenance["api_version"], provenance["normalizer_version"],
            data["approval_sha256"], ApprovalStage(data["stage"]),
        )
    except (KeyError, TypeError) as error:
        raise ApprovalError("approval contains invalid values") from error
    _validate(result)
    return result


def serialize_approval(approval: Approval) -> str:
    _validate(approval)
    return canonical_json(approval.as_dict())


def deserialize_approval(text: str) -> Approval:
    try:
        return approval_from_dict(json.loads(text))
    except (TypeError, json.JSONDecodeError) as error:
        raise ApprovalError("approval is not valid JSON") from error


def save_approval(path: str | Path, approval: Approval) -> None:
    atomic_write_json(path, approval.as_dict(), replace=True)


def load_approval(path: str | Path) -> Approval:
    return deserialize_approval(Path(path).read_text(encoding="utf-8"))


assert_approval_fresh = verify_approval
ApprovalRecord = Approval
UpstreamReleaseDigest = UpstreamRelease
