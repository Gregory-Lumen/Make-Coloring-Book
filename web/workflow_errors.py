"""Public errors raised by the project workflow."""

from __future__ import annotations


class WorkflowError(ValueError):
    """Raised when a project cannot be generated or rebuilt."""
