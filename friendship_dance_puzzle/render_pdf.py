"""Deterministic, physically scaled ReportLab publication."""

from __future__ import annotations

from io import BytesIO
from importlib.resources import files
import json
import os
from pathlib import Path
from typing import Any

from .dimensions import (
    A4_PORTRAIT_HEIGHT_MM,
    A4_PORTRAIT_WIDTH_MM,
    FIGURE_HEIGHT_PX,
    FIGURE_WIDTH_PX,
    PIECE_AREA_HEIGHT_MM,
    PIECE_AREA_WIDTH_MM,
    PIECE_FOOTER_MM,
    PIECE_SIDE_MARGIN_MM,
)
from .poster import INSTRUCTION_TEXTS, PosterComposition, caption_rects
from .render_preview import CubicPath, OverlayReview, Piece

MM = 72.0 / 25.4
A4_PORTRAIT = (
    A4_PORTRAIT_WIDTH_MM * MM,
    A4_PORTRAIT_HEIGHT_MM * MM,
)
FIXED_TITLE = "Friendship Dance - Reference and Cut Pages"
FONT_REGULAR = "AtkinsonHyperlegible"
FONT_BOLD = "Fredoka"
CALIBRATION_LENGTH_POINTS = 50.0 * MM


def _reportlab() -> tuple[Any, Any, Any]:
    try:
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.pdfbase.pdfmetrics import stringWidth
    except ImportError as error:
        raise RuntimeError(
            "ReportLab is required to publish the Friendship Dance PDF"
        ) from error
    font_dir = files("friendship_dance_puzzle").joinpath("data", "fonts")
    regular = font_dir.joinpath("AtkinsonHyperlegible-Regular.ttf")
    bold = font_dir.joinpath("Fredoka-Variable.ttf")
    if not regular.is_file() or not bold.is_file():
        raise RuntimeError("tracked Friendship Dance fonts are missing")
    pdfmetrics.registerFont(TTFont(FONT_REGULAR, str(regular)))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, str(bold)))
    return Canvas, ImageReader, stringWidth


def _text(
    canvas: Any,
    x: float,
    y: float,
    text: str,
    size: float = 9,
    *,
    bold: bool = False,
) -> None:
    canvas.setFillColorRGB(0, 0, 0)
    canvas.setFont(FONT_BOLD if bold else FONT_REGULAR, size)
    canvas.drawString(x, y, text)


def _page_background(canvas: Any) -> None:
    canvas.setFillColorRGB(1, 1, 1)
    canvas.rect(0, 0, *A4_PORTRAIT, stroke=0, fill=1)


def _north_arrow(canvas: Any, x: float, y: float, size: float = 7 * MM) -> None:
    canvas.setStrokeColorRGB(0, 0, 0)
    canvas.setFillColorRGB(0, 0, 0)
    canvas.setLineWidth(0.35 * MM)
    canvas.line(x, y, x, y + size)
    canvas.line(x, y + size, x - 1.5 * MM, y + size - 2.5 * MM)
    canvas.line(x, y + size, x + 1.5 * MM, y + size - 2.5 * MM)
    _text(canvas, x - 1.2 * MM, y + size + MM, "N", 7, bold=True)


def _scale_bar(canvas: Any, x: float, y: float) -> None:
    canvas.setStrokeColorRGB(0, 0, 0)
    canvas.setLineWidth(0.7 * MM)
    canvas.line(x, y, x + CALIBRATION_LENGTH_POINTS, y)
    canvas.setLineWidth(0.35 * MM)
    canvas.line(x, y - MM, x, y + MM)
    canvas.line(
        x + CALIBRATION_LENGTH_POINTS,
        y - MM,
        x + CALIBRATION_LENGTH_POINTS,
        y + MM,
    )
    _text(canvas, x, y - 3.5 * MM, "50 mm", 7)


def _piece_origin(
    piece: Piece, coordinate_scale: float
) -> tuple[float, float, tuple[float, float, float, float]]:
    bounds = piece.path.bounds()
    width = (bounds[2] - bounds[0]) * coordinate_scale
    height = (bounds[3] - bounds[1]) * coordinate_scale
    if width > PIECE_AREA_WIDTH_MM or height > PIECE_AREA_HEIGHT_MM:
        raise ValueError(
            f"{piece.piece_id} does not fit the annotated portrait A4 envelope"
        )
    x = (
        PIECE_SIDE_MARGIN_MM * MM
        + (PIECE_AREA_WIDTH_MM - width) * MM / 2
    )
    y = PIECE_FOOTER_MM * MM + (PIECE_AREA_HEIGHT_MM - height) * MM / 2
    return x, y, bounds


def _page_point(
    x: float,
    y: float,
    origin_x: float,
    origin_y: float,
    bounds: tuple[float, float, float, float],
    coordinate_scale: float,
) -> tuple[float, float]:
    return (
        origin_x + (x - bounds[0]) * coordinate_scale * MM,
        origin_y + (bounds[3] - y) * coordinate_scale * MM,
    )


def _pdf_path(
    canvas: Any,
    path: CubicPath,
    origin_x: float,
    origin_y: float,
    bounds: tuple[float, float, float, float],
    coordinate_scale: float,
) -> Any:
    result = canvas.beginPath()
    for command in path.commands:
        operation = command[0]
        values = command[1:]
        points = [
            _page_point(
                float(values[index]),
                float(values[index + 1]),
                origin_x,
                origin_y,
                bounds,
                coordinate_scale,
            )
            for index in range(0, len(values), 2)
        ]
        if operation == "M":
            result.moveTo(*points[0])
        elif operation == "L":
            result.lineTo(*points[0])
        elif operation == "C":
            result.curveTo(*(coordinate for point in points for coordinate in point))
        elif operation == "Z":
            result.close()
    return result


def _overlaps(
    left: tuple[float, float, float, float],
    right: tuple[float, float, float, float],
) -> bool:
    return (
        min(left[2], right[2]) > max(left[0], right[0])
        and min(left[3], right[3]) > max(left[1], right[1])
    )


def _scene_text(
    canvas: Any,
    x_mm: float,
    y_mm: float,
    text: str,
    size_mm: float,
    origin_x: float,
    origin_y: float,
    bounds: tuple[float, float, float, float],
    string_width: Any,
    coordinate_scale: float,
    *,
    bold: bool = False,
    centered: bool = False,
) -> None:
    x, y = _page_point(x_mm, y_mm, origin_x, origin_y, bounds, coordinate_scale)
    size = size_mm * coordinate_scale * MM
    font = FONT_BOLD if bold else FONT_REGULAR
    if centered:
        x -= string_width(text, font, size) / 2
    canvas.setFillColorRGB(0, 0, 0)
    canvas.setFont(font, size)
    canvas.drawString(x, y, text)


def _scene_vertical_text(
    canvas: Any,
    x_mm: float,
    y_mm: float,
    text: str,
    size_mm: float,
    rotation: int,
    origin_x: float,
    origin_y: float,
    bounds: tuple[float, float, float, float],
    coordinate_scale: float,
) -> None:
    x, y = _page_point(x_mm, y_mm, origin_x, origin_y, bounds, coordinate_scale)
    canvas.saveState()
    canvas.translate(x, y)
    canvas.rotate(rotation)
    canvas.setFillColorRGB(0, 0, 0)
    canvas.setFont(FONT_REGULAR, size_mm * coordinate_scale * MM)
    canvas.drawCentredString(0, 0, text)
    canvas.restoreState()


def _draw_poster(
    canvas: Any,
    composition: PosterComposition,
    image_readers: dict[int, Any],
    origin_x: float,
    origin_y: float,
    bounds: tuple[float, float, float, float],
    string_width: Any,
    coordinate_scale: float,
) -> None:
    point = lambda x, y: _page_point(
        x, y, origin_x, origin_y, bounds, coordinate_scale
    )
    canvas.setStrokeColorRGB(0, 0, 0)
    canvas.setLineWidth(0.7 * coordinate_scale * MM)
    _scene_text(
        canvas, composition.geometry.size.width_mm / 2, 130.0, "Friendship Dance!", 120.0,
        origin_x, origin_y, bounds, string_width, coordinate_scale,
        bold=True, centered=True,
    )
    for _, text, rect, rotation in INSTRUCTION_TEXTS:
        _scene_vertical_text(
            canvas,
            rect.x_mm + rect.width_mm / 2,
            rect.y_mm + rect.height_mm / 2,
            text,
            18.0,
            rotation,
            origin_x,
            origin_y,
            bounds,
            coordinate_scale,
        )
    assets = {asset.occurrence: asset for asset in composition.assets}
    for placement in composition.geometry.figures:
        rect = placement.rect
        rect_bounds = (rect.x_mm, rect.y_mm, rect.right_mm, rect.bottom_mm)
        if _overlaps(bounds, rect_bounds):
            asset = assets[placement.display_occurrence]
            source_ratio = FIGURE_WIDTH_PX / FIGURE_HEIGHT_PX
            draw_height = min(rect.height_mm, rect.width_mm / source_ratio)
            draw_width = draw_height * source_ratio
            draw_x = rect.x_mm + (rect.width_mm - draw_width) / 2
            draw_y = rect.y_mm + (rect.height_mm - draw_height) / 2
            x, bottom = point(draw_x, draw_y + draw_height)
            canvas.drawImage(
                image_readers[asset.occurrence],
                x,
                bottom,
                width=draw_width * coordinate_scale * MM,
                height=draw_height * coordinate_scale * MM,
                preserveAspectRatio=False,
                mask=None,
            )
        number_rect, label_rect = caption_rects(
            placement, composition.geometry.center_seam_mm
        )
        _scene_text(
            canvas,
            (number_rect.x_mm + label_rect.right_mm) / 2,
            number_rect.y_mm + 30,
            placement.caption,
            36.0,
            origin_x,
            origin_y,
            bounds,
            string_width,
            coordinate_scale,
            centered=True,
        )


def _reference_page(canvas: Any, review: OverlayReview, image_reader: Any) -> None:
    _page_background(canvas)
    width, height = review.poster.size
    available_width = A4_PORTRAIT[0] - 20 * MM
    available_height = A4_PORTRAIT[1] - 24 * MM
    scale = min(available_width / width, available_height / height)
    x = (A4_PORTRAIT[0] - width * scale) / 2
    y = (A4_PORTRAIT[1] - height * scale) / 2
    _text(
        canvas, 10 * MM, A4_PORTRAIT[1] - 7 * MM,
        "Friendship Dance reference overlay", 13, bold=True,
    )
    canvas.drawImage(
        image_reader(BytesIO(review.overlay_png)),
        x,
        y,
        width=width * scale,
        height=height * scale,
        preserveAspectRatio=True,
        mask=None,
    )
    _text(
        canvas, 10 * MM, 5 * MM,
        "REFERENCE - NOT TO SCALE - DO NOT CUT", 9, bold=True,
    )
    _text(canvas, 115 * MM, 5 * MM, f"Digest {review.digest}", 6)


def _piece_page(
    canvas: Any,
    review: OverlayReview,
    composition: PosterComposition,
    piece: Piece,
    image_readers: dict[int, Any],
    string_width: Any,
    number: int,
    coordinate_scale: float,
) -> None:
    _page_background(canvas)
    origin_x, origin_y, bounds = _piece_origin(piece, coordinate_scale)
    canvas.saveState()
    clip = _pdf_path(
        canvas, piece.path, origin_x, origin_y, bounds, coordinate_scale
    )
    canvas.clipPath(clip, stroke=0, fill=0)
    _draw_poster(
        canvas,
        composition,
        image_readers,
        origin_x,
        origin_y,
        bounds,
        string_width,
        coordinate_scale,
    )
    canvas.restoreState()
    cut = _pdf_path(
        canvas, piece.path, origin_x, origin_y, bounds, coordinate_scale
    )
    canvas.setStrokeColorRGB(0, 0, 0)
    canvas.setLineWidth(0.25 * MM)
    canvas.drawPath(cut, stroke=1, fill=0)
    _text(
        canvas, 5 * MM, A4_PORTRAIT[1] - 6 * MM,
        f"Piece {number:02d}/30  {piece.piece_id}", 11, bold=True,
    )
    _north_arrow(
        canvas,
        A4_PORTRAIT[0] - 10 * MM,
        A4_PORTRAIT[1] - 9 * MM,
        5 * MM,
    )
    _scale_bar(canvas, 5 * MM, 6 * MM)
    _text(
        canvas, 62 * MM, 6 * MM,
        f"WASTE {piece.piece_id}  |  PRINT AT 100%  |  VECTOR CUT PATH", 7,
        bold=True,
    )


def _prepare(canvas_type: Any) -> tuple[Any, BytesIO]:
    stream = BytesIO()
    canvas = canvas_type(
        stream, pagesize=A4_PORTRAIT, pageCompression=0, invariant=1
    )
    canvas.setTitle(FIXED_TITLE)
    canvas.setAuthor("Friendship Dance")
    canvas.setSubject("Reference overlay and physical cubic cut paths")
    canvas.setCreator("friendship_dance_puzzle")
    canvas.setProducer("friendship_dance_puzzle")
    canvas.setKeywords("friendship,dance,reference,cut-path")
    canvas.setLineCap(1)
    canvas.setLineJoin(1)
    return canvas, stream


def build_pdf(
    review: OverlayReview,
    composition: PosterComposition,
    *,
    destination: str | os.PathLike[str] | None = None,
) -> bytes | Path:
    """Build one deterministic 31-page portrait A4 PDF at one physical scale."""
    if not isinstance(review, OverlayReview):
        raise TypeError("review must be an approved OverlayReview")
    if not isinstance(composition, PosterComposition):
        raise TypeError("composition must be an approved PosterComposition")
    expected_size = (
        round(composition.geometry.size.width_mm),
        round(composition.geometry.size.height_mm),
    )
    if review.poster.size != expected_size:
        raise ValueError("review poster and approved composition dimensions differ")
    try:
        report = json.loads(review.geometry_report)
        coordinate_scale = float(
            report["physical_metrics"]["common_scale_mm_per_unit"]
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise ValueError("review geometry report lacks a common physical scale") from error
    if not 0 < coordinate_scale <= 1:
        raise ValueError("review geometry scale must be within (0, 1]")
    Canvas, ImageReader, string_width = _reportlab()
    canvas, stream = _prepare(Canvas)
    image_readers = {
        asset.occurrence: ImageReader(BytesIO(asset.data))
        for asset in composition.assets
    }
    _reference_page(canvas, review, ImageReader)
    canvas.showPage()
    ordered = sorted(
        review.pieces, key=lambda item: (item.row, item.column, item.piece_id)
    )
    for number, piece in enumerate(ordered, 1):
        _piece_page(
            canvas,
            review,
            composition,
            piece,
            image_readers,
            string_width,
            number,
            coordinate_scale,
        )
        canvas.showPage()
    canvas.save()
    result = stream.getvalue()
    if destination is None:
        return result
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name("." + target.name + ".tmp")
    try:
        temporary.write_bytes(result)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()
    return target


def render_pdf(
    destination: str | os.PathLike[str],
    *,
    review: OverlayReview,
    composition: PosterComposition,
) -> Path:
    result = build_pdf(review, composition, destination=destination)
    if not isinstance(result, Path):
        raise RuntimeError("PDF publication did not return its destination")
    return result
