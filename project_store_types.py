"""Public project-store records and operation errors."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class ProjectStoreError(ValueError):
    """Base error for project persistence failures."""


class ProjectNotFoundError(ProjectStoreError):
    """Raised when a project ID does not exist."""


class MalformedProjectError(ProjectStoreError):
    """Raised when a project directory cannot be safely loaded."""


class UnsafeProjectPathError(MalformedProjectError):
    """Raised when a project path is linked or escapes its store root."""


class ProjectAlreadyExistsError(ProjectStoreError):
    """Raised when a project ID would replace an existing project."""


@dataclass(frozen=True)
class ProjectRecord:
    """Project inputs and generation metadata; binary data lives beside it."""

    id: str
    project_type: str
    prompt: str
    style: str
    settings: dict[str, Any]
    resolved_characters: tuple[dict[str, str], ...]
    assets: dict[str, str]
    generation: int
    created_at: str
    updated_at: str
