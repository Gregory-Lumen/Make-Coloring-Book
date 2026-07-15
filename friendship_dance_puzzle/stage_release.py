"""Atomic publication and verification of complete pipeline stages."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from .approvals import UpstreamRelease
from .artifact_io import (
    ArtifactError,
    load_current_release,
    publish_release,
)
from .manifests import AssetManifest


class StageReleaseError(ValueError):
    pass


def _files(
    root: Path,
    manifest_name: str,
    manifest: AssetManifest,
    extra_paths: Iterable[str],
) -> dict[str, bytes]:
    names = (manifest_name, *(asset.path for asset in manifest.assets), *extra_paths)
    if len(set(names)) != len(names):
        raise StageReleaseError("stage publication contains duplicate paths")
    result: dict[str, bytes] = {}
    for name in names:
        path = root / name
        if not path.is_file():
            raise StageReleaseError(f"stage publication is missing {name}")
        result[name.replace("\\", "/")] = path.read_bytes()
    return result


def _publication_root(root: Path, stage: str) -> Path:
    return root / "published" / stage


def publish_stage(
    root: Path,
    stage: str,
    manifest_name: str,
    manifest: AssetManifest,
    *,
    extra_paths: Iterable[str] = (),
) -> UpstreamRelease:
    files = _files(root, manifest_name, manifest, extra_paths)
    release = publish_release(
        _publication_root(root, stage),
        files,
        metadata={"stage": stage, "manifest": manifest_name},
    )
    return UpstreamRelease(release.release_id, release.release_digest)


def verify_stage(
    root: Path,
    stage: str,
    manifest_name: str,
    manifest: AssetManifest,
    *,
    extra_paths: Iterable[str] = (),
) -> UpstreamRelease:
    publication_root = _publication_root(root, stage)
    pointer_path = publication_root / "current.json"
    try:
        pointer = json.loads(pointer_path.read_text(encoding="utf-8"))
        if not isinstance(pointer, dict) or set(pointer) != {
            "schema_version",
            "release_id",
            "release_digest",
        }:
            raise StageReleaseError(f"{stage} release pointer has an invalid shape")
        released = load_current_release(publication_root)
    except (ArtifactError, OSError, UnicodeError, json.JSONDecodeError) as error:
        raise StageReleaseError(f"{stage} stage is not atomically published") from error
    expected = _files(root, manifest_name, manifest, extra_paths)
    if released != expected:
        raise StageReleaseError(f"{stage} loose artifacts differ from the current release")
    return UpstreamRelease(pointer["release_id"], pointer["release_digest"])
