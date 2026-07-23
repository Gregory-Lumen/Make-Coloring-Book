"""Inspectable project persistence with handle-anchored filesystem access."""
from __future__ import annotations
import os
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from project_store_files import ProjectStorage, atomic_json
from project_store_ops import ProjectStoreOperations
from project_store_recovery import recover_project
from project_store_types import (
    MalformedProjectError,
    ProjectNotFoundError,
    ProjectRecord,
    ProjectStoreError,
    UnsafeProjectPathError,
)
from secure_storage import SecureStorageError, UnsafeStorageError
from storage_safety import absolute_path
def _now() -> str:
    return datetime.now(UTC).isoformat()
def _safe_id(identifier: str) -> str:
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{16,64}", identifier):
        raise ProjectStoreError("Project ID is not a safe stable identifier")
    return identifier
class ProjectStore(ProjectStoreOperations):
    """Store immutable generations and atomically publish one active pointer."""

    state_filename = "state.json"
    pointer_filename = "active.json"
    generations_directory = "generations"
    schema_version = 2
    def __init__(
        self,
        root: Path | str | None = None,
        *,
        operation_hook: object = None,
    ) -> None:
        configured = root or os.environ.get(
            "PROJECT_STORE_ROOT", str(Path.home() / ".make-coloring-book" / "projects")
        )
        self.root = absolute_path(configured)
        self._storage = ProjectStorage(
            self.root,
            "projects",
            self.schema_version,
            operation_hook=operation_hook,
        )
        self.projects_root = self._storage.projects_root
    def close(self) -> None:
        self._storage.close()
    def __enter__(self) -> "ProjectStore":
        return self
    def __exit__(self, _type: object, _value: object, _traceback: object) -> None:
        self.close()
    def list(self) -> list[ProjectRecord]:
        self._ensure_projects_root()
        records = []
        for name in self._storage.list_project_names():
            if not re.fullmatch(r"[a-f0-9]{16,64}", name):
                continue
            try:
                with self._project_lock(name):
                    recover_project(self, name)
                    records.append(self._get_unlocked(name))
            except ProjectNotFoundError:
                continue
            except UnsafeStorageError as exc:
                raise UnsafeProjectPathError(str(exc)) from exc
        return sorted(records, key=lambda item: item.updated_at, reverse=True)

    def get(self, identifier: str) -> ProjectRecord:
        project_id = _safe_id(identifier)
        self._ensure_projects_root()
        try:
            with self._project_lock(project_id):
                recover_project(self, project_id)
                return self._get_unlocked(project_id)
        except ProjectNotFoundError as exc:
            raise ProjectNotFoundError(f"Unknown project '{project_id}'") from exc
        except UnsafeStorageError as exc:
            raise UnsafeProjectPathError(str(exc)) from exc

    def delete(self, identifier: str) -> None:
        project_id = _safe_id(identifier)
        self._ensure_projects_root()
        try:
            with self._project_lock(project_id):
                self._get_unlocked(project_id)
                self._storage.secure.remove_tree(
                    self._storage.secure.component_dir,
                    project_id,
                )
        except ProjectNotFoundError:
            raise
        except UnsafeStorageError as exc:
            raise UnsafeProjectPathError(str(exc)) from exc
        except SecureStorageError as exc:
            raise ProjectStoreError("Could not delete the project") from exc

    def _get_unlocked(self, project_id: str) -> ProjectRecord:
        with self._storage.project_directory(project_id) as directory:
            return self._read(directory)

    def _project_lock(self, project_id: str):
        try:
            return self._storage.secure.acquire_lock("projects", project_id)
        except SecureStorageError as exc:
            raise ProjectStoreError("Could not lock project storage") from exc
    load = get
    def create(
        self,
        project_type: str,
        prompt: str,
        *,
        style: str = "",
        settings: dict[str, Any] | None = None,
    ) -> ProjectRecord:
        if project_type not in {"keychain", "standee"}:
            raise ProjectStoreError("Project type must be keychain or standee")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ProjectStoreError("Scene prompt must be a non-empty string")
        if not isinstance(style, str):
            raise ProjectStoreError("Style must be a string")
        project_id = uuid.uuid4().hex
        record = {
            "schema_version": self.schema_version,
            "id": project_id,
            "project_type": project_type,
            "prompt": prompt.strip(),
            "style": style.strip(),
            "settings": dict(settings or {}),
            "resolved_characters": [],
            "assets": {},
            "generation": 0,
            "created_at": _now(),
            "updated_at": _now(),
        }
        from storage_ownership import clear_owner, write_owner

        created = False
        published = False
        with self._project_lock(project_id):
            try:
                with self._storage.project_directory(
                    project_id, create=True, exclusive=True
                ) as project:
                    created = True
                    write_owner(
                        self._storage.secure,
                        project,
                        uuid.uuid4().hex,
                        "project",
                        project_id,
                    )
                    with self._storage.secure.ensure_directory(
                        project, self.generations_directory, exclusive=True
                    ) as generations:
                        with self._storage.secure.ensure_directory(
                            generations, "00000000", exclusive=True
                        ) as generation:
                            write_owner(
                                self._storage.secure,
                                generation,
                                uuid.uuid4().hex,
                                "generation",
                                f"{project_id}:00000000",
                            )
                            atomic_json(
                                self._storage.secure,
                                generation,
                                self.state_filename,
                                record,
                            )
                    self._storage.publish_pointer(
                        project, project_id, 0, self.pointer_filename
                    )
                    published = True
                    with self._storage.secure.open_directory(
                        project, self.generations_directory
                    ) as generations:
                        with self._storage.secure.open_directory(
                            generations, "00000000"
                        ) as generation:
                            clear_owner(self._storage.secure, generation)
                    clear_owner(self._storage.secure, project)
                return self._from_payload(record)
            except BaseException:
                if created and not published:
                    self._cleanup_project(project_id)
                raise
        return self._from_payload(record)
    create_project = create
    def save_inputs(
        self,
        identifier: str,
        *,
        prompt: str | None = None,
        style: str | None = None,
        settings: dict[str, Any] | None = None,
    ) -> ProjectRecord:
        current = self.get(identifier)
        payload = self._payload(current)
        if prompt is not None:
            if not prompt.strip():
                raise ProjectStoreError("Scene prompt must be a non-empty string")
            payload["prompt"] = prompt.strip()
        if style is not None:
            payload["style"] = style.strip()
        if settings is not None:
            payload["settings"] = dict(settings)
        payload["updated_at"] = _now()
        return self._from_payload(payload)

    def _ensure_projects_root(self) -> Path:
        return self._storage.validate_root()
