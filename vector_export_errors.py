"""Stable public error types shared by vector export components."""


class VectorExportError(ValueError):
    """Base error for SVG/PDF export failures."""


class CorruptArtworkError(VectorExportError):
    """Raised when embedded line artwork is not a readable image."""


class VectorExportDependencyError(VectorExportError):
    """Raised when the installed vector conversion dependency is unavailable."""
