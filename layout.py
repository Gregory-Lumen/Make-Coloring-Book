"""Exact-size A4 page layout for measured cut pieces."""

from __future__ import annotations

from dataclasses import dataclass, field

from geometry import (
    A4_PRINT_MARGIN_MM,
    A4_HEIGHT_MM,
    A4_WIDTH_MM,
    KeychainGeometry,
    StandeeGeometry,
)


class LayoutError(ValueError):
    """Base error for pieces that cannot be laid out at 1:1 scale."""


class BodyOverflowError(LayoutError):
    """Raised when the body cannot fit wholly on one A4 page."""


class AccessoryOverflowError(LayoutError):
    """Raised when an individual accessory cannot fit on any A4 page."""


@dataclass(frozen=True)
class LayoutPiece:
    label: str
    kind: str
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    geometry: object
    artwork_bytes: bytes | None = None

    @property
    def artwork_bounds_mm(self):
        return getattr(self.geometry, "artwork_bounds", None)

    @property
    def artwork_bounds(self):
        return self.artwork_bounds_mm

    @property
    def artwork_clip_path(self):
        return getattr(self.geometry, "artwork_clip_path", None)

    @property
    def artwork_path(self):
        return self.artwork_clip_path

    @property
    def cut_path(self):
        return getattr(self.geometry, "cut_path", None)


@dataclass
class A4Page:
    orientation: str
    width_mm: float
    height_mm: float
    pieces: list[LayoutPiece] = field(default_factory=list)
    _next_x: float = 0.0
    _next_y: float = 0.0
    _row_height: float = 0.0


@dataclass(frozen=True)
class LayoutResult:
    pages: tuple[A4Page, ...]
    orientation: str
    margin_mm: float

    @property
    def page_count(self) -> int:
        return len(self.pages)


def _orientation_for_body(width: float, height: float, margin: float) -> str:
    fits_portrait = width <= A4_WIDTH_MM - 2 * margin and height <= A4_HEIGHT_MM - 2 * margin
    fits_landscape = width <= A4_HEIGHT_MM - 2 * margin and height <= A4_WIDTH_MM - 2 * margin
    if not fits_portrait and not fits_landscape:
        raise BodyOverflowError(
            f"Body {width:g} × {height:g} mm cannot fit on an A4 page "
            f"with {margin:g} mm margins"
        )
    return "portrait" if fits_portrait else "landscape"


def _new_page(orientation: str, margin: float) -> A4Page:
    if orientation == "portrait":
        width, height = A4_WIDTH_MM, A4_HEIGHT_MM
    else:
        width, height = A4_HEIGHT_MM, A4_WIDTH_MM
    return A4Page(
        orientation,
        width,
        height,
        _next_x=margin,
        _next_y=margin,
    )


def _place(
    page: A4Page,
    label: str,
    kind: str,
    width: float,
    height: float,
    geometry: object,
    margin: float,
    gap: float,
    artwork_bytes: bytes | None = None,
) -> bool:
    usable_width, usable_height = page.width_mm - margin, page.height_mm - margin
    if width > page.width_mm - 2 * margin or height > page.height_mm - 2 * margin:
        return False
    next_x = page._next_x
    next_y = page._next_y
    row_height = page._row_height
    if next_x + width > usable_width + 1e-7:
        next_x = margin
        next_y += row_height + gap
        row_height = 0
    if next_y + height > usable_height + 1e-7:
        return False
    page.pieces.append(
        LayoutPiece(
            label,
            kind,
            next_x,
            next_y,
            width,
            height,
            geometry,
            artwork_bytes,
        )
    )
    page._next_x = next_x + width + gap
    page._next_y = next_y
    page._row_height = max(row_height, height)
    return True


def layout_standee(
    geometry: StandeeGeometry, *, margin_mm: float = 10.0, gap_mm: float = 8.0
) -> LayoutResult:
    """Lay out the body first, then flow unscaled stand strips."""
    if margin_mm <= 0 or gap_mm < 0:
        raise LayoutError("Margins must be positive and gaps cannot be negative")
    orientation = _orientation_for_body(
        geometry.contour.width_mm, geometry.contour.height_mm, margin_mm
    )
    pages = [_new_page(orientation, margin_mm)]
    body = geometry.contour
    if not _place(
        pages[0],
        "Standee body",
        "body",
        body.width_mm,
        body.height_mm,
        geometry,
        margin_mm,
        gap_mm,
    ):
        raise BodyOverflowError("The standee body cannot fit wholly on one A4 page")

    for index, strip in enumerate(geometry.strips, 1):
        placed = False
        for page in pages:
            if _place(
                page,
                f"Stand {strip.stand_number} strip {strip.side}",
                "stand-strip",
                strip.width_mm,
                strip.height_mm,
                strip,
                margin_mm,
                gap_mm,
            ):
                placed = True
                break
        if not placed:
            page = _new_page(orientation, margin_mm)
            if not _place(
                page,
                f"Stand {strip.stand_number} strip {strip.side}",
                "stand-strip",
                strip.width_mm,
                strip.height_mm,
                strip,
                margin_mm,
                gap_mm,
            ):
                raise AccessoryOverflowError(
                    f"Stand strip {index} cannot fit on an A4 page"
                )
            pages.append(page)
    return LayoutResult(tuple(pages), orientation, margin_mm)


def layout_keychain(
    geometry: KeychainGeometry, *, margin_mm: float = A4_PRINT_MARGIN_MM
) -> LayoutResult:
    if margin_mm <= 0:
        raise LayoutError("Margins must be positive")
    orientation = _orientation_for_body(
        geometry.finished_width_mm, geometry.finished_height_mm, margin_mm
    )
    page = _new_page(orientation, margin_mm)
    if not _place(
        page,
        "Keychain",
        "keychain",
        geometry.finished_width_mm,
        geometry.finished_height_mm,
        geometry,
        margin_mm,
        0,
    ):
        raise BodyOverflowError("The keychain cannot fit wholly on an A4 page")
    return LayoutResult((page,), orientation, margin_mm)


def layout_projects(
    projects: list[
        tuple[str, StandeeGeometry | KeychainGeometry, bytes]
    ],
    *,
    margin_mm: float = A4_PRINT_MARGIN_MM,
    gap_mm: float = 8.0,
) -> LayoutResult:
    """Flow multiple projects across A4 pages without changing their scale."""
    if not projects:
        raise LayoutError("Select at least one project to print")
    if margin_mm <= 0 or gap_mm < 0:
        raise LayoutError("Margins must be positive and gaps cannot be negative")

    pieces: list[tuple[str, str, float, float, object, bytes | None]] = []
    for label, geometry, artwork in projects:
        if isinstance(geometry, KeychainGeometry):
            pieces.append(
                (
                    label,
                    "keychain",
                    geometry.finished_width_mm,
                    geometry.finished_height_mm,
                    geometry,
                    artwork,
                )
            )
            continue
        pieces.append(
            (
                f"{label} body",
                "body",
                geometry.contour.width_mm,
                geometry.contour.height_mm,
                geometry,
                artwork,
            )
        )
        pieces.extend(
            (
                f"{label} stand {strip.stand_number} strip {strip.side}",
                "stand-strip",
                strip.width_mm,
                strip.height_mm,
                strip,
                None,
            )
            for strip in geometry.strips
        )

    pages: list[A4Page] = []
    for label, kind, width, height, geometry, artwork in pieces:
        if any(
            _place(
                page,
                label,
                kind,
                width,
                height,
                geometry,
                margin_mm,
                gap_mm,
                artwork,
            )
            for page in pages
        ):
            continue
        orientation = _orientation_for_body(width, height, margin_mm)
        page = _new_page(orientation, margin_mm)
        if not _place(
            page,
            label,
            kind,
            width,
            height,
            geometry,
            margin_mm,
            gap_mm,
            artwork,
        ):
            raise BodyOverflowError(f"{label} cannot fit wholly on an A4 page")
        pages.append(page)

    orientations = {page.orientation for page in pages}
    orientation = orientations.pop() if len(orientations) == 1 else "mixed"
    return LayoutResult(tuple(pages), orientation, margin_mm)


def layout_geometry(
    geometry: StandeeGeometry | KeychainGeometry, *, margin_mm: float = 10.0
) -> LayoutResult:
    if isinstance(geometry, StandeeGeometry):
        return layout_standee(geometry, margin_mm=margin_mm)
    if isinstance(geometry, KeychainGeometry):
        return layout_keychain(geometry, margin_mm=margin_mm)
    raise LayoutError("Unsupported geometry result")


place_standee_on_a4 = layout_standee
