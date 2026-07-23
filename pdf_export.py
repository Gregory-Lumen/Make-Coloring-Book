"""Small dependency-free PDF writer for the measured SVG-equivalent geometry."""

from __future__ import annotations

import zlib
from io import BytesIO

from artwork_crop import decode_cropped_artwork
from geometry import KeychainGeometry, StandeeGeometry
from layout import LayoutResult

POINTS_PER_MM = 72 / 25.4


def _pdf_stream(dictionary: str, data: bytes) -> bytes:
    return f"<< {dictionary} /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream"


def _point_path(points, x_offset: float, y_offset: float) -> str:
    commands = []
    for index, (x, y) in enumerate(points):
        command = "m" if index == 0 else "l"
        commands.append(
            f"{(x + x_offset) * POINTS_PER_MM:.3f} "
            f"{(y + y_offset) * POINTS_PER_MM:.3f} {command}"
        )
    return " ".join(commands) + " h"


def _slot_path(x: float, y: float, left: float, right: float, bottom: float, top: float) -> str:
    return (
        f"{(x + left) * POINTS_PER_MM:.3f} {(y + bottom) * POINTS_PER_MM:.3f} m "
        f"{(x + right) * POINTS_PER_MM:.3f} {(y + bottom) * POINTS_PER_MM:.3f} l "
        f"{(x + right) * POINTS_PER_MM:.3f} {(y + top) * POINTS_PER_MM:.3f} l "
        f"{(x + left) * POINTS_PER_MM:.3f} {(y + top) * POINTS_PER_MM:.3f} l h"
    )


def _pdf_image_objects(
    image_bytes: bytes,
    crop_bounds: tuple[float, float, float, float],
    next_id: int,
) -> tuple[list[bytes], int]:
    try:
        image = decode_cropped_artwork(image_bytes, crop_bounds)
    except (OSError, ValueError) as exc:
        raise ValueError("Artwork is not a readable image") from exc
    rgb = image.convert("RGB")
    alpha = image.getchannel("A")
    objects = [
        _pdf_stream(
            f"/Type /XObject /Subtype /Image /Width {image.width} /Height {image.height} "
            "/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode",
            zlib.compress(rgb.tobytes()),
        )
    ]
    image_id = next_id
    if alpha.getextrema() != (255, 255):
        mask_id = next_id + 1
        objects.append(
            _pdf_stream(
                f"/Type /XObject /Subtype /Image /Width {image.width} /Height {image.height} "
                "/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode",
                zlib.compress(alpha.tobytes()),
            )
        )
        objects[0] = _pdf_stream(
            f"/Type /XObject /Subtype /Image /Width {image.width} /Height {image.height} "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /SMask {mask_id} 0 R "
            "/Filter /FlateDecode",
            zlib.compress(rgb.tobytes()),
        )
        return objects, mask_id + 1
    return objects, next_id + 1


def _escape_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _text(x: float, y: float, value: str, size_mm: float) -> str:
    size = size_mm * POINTS_PER_MM
    return (
        f"BT /F1 {size:.3f} Tf 1 0 0 -1 {x * POINTS_PER_MM:.3f} "
        f"{y * POINTS_PER_MM:.3f} Tm ({_escape_text(value)}) Tj ET"
    )


def _image_matrix(
    width_mm: float,
    height_mm: float,
    x_mm: float,
    y_mm: float,
) -> str:
    return (
        f"{width_mm * POINTS_PER_MM:.3f} 0 0 "
        f"{-height_mm * POINTS_PER_MM:.3f} "
        f"{x_mm * POINTS_PER_MM:.3f} "
        f"{(y_mm + height_mm) * POINTS_PER_MM:.3f} cm"
    )


def _page_content(
    page,
    page_number: int,
    page_count: int,
    image_names: dict[int, str],
    annotations: bool,
) -> str:
    width = page.width_mm * POINTS_PER_MM
    height = page.height_mm * POINTS_PER_MM
    commands = [
        f"q 1 0 0 -1 0 {height:.3f} cm",
        "1 1 1 rg 0 0 %0.3f %0.3f re f" % (width, height),
        "0 0 0 RG 0.6 w",
    ]
    if annotations:
        commands.append(
            _text(
                width / POINTS_PER_MM / 2 - 22,
                5.5,
                "PRINT AT 100% - DO NOT SCALE",
                3.1,
            )
        )
    for piece_index, piece in enumerate(page.pieces):
        image_name = image_names.get(piece_index)
        x, y = piece.x_mm, piece.y_mm
        if piece.kind == "body":
            geometry: StandeeGeometry = piece.geometry
            contour = _point_path(geometry.contour.path, x, y)
            artwork_contour = _point_path(
                geometry.artwork_contour.path,
                x + geometry.artwork_offset_mm[0],
                y + geometry.artwork_offset_mm[1],
            )
            if image_name:
                commands.extend(
                    [
                        "q",
                        artwork_contour,
                        "W n",
                        _image_matrix(
                            geometry.artwork_width_mm,
                            geometry.artwork_height_mm,
                            x + geometry.artwork_offset_mm[0],
                            y + geometry.artwork_offset_mm[1],
                        )
                        + f" /{image_name} Do Q",
                    ]
                )
            commands.append(contour + " S")
            for slot in geometry.slots:
                commands.append(
                    "1 1 1 rg "
                    + _slot_path(
                        x,
                        y,
                        slot.left_mm,
                        slot.right_mm,
                        geometry.contour.height_mm - slot.depth_mm,
                        geometry.contour.height_mm,
                    )
                    + " f 0 0 0 rg "
                    + _slot_path(
                        x,
                        y,
                        slot.left_mm,
                        slot.right_mm,
                        geometry.contour.height_mm - slot.depth_mm,
                        geometry.contour.height_mm,
                    )
                    + " S"
                )
        elif piece.kind == "keychain":
            geometry: KeychainGeometry = piece.geometry
            contour = _point_path(geometry.cut_contour.path, x, y)
            artwork_contour = _point_path(
                geometry.artwork_contour.path,
                x + geometry.artwork_offset_mm[0],
                y + geometry.artwork_offset_mm[1],
            )
            if image_name:
                commands.extend(
                    [
                        "q",
                        artwork_contour,
                        "W n",
                        _image_matrix(
                            geometry.artwork_width_mm,
                            geometry.artwork_height_mm,
                            x + geometry.artwork_offset_mm[0],
                            y + geometry.artwork_offset_mm[1],
                        )
                        + f" /{image_name} Do Q",
                    ]
                )
            commands.append(contour + " S")
            hole = geometry.hole
            # Four cubic segments approximate a circle while remaining vector.
            cx = (x + hole.center_mm[0]) * POINTS_PER_MM
            cy = (y + hole.center_mm[1]) * POINTS_PER_MM
            radius = hole.radius_mm * POINTS_PER_MM
            k = radius * 0.5522848
            circle = (
                f"{cx + radius:.3f} {cy:.3f} m {cx + radius:.3f} {cy + k:.3f} "
                f"{cx + k:.3f} {cy + radius:.3f} {cx:.3f} {cy + radius:.3f} c "
                f"{cx - k:.3f} {cy + radius:.3f} {cx - radius:.3f} {cy + k:.3f} "
                f"{cx - radius:.3f} {cy:.3f} c {cx - radius:.3f} {cy - k:.3f} "
                f"{cx - k:.3f} {cy - radius:.3f} {cx:.3f} {cy - radius:.3f} c "
                f"{cx + k:.3f} {cy - radius:.3f} {cx + radius:.3f} {cy - k:.3f} "
                f"{cx + radius:.3f} {cy:.3f} c h"
            )
            commands.append("1 1 1 rg " + circle + " f 0 0 0 rg " + circle + " S")
            if annotations:
                commands.append(
                    _text(
                        x,
                        y + geometry.finished_height_mm + 4,
                        (
                            f"Artwork width {geometry.artwork_width_mm:g} mm x "
                            f"height {geometry.artwork_height_mm:g} mm; finished "
                            f"width {geometry.finished_width_mm:g} mm x height "
                            f"{geometry.finished_height_mm:g} mm; tab extension "
                            f"{geometry.extension_height_mm:g} mm"
                        ),
                        2.8,
                    )
                )
        elif piece.kind == "stand-strip":
            strip = piece.geometry
            commands.append(_point_path(strip.outline, x, y) + " S")
            for slot in strip.slots:
                top = 0 if slot.opening == "top" else strip.height_mm - slot.depth_mm
                bottom = slot.depth_mm if slot.opening == "top" else strip.height_mm
                slot_path = _slot_path(
                    x,
                    y,
                    slot.left_mm,
                    slot.right_mm,
                    top,
                    bottom,
                )
                commands.append(
                    "1 1 1 rg "
                    + slot_path
                    + " f 0 0 0 rg "
                    + slot_path
                    + " S"
                )
        if annotations:
            commands.append(_text(x, y - 2, piece.label, 3.2))
    if annotations:
        calibration_x = page.width_mm - page.width_mm / 4
        calibration_y = page.height_mm - 8
        commands.extend(
            [
                f"{calibration_x * POINTS_PER_MM:.3f} "
                f"{calibration_y * POINTS_PER_MM:.3f} m "
                f"{(calibration_x + 20) * POINTS_PER_MM:.3f} "
                f"{calibration_y * POINTS_PER_MM:.3f} l S",
                _text(
                    calibration_x,
                    calibration_y - 1.5,
                    "20 mm calibration",
                    2.5,
                ),
                _text(
                    10,
                    page.height_mm - 3,
                    f"Page {page_number} of {page_count}",
                    2.6,
                ),
            ]
        )
    commands.append("Q")
    return "\n".join(commands)


def export_layout_pdf(
    layout: LayoutResult,
    artwork_bytes: bytes | None = None,
    *,
    annotations: bool = True,
) -> bytes:
    objects: list[bytes | None] = [None, None, None, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    page_ids: list[int] = []
    content_ids: list[int] = []
    image_refs: list[dict[int, tuple[str, int]]] = []
    for page_index, page in enumerate(layout.pages):
        page_id = len(objects)
        objects.append(None)
        content_id = len(objects)
        objects.append(None)
        refs: dict[int, tuple[str, int]] = {}
        for piece_index, piece in enumerate(page.pieces):
            image_data = (
                piece.artwork_bytes
                if piece.artwork_bytes is not None
                else artwork_bytes
            )
            if image_data is None or piece.kind not in {"body", "keychain"}:
                continue
            image_id = len(objects)
            image_objects, next_id = _pdf_image_objects(
                image_data,
                piece.geometry.artwork_crop,
                image_id,
            )
            objects.extend(image_objects)
            if len(objects) != next_id:
                raise ValueError("PDF image object numbering failed")
            refs[piece_index] = (
                f"Im{page_index + 1}_{piece_index + 1}",
                image_id,
            )
        page_ids.append(page_id)
        content_ids.append(content_id)
        image_refs.append(refs)

    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = (
        f"<< /Type /Pages /Kids [{' '.join(f'{item} 0 R' for item in page_ids)}] "
        f"/Count {len(page_ids)} >>"
    ).encode()
    for index, page in enumerate(layout.pages):
        refs = image_refs[index]
        content = _page_content(
            page,
            index + 1,
            layout.page_count,
            {piece_index: name for piece_index, (name, _) in refs.items()},
            annotations,
        )
        objects[content_ids[index]] = _pdf_stream("", content.encode("utf-8"))
        resources = "/Font << /F1 3 0 R >>"
        if refs:
            resources += " /XObject << " + " ".join(
                f"/{name} {image_id} 0 R"
                for name, image_id in refs.values()
            ) + " >>"
        media_width = page.width_mm * POINTS_PER_MM
        media_height = page.height_mm * POINTS_PER_MM
        objects[page_ids[index]] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {media_width:.3f} "
            f"{media_height:.3f}] /Resources << {resources} >> "
            f"/Contents {content_ids[index]} 0 R >>"
        ).encode()
    output = BytesIO()
    output.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0] * len(objects)
    for number, body in enumerate(objects):
        if number == 0:
            continue
        if body is None:
            raise ValueError("PDF object was not populated")
        offsets[number] = output.tell()
        output.write(f"{number} 0 obj\n".encode())
        output.write(body)
        output.write(b"\nendobj\n")
    xref = output.tell()
    output.write(f"xref\n0 {len(objects)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        output.write(f"{offset:010d} 00000 n \n".encode())
    output.write(
        f"trailer\n<< /Size {len(objects)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return output.getvalue()
