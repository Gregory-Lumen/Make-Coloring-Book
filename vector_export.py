"""Self-contained SVG and multi-page vector PDF export."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from html import escape
from io import BytesIO

from PIL import Image

from geometry import FootGeometry, KeychainGeometry, StandeeGeometry
from layout import A4Page, LayoutPiece, LayoutResult
from pdf_export import export_layout_pdf
from svg_preview import _path_points, _rasterize_svg_preview, svg_to_png
from vector_export_errors import (
    CorruptArtworkError,
    VectorExportDependencyError,
    VectorExportError,
)


@dataclass(frozen=True)
class VectorExportResult:
    pdf_bytes: bytes
    svg_pages: tuple[str, ...]

    @property
    def pdf(self) -> bytes:
        return self.pdf_bytes

    def preview_pngs(self) -> tuple[bytes, ...]:
        return tuple(svg_to_png(svg) for svg in self.svg_pages)


def _image_uri(image_bytes: bytes | bytearray | memoryview) -> str:
    data = bytes(image_bytes)
    try:
        with Image.open(BytesIO(data)) as image:
            image.verify()
        with Image.open(BytesIO(data)) as image:
            image.load()
            image_format = image.format or "PNG"
    except Exception as exc:
        raise CorruptArtworkError("Artwork is not a readable image") from exc
    if image_format.lower() not in {"png", "jpeg", "jpg", "webp"}:
        raise CorruptArtworkError("Artwork must be a PNG, JPEG, or WebP image")
    mime = "jpeg" if image_format.lower() in {"jpeg", "jpg"} else image_format.lower()
    return f"data:image/{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _text(x: float, y: float, content: str, size: float = 3.4) -> str:
    return (
        f'<text x="{x:.3f}" y="{y:.3f}" font-family="Arial,sans-serif" '
        f'font-size="{size:.2f}" fill="#111">{escape(content)}</text>'
    )


def _cut_path(path: str, *, fill: str = "none") -> str:
    return (
        f'<path d="{path}" fill="{fill}" stroke="#111" stroke-width="0.6" '
        'stroke-linejoin="round"/>'
    )


def _foot_svg(piece: LayoutPiece, foot: FootGeometry) -> str:
    x, y = piece.x_mm, piece.y_mm
    outline = " ".join(
        f"{'M' if index == 0 else 'L'} {x + px:.3f} {y + py:.3f}"
        for index, (px, py) in enumerate(foot.outline)
    ) + " Z"
    slot = foot.slot
    slot_path = (
        f"M {x + slot.left_mm:.3f} {y:.3f} "
        f"L {x + slot.right_mm:.3f} {y:.3f} "
        f"L {x + slot.right_mm:.3f} {y + slot.depth_mm:.3f} "
        f"L {x + slot.left_mm:.3f} {y + slot.depth_mm:.3f} Z"
    )
    return _cut_path(outline) + _cut_path(slot_path, fill="white")


def _body_svg(
    piece: LayoutPiece, geometry: StandeeGeometry, artwork_uri: str | None, clip_id: str
) -> str:
    x, y = piece.x_mm, piece.y_mm
    contour_path = geometry.contour.svg_path(x, y)
    parts = [
        f'<clipPath id="{clip_id}"><path d="{contour_path}"/></clipPath>',
    ]
    if artwork_uri is not None:
        parts.append(
            f'<image href="{artwork_uri}" x="{x:.3f}" y="{y:.3f}" '
            f'width="{geometry.contour.width_mm:.3f}" height="{geometry.contour.height_mm:.3f}" '
            f'preserveAspectRatio="none" clip-path="url(#{clip_id})"/>'
        )
    parts.append(_cut_path(contour_path))
    for slot in geometry.slots:
        slot_path = (
            f"M {x + slot.left_mm:.3f} {y + geometry.contour.height_mm - slot.depth_mm:.3f} "
            f"L {x + slot.right_mm:.3f} {y + geometry.contour.height_mm - slot.depth_mm:.3f} "
            f"L {x + slot.right_mm:.3f} {y + geometry.contour.height_mm:.3f} "
            f"L {x + slot.left_mm:.3f} {y + geometry.contour.height_mm:.3f} Z"
        )
        parts.append(_cut_path(slot_path, fill="white"))
    return "".join(parts)


def _keychain_svg(piece: LayoutPiece, geometry: KeychainGeometry, artwork_uri: str | None, clip_id: str) -> str:
    x, y = piece.x_mm, piece.y_mm
    cut_path = geometry.cut_contour.svg_path(x, y)
    artwork_path = geometry.artwork_contour.svg_path(
        x + geometry.artwork_offset_mm[0],
        y + geometry.artwork_offset_mm[1],
    )
    parts = [f'<clipPath id="{clip_id}"><path d="{artwork_path}"/></clipPath>']
    if artwork_uri is not None:
        parts.append(
            f'<image href="{artwork_uri}" '
            f'x="{x + geometry.artwork_offset_mm[0]:.3f}" '
            f'y="{y + geometry.artwork_offset_mm[1]:.3f}" '
            f'width="{geometry.artwork_width_mm:.3f}" '
            f'height="{geometry.artwork_height_mm:.3f}" '
            f'preserveAspectRatio="none" clip-path="url(#{clip_id})"/>'
        )
    parts.append(_cut_path(cut_path))
    hole = geometry.hole
    parts.append(
        f'<circle cx="{x + hole.center_mm[0]:.3f}" cy="{y + hole.center_mm[1]:.3f}" '
        f'r="{hole.radius_mm:.3f}" fill="white" stroke="#111" stroke-width="0.6"/>'
    )
    return "".join(parts)


def render_page_svg(
    page: A4Page,
    *,
    artwork_bytes: bytes | bytearray | memoryview | None = None,
    page_number: int = 1,
    page_count: int = 1,
) -> str:
    """Render one page in millimetres with a matching millimetre viewBox."""
    artwork_uri = _image_uri(artwork_bytes) if artwork_bytes is not None else None
    elements = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{page.width_mm:g}mm" '
        f'height="{page.height_mm:g}mm" viewBox="0 0 {page.width_mm:g} {page.height_mm:g}">',
        f'<rect width="{page.width_mm:g}" height="{page.height_mm:g}" fill="white"/>',
        _text(page.width_mm / 2 - 22, 5.5, "PRINT AT 100% — DO NOT SCALE", 3.1),
    ]
    for index, piece in enumerate(page.pieces):
        geometry = piece.geometry
        clip_id = f"piece-{page_number}-{index}"
        if piece.kind == "body":
            elements.append(_body_svg(piece, geometry, artwork_uri, clip_id))
        elif piece.kind == "keychain":
            elements.append(_keychain_svg(piece, geometry, artwork_uri, clip_id))
            elements.append(
                _text(
                    piece.x_mm,
                    piece.y_mm + geometry.finished_height_mm + 4,
                    (
                        f"Artwork width {geometry.artwork_width_mm:g} mm × "
                        f"height {geometry.artwork_height_mm:g} mm; finished "
                        f"width {geometry.finished_width_mm:g} mm × height {geometry.finished_height_mm:g} mm; tab extension {geometry.extension_height_mm:g} mm"
                    ),
                    2.8,
                )
            )
        elif piece.kind == "foot":
            elements.append(_foot_svg(piece, geometry))
        else:
            raise VectorExportError(f"Unsupported layout piece kind: {piece.kind}")
        elements.append(_text(piece.x_mm, piece.y_mm - 2, piece.label, 3.2))

    calibration_x = page.width_mm - page.width_mm / 4
    calibration_y = page.height_mm - 8
    elements.append(
        f'<path d="M {calibration_x:.3f} {calibration_y:.3f} '
        f'L {calibration_x + 20:.3f} {calibration_y:.3f}" fill="none" '
        'stroke="#555" stroke-width="0.35"/>'
    )
    elements.append(_text(calibration_x, calibration_y - 1.5, "20 mm calibration", 2.5))
    elements.append(_text(10, page.height_mm - 3, f"Page {page_number} of {page_count}", 2.6))
    elements.append("</svg>")
    return "".join(elements)


def svg_to_pdf(svg: str) -> bytes:
    try:
        import cairosvg
    except (ImportError, OSError) as exc:
        raise VectorExportDependencyError(
            "CairoSVG is required for vector PDF export"
        ) from exc
    try:
        return cairosvg.svg2pdf(bytestring=svg.encode("utf-8"))
    except Exception as exc:
        raise VectorExportError("CairoSVG could not convert the SVG to PDF") from exc


def export_pdf(
    layout: LayoutResult,
    *,
    artwork_bytes: bytes | bytearray | memoryview | None = None,
) -> bytes:
    """Export every page as one PDF while retaining SVG-equivalent cut vectors."""
    return export_layout_pdf(layout, bytes(artwork_bytes) if artwork_bytes is not None else None)


def export_layout(
    layout: LayoutResult,
    *,
    artwork_bytes: bytes | bytearray | memoryview | None = None,
) -> VectorExportResult:
    svg_pages = tuple(
        render_page_svg(
            page,
            artwork_bytes=artwork_bytes,
            page_number=index,
            page_count=layout.page_count,
        )
        for index, page in enumerate(layout.pages, 1)
    )
    return VectorExportResult(
        export_layout_pdf(
            layout, bytes(artwork_bytes) if artwork_bytes is not None else None
        ),
        svg_pages,
    )
export_to_pdf = export_pdf; generate_svg = render_page_svg
