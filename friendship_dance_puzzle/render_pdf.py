"""Fixed, black-and-white ReportLab publication for Friendship Dance."""
from __future__ import annotations

from io import BytesIO
from importlib.resources import files
import os
from pathlib import Path
from typing import Any

from .render_preview import CubicPath, OverlayReview, Piece, make_overlay_review

A4_LANDSCAPE = (841.8897638, 595.2755906)
PAGE_MARGIN = 28.3464567
MM = 72.0 / 25.4
FIXED_TITLE = "Friendship Dance - Reference and Cut Pages"
FONT_REGULAR = "AtkinsonHyperlegible"
FONT_BOLD = "Fredoka"


def _reportlab() -> tuple[Any, Any, Any]:
    try:
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.pdfbase.pdfmetrics import stringWidth
    except ImportError as error:
        raise RuntimeError("ReportLab is required to publish the Friendship Dance PDF") from error
    font_dir = files("friendship_dance_puzzle").joinpath("data", "fonts")
    regular = font_dir.joinpath("AtkinsonHyperlegible-Regular.ttf")
    bold = font_dir.joinpath("Fredoka-Variable.ttf")
    if not regular.is_file() or not bold.is_file():
        raise RuntimeError("tracked Friendship Dance fonts are missing")
    pdfmetrics.registerFont(TTFont(FONT_REGULAR, str(regular)))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, str(bold)))
    return Canvas, ImageReader, stringWidth


def _pdf_path(canvas: Any, path: CubicPath, height: float) -> Any:
    del height
    result = canvas.beginPath()
    for command in path.commands:
        op = command[0]
        if op == "M":
            result.moveTo(float(command[1]), float(command[2]))
        elif op == "L":
            result.lineTo(float(command[1]), float(command[2]))
        elif op == "C":
            result.curveTo(*(float(command[i]) for i in range(1, 7)))
        elif op == "Z":
            result.close()
    return result


def _image_box(width: int, height: int, page: tuple[float, float]) -> tuple[float, float, float]:
    available_w = page[0] - 2 * PAGE_MARGIN
    available_h = page[1] - 2 * PAGE_MARGIN - 42
    scale = min(available_w / width, available_h / height)
    return PAGE_MARGIN, PAGE_MARGIN + 42, scale


def _text(canvas: Any, x: float, y: float, text: str, size: float = 9,
          bold: bool = False) -> None:
    canvas.setFillColorRGB(0, 0, 0)
    canvas.setFont(FONT_BOLD if bold else FONT_REGULAR, size)
    canvas.drawString(x, y, text)


def _north_arrow(canvas: Any, x: float, y: float, size: float = 20) -> None:
    canvas.setStrokeColorRGB(0, 0, 0)
    canvas.setFillColorRGB(0, 0, 0)
    canvas.setLineWidth(1)
    canvas.line(x, y, x, y + size)
    canvas.line(x, y + size, x - 4, y + size - 7)
    canvas.line(x, y + size, x + 4, y + size - 7)
    _text(canvas, x - 3, y + size + 4, "N", 8, True)


def _scale_bar(canvas: Any, x: float, y: float, scale: float) -> None:
    length = 50 * MM * scale
    canvas.setStrokeColorRGB(0, 0, 0)
    canvas.setLineWidth(2)
    canvas.line(x, y, x + length, y)
    canvas.setLineWidth(1)
    canvas.line(x, y - 3, x, y + 3)
    canvas.line(x + length, y - 3, x + length, y + 3)
    _text(canvas, x, y - 14, "50mm (50 mm)", 8)


def _prepare(canvas_type: Any) -> Any:
    stream = BytesIO()
    canvas = canvas_type(stream, pagesize=A4_LANDSCAPE, pageCompression=0,
                         invariant=1)
    canvas.setTitle(FIXED_TITLE)
    canvas.setAuthor("Friendship Dance")
    canvas.setSubject("Reference overlay and cubic cut paths")
    canvas.setCreator("friendship_dance_puzzle")
    canvas.setProducer("friendship_dance_puzzle")
    canvas.setKeywords("friendship,dance,reference,cut-path")
    canvas.setLineCap(1)
    canvas.setLineJoin(1)
    canvas.setFillColorRGB(0, 0, 0)
    canvas.setStrokeColorRGB(0, 0, 0)
    return canvas, stream


def _reference_page(canvas: Any, review: OverlayReview, image_reader: Any) -> None:
    width, height = review.poster.size
    x, y, scale = _image_box(width, height, A4_LANDSCAPE)
    _text(canvas, PAGE_MARGIN, A4_LANDSCAPE[1] - 22, "Friendship Dance reference overlay", 13, True)
    _text(canvas, PAGE_MARGIN, 18,
          "REFERENCE - NOT TO SCALE - DO NOT CUT", 9, True)
    image = image_reader(BytesIO(review.overlay_png))
    canvas.drawImage(image, x, y, width=width * scale, height=height * scale,
                     preserveAspectRatio=True, mask="auto")
    _north_arrow(canvas, A4_LANDSCAPE[0] - 55, A4_LANDSCAPE[1] - 88)
    _scale_bar(canvas, A4_LANDSCAPE[0] - 150, 32, scale)
    _text(canvas, A4_LANDSCAPE[0] - 390, 18, f"Digest {review.digest}", 6)
    _text(canvas, x, y + height * scale + 6,
          f"Poster {width} x {height}px | geometry {review.geometry_digest[:12]}", 7)


def _piece_page(canvas: Any, review: OverlayReview, piece: Piece,
                image_reader: Any, number: int) -> None:
    width, height = review.poster.size
    x, y, scale = _image_box(width, height, A4_LANDSCAPE)
    canvas.saveState()
    canvas.translate(x, y + height * scale)
    canvas.scale(scale, -scale)
    clip = _pdf_path(canvas, piece.path, height)
    canvas.clipPath(clip, stroke=0, fill=0)
    canvas.drawImage(image_reader(review.poster), 0, 0, width=width, height=height,
                     preserveAspectRatio=False, mask="auto")
    canvas.restoreState()
    canvas.saveState()
    canvas.translate(x, y + height * scale)
    canvas.scale(scale, -scale)
    cut = _pdf_path(canvas, piece.path, height)
    canvas.setLineWidth(0.7 / max(scale, 0.01))
    canvas.setStrokeColorRGB(0, 0, 0)
    canvas.drawPath(cut, stroke=1, fill=0)
    canvas.restoreState()
    _text(canvas, PAGE_MARGIN, A4_LANDSCAPE[1] - 22,
          f"Piece {number:02d}/30  {piece.piece_id}", 12, True)
    _text(canvas, PAGE_MARGIN, 18,
          "PRINT AT 100%   |   CALIBRATE: 50mm   |   VECTOR CUT PATH", 8, True)
    _north_arrow(canvas, A4_LANDSCAPE[0] - 55, A4_LANDSCAPE[1] - 88)
    _scale_bar(canvas, A4_LANDSCAPE[0] - 150, 32, scale)
    bounds = piece.path.bounds()
    waste = f"{piece.waste:g}" if piece.waste else "0"
    _text(canvas, A4_LANDSCAPE[0] - 260, 18,
          f"Waste {waste} | bounds {bounds[2] - bounds[0]:g}x{bounds[3] - bounds[1]:g}", 7)


def build_pdf(
    review: OverlayReview | None = None, destination: str | os.PathLike[str] | None = None,
    *, poster: Any = None, pieces: Any = None, fixture: Any = None,
) -> bytes | Path:
    """Build one deterministic 31-page landscape A4 PDF."""
    if not isinstance(review, OverlayReview) and isinstance(destination, OverlayReview):
        review, destination = destination, review  # type: ignore[assignment]
    review = review or make_overlay_review(poster, pieces, fixture=fixture)
    Canvas, image_reader, _ = _reportlab()
    canvas, stream = _prepare(Canvas)
    _reference_page(canvas, review, image_reader)
    canvas.showPage()
    for number, piece in enumerate(
            sorted(review.pieces, key=lambda item: (item.row, item.column, item.piece_id)), 1):
        _piece_page(canvas, review, piece, image_reader, number)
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
    destination: str | os.PathLike[str], review: OverlayReview | None = None, *,
    poster: Any = None, pieces: Any = None, fixture: Any = None,
) -> Path:
    if isinstance(destination, OverlayReview):
        destination, review = review, destination  # type: ignore[assignment]
    if destination is None:
        raise ValueError("a PDF destination is required")
    return build_pdf(review, destination, poster=poster, pieces=pieces, fixture=fixture)  # type: ignore[return-value]


render_friendship_dance_pdf = render_pdf
write_pdf = render_pdf
publish_pdf = render_pdf
