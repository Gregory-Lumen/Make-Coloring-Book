"""Gentle keychain lobe and cut-path shaping."""

from __future__ import annotations

from math import cos, pi, sin

from geometry_support import MeasuredContour, Point


def _cubic_points(
    start: Point,
    first_control: Point,
    second_control: Point,
    end: Point,
    segments: int = 16,
) -> list[Point]:
    points: list[Point] = []
    for index in range(1, segments + 1):
        t = index / segments
        inverse = 1 - t
        points.append(
            (
                inverse**3 * start[0]
                + 3 * inverse**2 * t * first_control[0]
                + 3 * inverse * t**2 * second_control[0]
                + t**3 * end[0],
                inverse**3 * start[1]
                + 3 * inverse**2 * t * first_control[1]
                + 3 * inverse * t**2 * second_control[1]
                + t**3 * end[1],
            )
        )
    return points


def _center_attachment_depth(body: MeasuredContour, local_x: float) -> float:
    for index in range(513):
        local_y = body.height_mm * index / 512
        if body.contains((local_x, local_y)):
            return local_y
    return body.height_mm


def tab_lobe(
    body: MeasuredContour,
    body_offset: Point,
    tab_center: Point,
    tab_radius: float,
    bridge_width: float,
) -> tuple[Point, ...]:
    center_x, center_y = tab_center
    body_left = body_offset[0]
    body_right = body_left + body.width_mm
    local_center_x = center_x - body_left
    overlap = max(2.0, tab_radius / 2)
    attachment_depth = _center_attachment_depth(body, local_center_x)
    base_y = body_offset[1] + min(body.height_mm, attachment_depth + overlap)
    maximum_half_width = min(center_x - body_left, body_right - center_x)
    base_half_width = min(
        maximum_half_width,
        max(bridge_width, tab_radius * 2),
    )
    shoulder_y = min(base_y, center_y + tab_radius * 0.6)
    flare_y = min(base_y, body_offset[1] + tab_radius * 0.5)

    points = [
        (
            center_x + tab_radius * cos(pi - index * pi / 16),
            center_y - tab_radius * sin(pi - index * pi / 16),
        )
        for index in range(17)
    ]
    right_equator = points[-1]
    right_base = (center_x + base_half_width, base_y)
    points.extend(
        _cubic_points(
            right_equator,
            (right_equator[0], shoulder_y),
            (right_base[0], flare_y),
            right_base,
        )
    )
    left_base = (center_x - base_half_width, base_y)
    points.append(left_base)
    left_equator = points[0]
    points.extend(
        _cubic_points(
            left_base,
            (left_base[0], flare_y),
            (left_equator[0], shoulder_y),
            left_equator,
        )
    )
    return tuple(points)


def smooth_closed_path(points: list[Point], rounds: int = 3) -> list[Point]:
    values = points[:-1] if points[0] == points[-1] else points[:]
    for _ in range(rounds):
        rounded: list[Point] = []
        for first, second in zip(values, values[1:] + values[:1]):
            rounded.extend(
                (
                    (
                        first[0] * 0.75 + second[0] * 0.25,
                        first[1] * 0.75 + second[1] * 0.25,
                    ),
                    (
                        first[0] * 0.25 + second[0] * 0.75,
                        first[1] * 0.25 + second[1] * 0.75,
                    ),
                )
            )
        values = rounded
    return values + [values[0]]
