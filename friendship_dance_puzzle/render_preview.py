"""Deterministic Friendship Dance overlay and geometry publication."""
from __future__ import annotations
from dataclasses import dataclass
import csv
import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Mapping, Sequence
from PIL import Image, ImageDraw
from .artifact_io import canonical_json, sha256_bytes
@dataclass(frozen=True)
class CubicPath:
    commands: tuple[tuple[Any, ...], ...]
    def __post_init__(self) -> None:
        if not self.commands or self.commands[0][0] != "M":
            raise ValueError("piece paths must start with M")
        if self.commands[-1][0] != "Z":
            raise ValueError("piece paths must end with Z")
        if not any(command[0] == "C" for command in self.commands):
            raise ValueError("piece paths must contain a cubic curve")
    def svg_d(self, scale: float = 1.0) -> str:
        result: list[str] = []
        for command in self.commands:
            op = command[0]
            values = command[1:]
            result.append(op + (" " + " ".join(_number(float(value) * scale)
                                                for value in values) if values else ""))
        return " ".join(result)
    def bounds(self) -> tuple[float, float, float, float]:
        values = [(float(item[i]), float(item[i + 1]))
                  for item in self.commands if item[0] in {"M", "L", "C"}
                  for i in range(1, len(item), 2)]
        xs, ys = zip(*values)
        return min(xs), min(ys), max(xs), max(ys)
@dataclass(frozen=True)
class Piece:
    piece_id: str
    row: int
    column: int
    path: CubicPath
    figure_id: str = ""
    waste: float = 0.0
    nearest_alternatives: tuple[str, ...] = ()
@dataclass(frozen=True)
class OverlayReview:
    poster: Image.Image
    pieces: tuple[Piece, ...]
    poster_digest: str
    geometry_digest: str
    overlay_png: bytes
    overlay_svg: str
    heatmap_png: bytes
    heatmap_json: str
    wrong_fit_csv: str
    geometry_report: str
    @property
    def digest(self) -> str:
        return sha256_bytes(self.overlay_png + self.overlay_svg.encode() +
                            self.geometry_report.encode())
    def files(self) -> dict[str, bytes]:
        return {
            "overlay.png": self.overlay_png,
            "cut-paths.svg": self.overlay_svg.encode("utf-8"),
            "content-heatmap.png": self.heatmap_png,
            "content-heatmap.json": self.heatmap_json.encode("utf-8"),
            "wrong-fit.csv": self.wrong_fit_csv.encode("utf-8"),
            "geometry-report.json": self.geometry_report.encode("utf-8"),
        }
def geometry_report(review: OverlayReview) -> dict[str, Any]:
    return json.loads(review.geometry_report)
def approve_geometry(review: OverlayReview, *, reviewer: str) -> str:
    if not reviewer.strip():
        raise ValueError("geometry reviewer must be non-empty")
    report = geometry_report(review)
    report["approval"] = "approved"
    report["reviewer"] = reviewer
    report["review_digest"] = review.digest
    return canonical_json(report)
def _number(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".") or "0"
def _commands(value: Any) -> CubicPath:
    if isinstance(value, CubicPath):
        return value
    if isinstance(value, Mapping):
        value = value.get("commands", value.get("path"))
    commands: list[tuple[Any, ...]] = []
    for item in value or ():
        if isinstance(item, Mapping):
            op = str(item["command"]).upper()
            raw = item.get("values", item.get("points", ()))
            commands.append((op, *raw))
        else:
            commands.append(tuple(item))
    return CubicPath(tuple(commands))
def _piece(value: Any, index: int) -> Piece:
    if isinstance(value, Piece):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("pieces must be Piece records or mappings")
    piece_id = str(value.get("piece_id", value.get("id", f"piece-{index + 1:02d}")))
    return Piece(piece_id, int(value.get("row", index // 6)),
                 int(value.get("column", index % 6)), _commands(value["path"]),
                 str(value.get("figure_id", "")), float(value.get("waste", 0.0)),
                 tuple(str(item) for item in value.get("nearest_alternatives", ())))

def _geometry_records(geometry: Any, image: Image.Image) -> tuple[Piece, ...]:
    """Adapt the package's authoritative cubic geometry to poster pixels."""
    sx = image.width / float(getattr(geometry, "page_width_mm", image.width))
    sy = image.height / float(getattr(geometry, "page_height_mm", image.height))
    records = []
    for source in geometry.pieces:
        commands: list[tuple[Any, ...]] = []
        for index, edge_id in enumerate(source.edge_ids):
            edge = geometry.edge(edge_id)
            segments = edge.segments
            if index >= 2:
                segments = tuple(segment.reversed() for segment in reversed(segments))
            for segment in segments:
                points = (segment.p0, segment.p1, segment.p2, segment.p3)
                values = tuple(value * (sx if axis == 0 else sy)
                               for point in points for axis, value in enumerate((point.x, point.y)))
                if not commands:
                    commands.append(("M", *values[:2]))
                commands.append(("C", *values[2:]))
        commands.append(("Z",))
        records.append(Piece(source.piece_id, source.row, source.column,
                             CubicPath(tuple(commands))))
    return tuple(records)

def _poster(value: Any) -> Image.Image:
    if isinstance(value, Image.Image):
        return value.convert("RGB")
    if isinstance(value, (str, os.PathLike, Path)):
        with Image.open(value) as source:
            return source.convert("RGB")
    if isinstance(value, (bytes, bytearray)):
        from io import BytesIO
        with Image.open(BytesIO(value)) as source:
            return source.convert("RGB")
    raise ValueError("an explicit poster image/path/bytes fixture is required")
def _fixture(fixture: Any, poster: Any, pieces: Any) -> tuple[Image.Image, tuple[Piece, ...], Mapping[str, Any]]:
    data: Mapping[str, Any] = fixture if isinstance(fixture, Mapping) else {}
    if isinstance(fixture, (str, os.PathLike, Path)):
        data = json.loads(Path(fixture).read_text(encoding="utf-8"))
    if poster is None:
        poster = data.get("poster", data.get("poster_image"))
    if pieces is None:
        pieces = data.get("pieces")
    if poster is None or pieces is None:
        raise ValueError("explicit fixture inputs must include poster and pieces")
    image = _poster(poster)
    if hasattr(pieces, "pieces") and hasattr(pieces, "edge"):
        records = _geometry_records(pieces, image)
    else:
        records = tuple(_piece(item, index) for index, item in enumerate(pieces))
    if len(records) != 30:
        raise ValueError("Friendship Dance publication requires exactly 30 pieces")
    positions = [(item.row, item.column) for item in records]
    if len({item.piece_id for item in records}) != len(records):
        raise ValueError("piece identifiers must be unique")
    if len(set(positions)) != len(positions) or any(
            row < 0 or column < 0 for row, column in positions):
        raise ValueError("piece row and column positions must be unique and non-negative")
    return image, records, data
def _scaled_path(path: CubicPath, width: int, height: int, poster: Image.Image) -> CubicPath:
    sx, sy = width / poster.width, height / poster.height
    result = []
    for command in path.commands:
        if command[0] in {"M", "L"}:
            result.append((command[0], float(command[1]) * sx, float(command[2]) * sy))
        elif command[0] == "C":
            result.append(("C", *sum(([float(command[i]) * sx, float(command[i + 1]) * sy]
                                      for i in range(1, 7, 2)), [])))
        else:
            result.append(command)
    return CubicPath(tuple(result))


def _path_points(path: CubicPath, samples_per_curve: int = 24) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    current: tuple[float, float] | None = None
    for command in path.commands:
        if command[0] in {"M", "L"}:
            current = (float(command[1]), float(command[2]))
            points.append(current)
        elif command[0] == "C":
            if current is None:
                raise ValueError("a cubic path must start with a move command")
            start = current
            controls = tuple(float(value) for value in command[1:7])
            end = (controls[4], controls[5])
            for index in range(1, samples_per_curve + 1):
                t = index / samples_per_curve
                inverse = 1.0 - t
                points.append((
                    inverse**3 * start[0]
                    + 3 * inverse**2 * t * controls[0]
                    + 3 * inverse * t**2 * controls[2]
                    + t**3 * end[0],
                    inverse**3 * start[1]
                    + 3 * inverse**2 * t * controls[1]
                    + 3 * inverse * t**2 * controls[3]
                    + t**3 * end[1],
                ))
            current = end
        elif command[0] == "Z" and points:
            points.append(points[0])
    return points


def _render_overlay(poster: Image.Image, pieces: Sequence[Piece], scale: int) -> bytes:
    image = poster.resize((poster.width * scale, poster.height * scale), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(image)
    for piece in pieces:
        path = _scaled_path(piece.path, image.width, image.height, poster)
        points = [(round(x), round(y)) for x, y in _path_points(path)]
        if points:
            draw.line(points + [points[0]], fill=(0, 0, 0), width=max(2, scale))
            x, y = points[0]
            draw.text((x + 3 * scale, y + 3 * scale), piece.piece_id, fill=(0, 0, 0))
    from io import BytesIO
    output = BytesIO()
    image.save(output, "PNG", optimize=False, compress_level=9)
    return output.getvalue()
def _render_heatmap(poster: Image.Image, scale: int = 1) -> bytes:
    gray = poster.convert("L")
    heat = Image.new("RGB", gray.size, "white")
    pixels = heat.load()
    for y in range(gray.height):
        for x in range(gray.width):
            value = 255 - gray.getpixel((x, y))
            pixels[x, y] = (value, value, value)
    from io import BytesIO
    output = BytesIO()
    heat.resize((heat.width * scale, heat.height * scale)).save(
        output, "PNG", optimize=False, compress_level=9)
    return output.getvalue()
def _svg(poster: Image.Image, pieces: Sequence[Piece]) -> str:
    paths = [
        f'<path id="{_xml(piece.piece_id)}" data-piece-id="{_xml(piece.piece_id)}" '
        f'data-row="{piece.row}" data-column="{piece.column}" '
        f'd="{piece.path.svg_d()}" fill="none" stroke="black"/>'
        for piece in sorted(pieces, key=lambda item: (item.row, item.column, item.piece_id))
    ]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{poster.width}" '
            f'height="{poster.height}" viewBox="0 0 {poster.width} {poster.height}">'
            '<title>Friendship Dance cubic cut paths</title>' + "".join(paths) + "</svg>")
def _xml(value: str) -> str:
    return value.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
def _reports(poster: Image.Image, pieces: Sequence[Piece], data: Mapping[str, Any],
             poster_digest: str, geometry_digest: str) -> tuple[str, str, str]:
    fits = data.get("figure_fits", {})
    rows = []
    for piece in pieces:
        alternatives = piece.nearest_alternatives
        if not alternatives and isinstance(fits, Mapping) and piece.figure_id in fits:
            ranked = sorted(((str(k), abs(float(v) - float(fits[piece.figure_id])))
                             for k, v in fits.items() if k != piece.figure_id),
                            key=lambda item: (item[1], item[0]))
            alternatives = tuple(item[0] for item in ranked[:3])
        if not alternatives:
            left, top, right, bottom = piece.path.bounds()
            center = ((left + right) / 2, (top + bottom) / 2)
            nearby = []
            for other in pieces:
                if other.piece_id == piece.piece_id:
                    continue
                ob = other.path.bounds()
                distance = math.hypot((ob[0] + ob[2]) / 2 - center[0],
                                      (ob[1] + ob[3]) / 2 - center[1])
                nearby.append((distance, other.piece_id))
            alternatives = tuple(item[1] for item in sorted(nearby)[:3])
        rows.append({"piece_id": piece.piece_id, "figure_id": piece.figure_id,
                     "waste": piece.waste, "nearest_alternatives": list(alternatives)})
    gray = poster.convert("L")
    cells = []
    for piece in sorted(pieces, key=lambda item: (item.row, item.column)):
        left, top, right, bottom = piece.path.bounds()
        box = (max(0, int(left)), max(0, int(top)), min(poster.width, int(right) + 1),
               min(poster.height, int(bottom) + 1))
        crop = gray.crop(box)
        pixels = list(crop.get_flattened_data())
        cells.append({"piece_id": piece.piece_id, "x": box[0], "y": box[1],
                      "width": max(0, box[2] - box[0]), "height": max(0, box[3] - box[1]),
                      "content": round(1 - sum(pixels) / max(1, len(pixels)) / 255, 6)})
    heat_json = canonical_json({"schema_version": 1, "poster_digest": poster_digest,
                                "width": poster.width, "height": poster.height,
                                "cells": cells})
    import io
    stream = io.StringIO()
    csv_writer = csv.DictWriter(stream, fieldnames=[
        "piece_id", "figure_id", "waste", "nearest_alternatives"])
    csv_writer.writeheader()
    for row in rows:
        row["nearest_alternatives"] = "|".join(row["nearest_alternatives"])
        csv_writer.writerow(row)
    report = {"schema_version": 1, "approval": "pending", "poster_digest": poster_digest,
              "geometry_digest": geometry_digest, "piece_count": len(pieces),
              "row_major": [(p.piece_id, p.row, p.column) for p in
                            sorted(pieces, key=lambda item: (item.row, item.column))],
              "bounds": {p.piece_id: p.path.bounds() for p in pieces}}
    return heat_json, stream.getvalue(), canonical_json(report)
def make_overlay_review(
    poster: Any = None, pieces: Any = None, *, fixture: Any = None,
    geometry: Any = None, output_dir: str | os.PathLike[str] | None = None, scale: int = 4,
) -> OverlayReview:
    if pieces is None:
        pieces = geometry
    if scale < 1:
        raise ValueError("overlay scale must be positive")
    if fixture is None and isinstance(poster, Mapping) and pieces is None:
        fixture, poster = poster, None
    if fixture is None and pieces is None and isinstance(poster, (str, os.PathLike)):
        if Path(poster).suffix.lower() == ".json":
            fixture, poster = poster, None
    image, records, data = _fixture(fixture, poster, pieces)
    poster_digest = sha256_bytes(image.tobytes())
    geometry_digest = hashlib.sha256(canonical_json([
        {"id": p.piece_id, "row": p.row, "column": p.column, "path": p.path.commands}
        for p in records]).encode()).hexdigest()
    review = OverlayReview(image, records, poster_digest, geometry_digest,
                           _render_overlay(image, records, scale),
                           _svg(image, records), _render_heatmap(image, scale),
                           *_reports(image, records, data, poster_digest, geometry_digest))
    if output_dir is not None:
        destination = Path(output_dir)
        destination.mkdir(parents=True, exist_ok=True)
        for name, content in review.files().items():
            target = destination / name
            temporary = target.with_name("." + target.name + ".tmp")
            try:
                temporary.write_bytes(content)
                os.replace(temporary, target)
            finally:
                if temporary.exists():
                    temporary.unlink()
    return review
render_preview = make_overlay_review
build_overlay_review = make_overlay_review
render_overlay = make_overlay_review
write_overlay_artifacts = make_overlay_review
build_geometry_report = geometry_report
write_geometry_report = geometry_report
approve_geometry_report = approve_geometry
def _review(value: OverlayReview | Any, pieces: Any = None, **kwargs: Any) -> OverlayReview:
    return value if isinstance(value, OverlayReview) else make_overlay_review(value, pieces, **kwargs)
def make_overlay_png(review: OverlayReview | Any, pieces: Any = None, **kwargs: Any) -> bytes:
    return _review(review, pieces, **kwargs).overlay_png
def render_overlay_png(review: OverlayReview | Any, pieces: Any = None, **kwargs: Any) -> bytes:
    return make_overlay_png(review, pieces, **kwargs)
def make_cut_paths_svg(review: OverlayReview | Any, pieces: Any = None, **kwargs: Any) -> str:
    return _review(review, pieces, **kwargs).overlay_svg
render_cut_paths_svg = make_cut_paths_svg
make_heatmap_png = lambda review, pieces=None, **kwargs: _review(
    review, pieces, **kwargs).heatmap_png
make_content_heatmap = make_heatmap_png
make_wrong_fit_csv = lambda review, pieces=None, **kwargs: _review(
    review, pieces, **kwargs).wrong_fit_csv
wrong_fit_csv = make_wrong_fit_csv
