"""Generation and asset operations for the project store."""

from __future__ import annotations

import base64
import binascii
import json
import re
import uuid
from pathlib import Path
from typing import Any

from contour import ContourResult
from project_store_files import atomic_json
from project_store_types import (
    MalformedProjectError,
    ProjectRecord,
    ProjectStoreError,
    UnsafeProjectPathError,
)
from secure_storage import StorageMissingError, UnsafeStorageError
from storage_ownership import clear_owner, write_owner
from project_store_recovery import recover_project


class ProjectStoreOperations:
    """Implement generation commits without retaining child directory handles."""

    def commit_generation(
        self,
        identifier: str,
        *,
        artwork: bytes,
        contour: ContourResult,
        pdf: bytes,
        preview_png: bytes,
        preview_svg: str,
        resolved_characters: tuple[dict[str, str], ...],
        candidate: ProjectRecord | None = None,
    ) -> ProjectRecord:
        secure = self._storage.secure
        owner = uuid.uuid4().hex
        owned: set[str] = set()
        published = False
        with self._project_lock(identifier):
            recover_project(self, identifier)
            current = self._get_unlocked(identifier)
            candidate = current if candidate is None else candidate
            if candidate.id != current.id or candidate.generation != current.generation:
                raise ProjectStoreError("Project changed while generation was running")
            number = self._next_generation_number(current.id, current.generation)
            final_name = f"{number:08d}"
            staging_name = f".staging-{owner}"
            payload = self._payload(candidate)
            payload.update(
                generation=number,
                resolved_characters=[dict(item) for item in resolved_characters],
                assets={
                    "artwork": "artwork.png",
                    "contour": "contour.json",
                    "pdf": "preview.pdf",
                    "preview_png": "preview.png",
                    "preview_svg": "preview.svg",
                },
                updated_at=self._now(),
            )
            try:
                with self._storage.project_directory(current.id) as project:
                    with secure.open_directory(
                        project, self.generations_directory
                    ) as generations:
                        if secure.supports_directory_rename:
                            with secure.ensure_directory(
                                generations, staging_name, exclusive=True, delete_access=True
                            ) as staging:
                                owned.add(staging_name)
                                write_owner(
                                    secure,
                                    staging,
                                    owner,
                                    "generation",
                                    f"{current.id}:{final_name}",
                                )
                                self._write_generation(
                                    staging,
                                    artwork,
                                    contour,
                                    pdf,
                                    preview_png,
                                    preview_svg,
                                    payload,
                                )
                            with secure.rename_directory(
                                generations, staging_name, generations, final_name
                            ):
                                pass
                            owned.discard(staging_name)
                            owned.add(final_name)
                        else:
                            with secure.ensure_directory(
                                generations, staging_name, exclusive=True, delete_access=True
                            ) as marker:
                                owned.add(staging_name)
                                write_owner(
                                    secure,
                                    marker,
                                    owner,
                                    "generation",
                                    f"{current.id}:{final_name}",
                                )
                            with secure.ensure_directory(
                                generations, final_name, exclusive=True, delete_access=True
                            ) as generation:
                                owned.add(final_name)
                                write_owner(
                                    secure,
                                    generation,
                                    owner,
                                    "generation",
                                    f"{current.id}:{final_name}",
                                )
                                self._write_generation(
                                    generation,
                                    artwork,
                                    contour,
                                    pdf,
                                    preview_png,
                                    preview_svg,
                                    payload,
                                )
                            secure.remove_tree(generations, staging_name)
                            owned.discard(staging_name)
                        self._storage.publish_pointer(
                            project, current.id, number, self.pointer_filename
                        )
                        published = True
                        self._clear_generation_owner(current.id, final_name)
                        owned.discard(final_name)
            except BaseException:
                if not published:
                    for name in tuple(owned):
                        self._cleanup_generation(name, current.id)
                raise
            return self._get_unlocked(current.id)

    def _next_generation_number(self, identifier: str, current: int) -> int:
        with self._storage.project_directory(identifier) as project:
            with self._storage.secure.open_directory(
                project, self.generations_directory
            ) as generations:
                numbers = [
                    int(name)
                    for name in self._storage.secure.list_names(generations)
                    if re.fullmatch(r"\d{8}", name)
                ]
        return max([current, *numbers]) + 1

    def _clear_generation_owner(self, identifier: str, name: str) -> None:
        secure = self._storage.secure
        with self._storage.project_directory(identifier) as project:
            with secure.open_directory(project, self.generations_directory) as generations:
                with secure.open_directory(generations, name) as generation:
                    clear_owner(secure, generation)

    def _write_generation(
        self,
        staging: object,
        artwork: bytes,
        contour: ContourResult,
        pdf: bytes,
        preview_png: bytes,
        preview_svg: str,
        payload: dict[str, Any],
    ) -> None:
        secure = self._storage.secure
        secure.write_bytes_atomic(staging, "artwork.png", artwork)
        atomic_json(secure, staging, "contour.json", contour.to_dict())
        secure.write_bytes_atomic(staging, "preview.pdf", pdf)
        secure.write_bytes_atomic(staging, "preview.png", preview_png)
        secure.write_text_atomic(staging, "preview.svg", preview_svg)
        atomic_json(secure, staging, self.state_filename, payload)

    def asset_bytes(self, identifier: str, name: str) -> bytes:
        record = self.get(identifier)
        filename = record.assets.get(name)
        if not isinstance(filename, str) or Path(filename).name != filename:
            raise MalformedProjectError(f"Project has no safe asset '{name}'")
        with self._storage.asset_directory(record.id, record.generation) as directory:
            try:
                return self._storage.read_bytes(directory, filename)
            except UnsafeProjectPathError:
                raise
            except ProjectStoreError as exc:
                raise MalformedProjectError("Missing project asset") from exc

    def generation_records(self, identifier: str) -> tuple[ProjectRecord, ...]:
        project_id = self.get(identifier).id
        records: list[ProjectRecord] = []
        with self._project_lock(project_id):
            recover_project(self, project_id)
            with self._storage.project_directory(project_id) as project:
                with self._storage.secure.open_directory(
                    project,
                    self.generations_directory,
                ) as generations:
                    names = sorted(
                        name
                        for name in self._storage.secure.list_names(generations)
                        if re.fullmatch(r"\d{8}", name)
                    )
            for name in names:
                generation = int(name)
                with self._storage.generation_directory(
                    project_id,
                    generation,
                ) as directory:
                    self._storage._validate_generation(
                        directory,
                        generation,
                        project_id,
                    )
                    payload = json.loads(
                        self._storage.secure.read_text(
                            directory,
                            self.state_filename,
                        )
                    )
                    records.append(self._from_payload(payload))
        return tuple(records)

    def generation_asset_bytes(
        self,
        identifier: str,
        generation: int,
        name: str,
    ) -> bytes:
        if (
            isinstance(generation, bool)
            or not isinstance(generation, int)
            or generation < 0
        ):
            raise ProjectStoreError("Generation must be a non-negative integer")
        project_id = self.get(identifier).id
        with self._project_lock(project_id):
            recover_project(self, project_id)
            with self._storage.generation_directory(
                project_id,
                generation,
            ) as directory:
                self._storage._validate_generation(
                    directory,
                    generation,
                    project_id,
                )
                payload = json.loads(
                    self._storage.secure.read_text(
                        directory,
                        self.state_filename,
                    )
                )
                assets = payload["assets"]
                filename = assets.get(name)
                if not isinstance(filename, str) or Path(filename).name != filename:
                    raise MalformedProjectError(
                        f"Project generation has no safe asset '{name}'"
                    )
                return self._storage.secure.read_bytes(directory, filename)

    def contour(self, identifier: str) -> ContourResult:
        payload = json.loads(self.asset_bytes(identifier, "contour").decode("utf-8"))
        try:
            return ContourResult(
                int(payload["width"]),
                int(payload["height"]),
                str(payload["isolation_mode"]),
                tuple(tuple(float(value) for value in point) for point in payload["path"]),
                base64.b64decode(payload["mask_png_base64"], validate=True),
            )
        except (KeyError, TypeError, ValueError, binascii.Error) as exc:
            raise MalformedProjectError("Malformed contour asset") from exc

    def _read(self, directory: object) -> ProjectRecord:
        generation, generation_dir = self._storage.active_generation(
            directory, self.pointer_filename
        )
        try:
            with generation_dir:
                payload = json.loads(
                    self._storage.secure.read_text(generation_dir, self.state_filename)
                )
                if isinstance(payload, dict):
                    assets = payload.get("assets", {})
                    if isinstance(assets, dict):
                        for filename in assets.values():
                            if not isinstance(filename, str):
                                raise ValueError("asset")
                            self._storage.secure.validate_file(generation_dir, filename)
        except UnsafeStorageError as exc:
            raise UnsafeProjectPathError(str(exc)) from exc
        except (OSError, json.JSONDecodeError) as exc:
            raise MalformedProjectError("Malformed project state") from exc
        try:
            if not isinstance(payload, dict) or payload.get("schema_version") != self.schema_version:
                raise ValueError("schema")
            if payload.get("id") != directory.path.name:
                raise ValueError("identity")
            if payload["project_type"] not in {"keychain", "standee"}:
                raise ValueError("project type")
            if not isinstance(payload["settings"], dict) or not isinstance(payload["assets"], dict):
                raise ValueError("settings/assets")
            record = self._from_payload(payload)
            if record.generation != generation:
                raise ValueError("generation")
            return record
        except (KeyError, TypeError, ValueError, ProjectStoreError) as exc:
            if isinstance(exc, UnsafeProjectPathError):
                raise
            raise MalformedProjectError("Invalid project state") from exc

    def _cleanup_project(self, identifier: str) -> None:
        try:
            self._storage.secure.remove_tree(self._storage.secure.component_dir, identifier)
        except StorageMissingError:
            pass

    def _cleanup_generation(self, name: str, identifier: str) -> None:
        try:
            with self._storage.secure.open_directory(
                self._storage.secure.component_dir, identifier
            ) as project:
                with self._storage.secure.open_directory(
                    project, self.generations_directory
                ) as generations:
                    self._storage.secure.remove_tree(generations, name)
        except StorageMissingError:
            pass

    @staticmethod
    def _from_payload(payload: dict[str, Any]) -> ProjectRecord:
        settings = dict(payload["settings"])
        if payload["project_type"] == "keychain":
            settings.setdefault("safe_web_mm", 2.0)
        return ProjectRecord(
            str(payload["id"]),
            str(payload["project_type"]),
            str(payload["prompt"]),
            str(payload["style"]),
            settings,
            tuple(dict(item) for item in payload.get("resolved_characters", [])),
            dict(payload["assets"]),
            int(payload["generation"]),
            str(payload["created_at"]),
            str(payload["updated_at"]),
        )

    def _payload(self, record: ProjectRecord) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "id": record.id,
            "project_type": record.project_type,
            "prompt": record.prompt,
            "style": record.style,
            "settings": dict(record.settings),
            "resolved_characters": [dict(item) for item in record.resolved_characters],
            "assets": dict(record.assets),
            "generation": record.generation,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }

    @staticmethod
    def _now() -> str:
        from datetime import UTC, datetime

        return datetime.now(UTC).isoformat()
