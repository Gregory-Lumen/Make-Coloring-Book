"""Canonical JSON, hashing, and tamper-evident release publication."""

from __future__ import annotations

from dataclasses import asdict, dataclass, is_dataclass
from enum import Enum
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import tempfile
from typing import Any, Mapping


ARTIFACT_SCHEMA_VERSION = 1
HASH_ALGORITHM = "sha256"


class ArtifactError(ValueError):
    """Base class for artifact and release errors."""


class ArtifactFormatError(ArtifactError):
    pass


class IntegrityError(ArtifactError):
    pass


class StaleArtifactError(ArtifactError):
    pass


class ReleaseExistsError(ArtifactError):
    pass


def _json_value(value: Any) -> Any:
    if is_dataclass(value):
        return _json_value(asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    raise TypeError(f"cannot serialize {type(value).__name__} as JSON")


def canonical_json(value: Any) -> str:
    """Serialize JSON-compatible data without insignificant variation."""

    return json.dumps(_json_value(value), ensure_ascii=True, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def sha256_json(value: Any) -> str:
    return sha256_text(canonical_json(value))


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ArtifactFormatError(f"unable to read JSON artifact: {path}") from error


def _write_atomic(path: Path, content: bytes, *, replace: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    descriptor = -1
    try:
        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
        )
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
            os.unlink(temporary)
        temporary = None
    except FileExistsError as error:
        raise ReleaseExistsError(f"artifact already exists: {path}") from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def atomic_write_text(path: str | os.PathLike[str], text: str, *, replace: bool = True) -> None:
    _write_atomic(Path(path), text.encode("utf-8"), replace=replace)


def atomic_write_bytes(
    path: str | os.PathLike[str], content: bytes, *, replace: bool = True
) -> None:
    _write_atomic(Path(path), bytes(content), replace=replace)


def atomic_write_json(path: str | os.PathLike[str], value: Any, *, replace: bool = True) -> None:
    atomic_write_text(path, canonical_json(value), replace=replace)


def _safe_relative(path: str) -> PurePosixPath:
    if not isinstance(path, str):
        raise ArtifactFormatError("release paths must be strings")
    normalized = path.replace("\\", "/")
    candidate = PurePosixPath(normalized)
    if (
        candidate.is_absolute()
        or ".." in candidate.parts
        or "." in candidate.parts
        or not path
        or str(candidate) in {"", "."}
    ):
        raise ArtifactFormatError(f"unsafe release file path: {path!r}")
    return candidate


@dataclass(frozen=True)
class PublishedRelease:
    release_id: str
    release_digest: str
    path: Path
    files: tuple[str, ...]


def _release_payload(files: Mapping[str, bytes], metadata: Mapping[str, Any]) -> dict[str, Any]:
    entries = [
        {"path": str(_safe_relative(name)), "sha256": sha256_bytes(content), "size": len(content)}
        for name, content in sorted(files.items())
    ]
    return {
        "schema_version": ARTIFACT_SCHEMA_VERSION,
        "metadata": _json_value(dict(metadata)),
        "files": entries,
    }


def publish_release(
    root: str | os.PathLike[str],
    files: Mapping[str, bytes | str],
    *,
    release_id: str | None = None,
    metadata: Mapping[str, Any] | None = None,
    pointer_name: str = "current.json",
) -> PublishedRelease:
    """Publish a new immutable release and atomically advance its pointer."""

    destination = Path(root)
    normalized: dict[str, bytes] = {}
    normalized_casefold: set[str] = set()
    pointer_path = _safe_relative(pointer_name)
    if len(pointer_path.parts) != 1:
        raise ArtifactFormatError("release pointer must be one path component")
    for raw_name, content in files.items():
        name = str(_safe_relative(raw_name))
        folded = name.casefold()
        if (
            folded in {"release.json", str(pointer_path).casefold()}
            or folded in normalized_casefold
        ):
            raise ArtifactFormatError(f"reserved or duplicate release path: {name}")
        normalized[name] = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        normalized_casefold.add(folded)
    if not normalized:
        raise ArtifactFormatError("a release must contain at least one artifact")
    payload = _release_payload(normalized, metadata or {})
    digest = sha256_json(payload)
    release_id = release_id or digest
    if (
        not isinstance(release_id, str)
        or not release_id
        or "/" in release_id
        or "\\" in release_id
        or release_id in {".", ".."}
    ):
        raise ArtifactFormatError("release id must be a non-empty single path component")
    envelope = dict(payload)
    envelope["release_digest"] = digest
    releases = destination / "releases"
    releases.mkdir(parents=True, exist_ok=True)
    stage: Path | None = Path(tempfile.mkdtemp(prefix=f".{release_id}.", dir=releases))
    final = releases / release_id
    try:
        for name, content in normalized.items():
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        (stage / "release.json").write_text(canonical_json(envelope), encoding="utf-8")
        try:
            os.rename(stage, final)
        except FileExistsError:
            existing = load_release(
                destination, release_id, expected_digest=digest
            )
            if existing != normalized:
                raise IntegrityError(
                    f"existing release differs from requested release: {release_id}"
                )
            shutil.rmtree(stage)
        stage = None
        pointer = {
            "schema_version": ARTIFACT_SCHEMA_VERSION,
            "release_id": release_id,
            "release_digest": digest,
        }
        atomic_write_json(destination / pointer_path, pointer, replace=True)
    finally:
        if stage is not None and stage.exists():
            shutil.rmtree(stage)
    return PublishedRelease(release_id, digest, final, tuple(sorted(normalized)))


def _load_release_envelope(path: Path) -> tuple[dict[str, Any], str]:
    envelope = _read_json(path / "release.json")
    if not isinstance(envelope, dict) or set(envelope) != {
        "schema_version", "metadata", "files", "release_digest"
    }:
        raise ArtifactFormatError("release envelope has an invalid shape")
    if envelope["schema_version"] != ARTIFACT_SCHEMA_VERSION:
        raise StaleArtifactError("release schema version is unsupported")
    unsigned = {key: envelope[key] for key in ("schema_version", "metadata", "files")}
    expected = sha256_json(unsigned)
    actual = envelope["release_digest"]
    if not isinstance(actual, str) or not hmac.compare_digest(actual, expected):
        raise IntegrityError("release digest does not match its envelope")
    if not isinstance(envelope["files"], list) or not isinstance(envelope["metadata"], dict):
        raise ArtifactFormatError("release file index or metadata is invalid")
    return envelope, expected


def load_release(
    root: str | os.PathLike[str],
    release_id: str,
    *,
    expected_digest: str | None = None,
) -> dict[str, bytes]:
    """Load and verify every indexed file in an immutable release."""

    path = Path(root) / "releases" / _safe_relative(release_id)
    if not path.is_dir():
        raise StaleArtifactError(f"release is missing: {release_id}")
    envelope, digest = _load_release_envelope(path)
    if expected_digest is not None and not hmac.compare_digest(expected_digest, digest):
        raise StaleArtifactError("release digest does not match the expected upstream digest")
    indexed: dict[str, bytes] = {}
    for entry in envelope["files"]:
        if not isinstance(entry, dict) or set(entry) != {"path", "sha256", "size"}:
            raise ArtifactFormatError("release file entry is invalid")
        if not isinstance(entry["path"], str):
            raise ArtifactFormatError("release file path must be a string")
        name = str(_safe_relative(entry["path"]))
        if name in indexed:
            raise ArtifactFormatError("release file paths must be unique")
        if not isinstance(entry["sha256"], str) or len(entry["sha256"]) != 64:
            raise ArtifactFormatError("release file hash must be SHA-256")
        if not isinstance(entry["size"], int) or entry["size"] < 0:
            raise ArtifactFormatError("release file size must be a non-negative integer")
        content_path = path / name
        if not content_path.is_file():
            raise IntegrityError(f"indexed release file is missing: {name}")
        content = content_path.read_bytes()
        if entry["size"] != len(content) or entry["sha256"] != sha256_bytes(content):
            raise IntegrityError(f"release file is tampered: {name}")
        indexed[name] = content
    actual_files = {
        str(item.relative_to(path)).replace("\\", "/")
        for item in path.rglob("*")
        if item.is_file()
    } - {"release.json"}
    if actual_files != set(indexed):
        raise IntegrityError("release contains unindexed files")
    return indexed


def load_current_release(
    root: str | os.PathLike[str],
    *,
    pointer_name: str = "current.json",
    expected_digest: str | None = None,
) -> dict[str, bytes]:
    pointer = _read_json(Path(root) / pointer_name)
    if not isinstance(pointer, dict) or set(pointer) != {
        "schema_version", "release_id", "release_digest"
    }:
        raise ArtifactFormatError("release pointer has an invalid shape")
    if pointer["schema_version"] != ARTIFACT_SCHEMA_VERSION:
        raise StaleArtifactError("release pointer schema version is unsupported")
    digest = pointer["release_digest"]
    if expected_digest is not None and digest != expected_digest:
        raise StaleArtifactError("release pointer is stale")
    return load_release(root, pointer["release_id"], expected_digest=digest)


canonicalize = canonical_json
digest_json = sha256_json
write_json_atomic = atomic_write_json
