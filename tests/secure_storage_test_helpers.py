from contour import ContourResult
from project_store import ProjectStore


def _contour() -> ContourResult:
    return ContourResult(
        10,
        10,
        "alpha",
        ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)),
        b"mask",
    )


def _commit(
    store: ProjectStore,
    identifier: str,
    artwork: bytes,
    *,
    candidate=None,
) -> None:
    store.commit_generation(
        identifier,
        artwork=artwork,
        contour=_contour(),
        pdf=b"pdf",
        preview_png=b"preview",
        preview_svg="<svg/>",
        resolved_characters=(),
        candidate=candidate,
    )
