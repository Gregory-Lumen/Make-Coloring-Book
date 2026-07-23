"""Handle-anchored project layout operations."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from project_store_types import (
    MalformedProjectError,
    ProjectAlreadyExistsError,
    ProjectNotFoundError,
    UnsafeProjectPathError,
)
from secure_storage import (
    SecureDirectory,
    SecureStorage,
    SecureStorageError,
    StorageAlreadyExistsError,
    StorageMissingError,
    StorageNotDirectoryError,
    UnsafeStorageError,
)


class ProjectStorage:
    """Own the project root and expose only handle-relative operations."""

    def __init__(
        self,
        root: Path,
        component: str,
        schema_version: int,
        *,
        operation_hook: object = None,
    ) -> None:
        try:
            self.secure = SecureStorage(root, component, operation_hook=operation_hook)
        except UnsafeStorageError as exc:
            raise UnsafeProjectPathError(str(exc)) from exc
        except SecureStorageError as exc:
            raise MalformedProjectError("Project storage is unavailable") from exc
        self.root = self.secure.root
        self.projects_root = self.secure.component_dir.path
        self.schema_version = schema_version
        try:
            self._anchor_generations()
        except UnsafeStorageError as exc:
            try:
                self.secure.close()
            except BaseException:
                pass
            raise UnsafeProjectPathError(str(exc)) from exc
        except SecureStorageError as exc:
            try:
                self.secure.close()
            except BaseException:
                pass
            raise MalformedProjectError("Project storage is unavailable") from exc

    def close(self) -> None:
        self.secure.close()

    def validate_root(self, *, create: bool = False) -> Path:
        del create
        return self.projects_root

    def list_project_names(self) -> tuple[str, ...]:
        return self.secure.list_names(self.secure.component_dir)

    def _anchor_generations(self) -> None:
        for name in self.list_project_names():
            if not re.fullmatch(r"[a-f0-9]{16,64}", name):
                continue
            try:
                with self.secure.directory_for(
                    (name, "generations")
                ) as generations:
                    for generation in self.secure.list_names(generations):
                        if re.fullmatch(r"\d{8}", generation):
                            with self.secure.open_directory(
                                generations, generation
                            ):
                                pass
            except (StorageMissingError, StorageNotDirectoryError):
                continue

    def project_directory(self, identifier: str, *, create: bool = False,
                          exclusive: bool = False) -> SecureDirectory:
        try:
            return self.secure.directory_for(
                (identifier,), create=create, exclusive=exclusive
            )
        except UnsafeStorageError as exc:
            raise UnsafeProjectPathError(str(exc)) from exc
        except StorageMissingError as exc:
            raise ProjectNotFoundError("Project root does not exist") from exc
        except StorageAlreadyExistsError as exc:
            raise ProjectAlreadyExistsError("Project already exists") from exc
        except StorageNotDirectoryError as exc:
            raise MalformedProjectError("Project directory is not a directory") from exc
        except SecureStorageError as exc:
            raise MalformedProjectError("Project storage is unavailable") from exc

    def generation_directory(
        self, identifier: str, generation: int
    ) -> SecureDirectory:
        try:
            return self.secure.directory_for(
                (identifier, "generations", f"{generation:08d}")
            )
        except UnsafeStorageError as exc:
            raise UnsafeProjectPathError(str(exc)) from exc
        except StorageMissingError as exc:
            raise MalformedProjectError("Missing project generation") from exc
        except SecureStorageError as exc:
            raise MalformedProjectError("Project generation is unavailable") from exc

    def active_generation(
        self, directory: SecureDirectory, pointer_filename: str
    ) -> tuple[int, SecureDirectory]:
        try:
            data = self.secure.read_bytes(directory, pointer_filename)
            for payload in reversed(_pointer_records(data)):
                if not _valid_pointer(payload, self.schema_version, directory.path.name):
                    continue
                generation = payload["generation"]
                try:
                    candidate = self.generation_directory(directory.path.name, generation)
                except MalformedProjectError:
                    continue
                try:
                    self._validate_generation(candidate, generation, directory.path.name)
                except UnsafeStorageError as exc:
                    candidate.close()
                    raise UnsafeProjectPathError(str(exc)) from exc
                except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
                    candidate.close()
                    continue
                return generation, candidate
            raise ValueError("no readable active project state")
        except UnsafeProjectPathError:
            raise
        except UnsafeStorageError as exc:
            raise UnsafeProjectPathError(str(exc)) from exc
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise MalformedProjectError("Malformed active project state") from exc

    def readable_pointer_generations(
        self, directory: SecureDirectory, pointer_filename: str
    ) -> set[str]:
        """Return every readable generation named by a complete pointer record."""
        try:
            data = self.secure.read_bytes(directory, pointer_filename)
            readable: set[str] = set()
            for payload in _pointer_records(data):
                if not _valid_pointer(payload, self.schema_version, directory.path.name):
                    continue
                generation = payload["generation"]
                try:
                    candidate = self.generation_directory(
                        directory.path.name, generation
                    )
                except MalformedProjectError:
                    continue
                try:
                    self._validate_generation(
                        candidate, generation, directory.path.name
                    )
                except UnsafeStorageError as exc:
                    candidate.close()
                    raise UnsafeProjectPathError(str(exc)) from exc
                except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
                    candidate.close()
                    continue
                readable.add(candidate.path.name)
                candidate.close()
            return readable
        except UnsafeProjectPathError:
            raise
        except UnsafeStorageError as exc:
            raise UnsafeProjectPathError(str(exc)) from exc
        except (
            OSError,
            UnicodeDecodeError,
            json.JSONDecodeError,
            KeyError,
            TypeError,
            ValueError,
        ) as exc:
            raise MalformedProjectError("Malformed active project state") from exc

    def _validate_generation(
        self, directory: SecureDirectory, generation: int, identifier: str
    ) -> None:
        payload = json.loads(self.secure.read_text(directory, "state.json"))
        if (
            not isinstance(payload, dict)
            or payload.get("schema_version") != self.schema_version
            or payload.get("id") != identifier
            or payload.get("generation") != generation
            or isinstance(payload.get("generation"), bool)
            or payload.get("project_type") not in {"keychain", "standee"}
            or not isinstance(payload.get("prompt"), str)
            or not isinstance(payload.get("style"), str)
            or not isinstance(payload.get("settings"), dict)
            or not isinstance(payload.get("assets"), dict)
            or not isinstance(payload.get("created_at"), str)
            or not isinstance(payload.get("updated_at"), str)
        ):
            raise ValueError("invalid generation state")
        resolved = payload.get("resolved_characters", [])
        if not isinstance(resolved, list) or any(
            not isinstance(item, dict) for item in resolved
        ):
            raise ValueError("invalid resolved characters")
        for filename in payload["assets"].values():
            if not isinstance(filename, str) or Path(filename).name != filename:
                raise ValueError("invalid generation asset")
            self.secure.validate_file(directory, filename)

    def asset_directory(self, identifier: str, generation: int) -> SecureDirectory:
        return self.generation_directory(identifier, generation)

    def asset_path(self, identifier: str, generation: int, filename: str) -> Path:
        if not isinstance(filename, str) or Path(filename).name != filename:
            raise MalformedProjectError("Project contains an unsafe asset name")
        with self.asset_directory(identifier, generation) as directory:
            try:
                self.secure.validate_file(directory, filename)
            except UnsafeStorageError as exc:
                raise UnsafeProjectPathError(str(exc)) from exc
            except SecureStorageError as exc:
                raise MalformedProjectError("Missing project asset") from exc
            return directory.path / filename

    def publish_pointer(
        self,
        directory: SecureDirectory,
        identifier: str,
        generation: int,
        pointer_filename: str,
    ) -> None:
        payload = {
            "schema_version": self.schema_version,
            "id": identifier,
            "generation": generation,
            "directory": f"generations/{generation:08d}",
        }
        try:
            try:
                current = self.secure.read_bytes(directory, pointer_filename)
            except StorageMissingError:
                current = b""
            if current and not current.endswith(b"\n"):
                self.secure.append_text(directory, pointer_filename, "\n")
            self.secure.append_text(
                directory,
                pointer_filename,
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n",
            )
        except UnsafeStorageError as exc:
            raise UnsafeProjectPathError(str(exc)) from exc
        except SecureStorageError as exc:
            raise MalformedProjectError("Could not publish project state") from exc

    def read_bytes(self, directory: SecureDirectory, name: str) -> bytes:
        try:
            return self.secure.read_bytes(directory, name)
        except UnsafeStorageError as exc:
            raise UnsafeProjectPathError(str(exc)) from exc
        except SecureStorageError as exc:
            raise MalformedProjectError("Project asset is unavailable") from exc


def atomic_json(
    storage: SecureStorage, directory: SecureDirectory, name: str, payload: dict[str, Any]
) -> None:
    storage.write_text_atomic(
        directory,
        name,
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
    )


def _read_latest_pointer(data: bytes) -> dict[str, Any]:
    records = _pointer_records(data)
    if not records:
        raise ValueError("empty pointer")
    return records[-1]


def _pointer_records(data: bytes) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for raw_line in data.splitlines(keepends=True):
        if not raw_line.endswith(b"\n"):
            continue
        line = raw_line[:-1]
        if line.endswith(b"\r"):
            line = line[:-1]
        if not line.strip():
            continue
        try:
            payload = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            records.append(payload)
    return records


def _valid_pointer(payload: dict[str, Any], schema_version: int, identifier: str) -> bool:
    generation = payload.get("generation")
    relative = payload.get("directory")
    return (
        payload.get("schema_version") == schema_version
        and payload.get("id") == identifier
        and isinstance(generation, int)
        and not isinstance(generation, bool)
        and generation >= 0
        and isinstance(relative, str)
        and bool(re.fullmatch(r"generations/\d{8}", relative))
        and int(relative.rsplit("/", 1)[1]) == generation
    )
