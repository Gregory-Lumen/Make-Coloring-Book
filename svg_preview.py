"""Small SVG preview rasterizer used when native Cairo is unavailable."""

from __future__ import annotations

import base64
import re
from io import BytesIO
from xml.etree import ElementTree

from PIL import Image, ImageChops, ImageDraw

from vector_export_errors import VectorExportError


def svg_to_png(svg: str) -> bytes:
    try:
        import cairosvg
        return cairosvg.svg2png(bytestring=svg.encode("utf-8"))
    except (ImportError, OSError):
        return _rasterize_svg_preview(svg)
    except Exception as exc:
        raise VectorExportError("CairoSVG could not convert the SVG to PNG") from exc


def _rasterize_svg_preview(svg: str) -> bytes:
    """Render this module's intentionally small SVG vocabulary without native Cairo."""
    try:
        root = ElementTree.fromstring(svg)
        scale = 4
        width = round(float(root.attrib["viewBox"].split()[2]) * scale)
        height = round(float(root.attrib["viewBox"].split()[3]) * scale)
        image = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(image)
        number = r"-?(?:\d+(?:\.\d*)?|\.\d+)"
        clip_polygons: dict[str, list[tuple[tuple[int, int], ...]]] = {}
        for element in root:
            if element.tag.rsplit("}", 1)[-1] != "clipPath":
                continue
            polygons = []
            for child in element:
                if child.tag.rsplit("}", 1)[-1] != "path":
                    continue
                points = _path_points(child.attrib.get("d", ""), number, scale)
                if len(points) >= 3:
                    polygons.append(tuple(points))
            clip_polygons[element.attrib.get("id", "")] = polygons
        for element in root:
            tag = element.tag.rsplit("}", 1)[-1]
            if tag == "image":
                data = element.attrib["href"].split(",", 1)[1]
                source = Image.open(BytesIO(base64.b64decode(data))).convert("RGBA")
                box = tuple(
                    round(float(element.attrib[key]) * scale)
                    for key in ("x", "y", "width", "height")
                )
                source = source.resize((box[2], box[3]), Image.Resampling.LANCZOS)
                mask = source.getchannel("A")
                clip_reference = element.attrib.get("clip-path", "")
                clip_id = re.fullmatch(r"url\(#([^)]*)\)", clip_reference)
                if clip_id:
                    clip_mask = Image.new("L", (width, height), 0)
                    clip_draw = ImageDraw.Draw(clip_mask)
                    for polygon in clip_polygons.get(clip_id.group(1), []):
                        clip_draw.polygon(polygon, fill=255)
                    source_mask = Image.new("L", (width, height), 0)
                    source_mask.paste(mask, (box[0], box[1]))
                    mask = ImageChops.multiply(source_mask, clip_mask)
                    image.paste(
                        source,
                        (box[0], box[1]),
                        mask.crop((box[0], box[1], box[0] + box[2], box[1] + box[3])),
                    )
                else:
                    image.paste(source, (box[0], box[1]), mask)
            elif tag == "path":
                points = _path_points(element.attrib.get("d", ""), number, scale)
                if len(points) >= 2:
                    fill = element.attrib.get("fill", "none")
                    stroke = element.attrib.get("stroke", "black")
                    polygon = points if fill != "none" else None
                    if polygon:
                        draw.polygon(polygon, fill=fill)
                    draw.line(
                        points,
                        fill=stroke,
                        width=max(
                            1,
                            round(
                                float(element.attrib.get("stroke-width", "0.5"))
                                * scale
                            ),
                        ),
                        joint="curve",
                    )
            elif tag == "circle":
                cx, cy, radius = (
                    float(element.attrib[key]) * scale
                    for key in ("cx", "cy", "r")
                )
                draw.ellipse(
                    (cx - radius, cy - radius, cx + radius, cy + radius),
                    fill=element.attrib.get("fill", "none"),
                    outline=element.attrib.get("stroke", "black"),
                    width=max(
                        1,
                        round(float(element.attrib.get("stroke-width", "0.5")) * scale),
                    ),
                )
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()
    except Exception as exc:
        raise VectorExportError("SVG preview rasterization failed") from exc


def _path_points(path: str, number: str, scale: int) -> list[tuple[int, int]]:
    tokens = re.findall(rf"[MLZmlz]|{number}", path)
    points: list[tuple[int, int]] = []
    index = 0
    command = ""
    while index < len(tokens):
        token = tokens[index]
        if token.upper() in {"M", "L", "Z"}:
            command = token.upper()
            index += 1
            if command == "Z" and points:
                points.append(points[0])
            continue
        if command in {"M", "L"} and index + 1 < len(tokens):
            points.append(
                (
                    round(float(tokens[index]) * scale),
                    round(float(tokens[index + 1]) * scale),
                )
            )
            index += 2
            command = "L"
        else:
            index += 1
    return points
