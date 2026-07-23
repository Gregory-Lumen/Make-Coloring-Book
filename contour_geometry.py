"""Small deterministic polygon helpers used by contour extraction."""

from __future__ import annotations

from math import hypot
from collections import defaultdict


def boundary_loops(mask: list[list[bool]]) -> tuple[tuple[tuple[float, float], ...], ...]:
    """Trace every external grid boundary without flattening concavities."""
    if not mask or not mask[0]:
        return ()
    height, width = len(mask), len(mask[0])
    edges: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    for y, row in enumerate(mask):
        if len(row) != width:
            raise ValueError("Boundary mask rows must have equal widths")
        for x, filled in enumerate(row):
            if not filled:
                continue
            if y == 0 or not mask[y - 1][x]:
                edges.add(((x, y), (x + 1, y)))
            if x == width - 1 or not row[x + 1]:
                edges.add(((x + 1, y), (x + 1, y + 1)))
            if y == height - 1 or not mask[y + 1][x]:
                edges.add(((x + 1, y + 1), (x, y + 1)))
            if x == 0 or not row[x - 1]:
                edges.add(((x, y + 1), (x, y)))

    outgoing: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    for start, end in edges:
        outgoing[start].append(end)
    for candidates in outgoing.values():
        candidates.sort()

    loops: list[tuple[tuple[float, float], ...]] = []
    while edges:
        first = min(edges)
        start, current = first
        loop = [start]
        incoming = _grid_direction(start, current)
        edges.remove(first)
        while current != start:
            choices = [
                (current, candidate)
                for candidate in outgoing[current]
                if (current, candidate) in edges
            ]
            if not choices:
                raise ValueError("Boundary tracing produced an open contour")
            _, next_point = min(
                choices,
                key=lambda edge: _turn_priority(
                    incoming, _grid_direction(edge[0], edge[1])
                ),
            )
            edges.remove((current, next_point))
            loop.append(current)
            incoming = _grid_direction(current, next_point)
            current = next_point
        loop.append(start)
        simplified = _remove_collinear(loop)
        if len(simplified) >= 4:
            loops.append(tuple(simplified))
    return tuple(loops)


def boundary_polygon(mask: list[list[bool]]) -> list[tuple[float, float]]:
    """Return one closed contour enclosing all accepted subject regions."""
    loops = boundary_loops(mask)
    if not loops:
        raise ValueError("Expected at least one subject contour")
    if len(loops) == 1:
        return list(loops[0])
    return _convex_hull(point for loop in loops for point in loop[:-1])


def _convex_hull(
    points: Iterable[tuple[float, float]],
) -> list[tuple[float, float]]:
    values = sorted(set(points))
    if len(values) < 3:
        raise ValueError("Subject contours do not form a measurable enclosure")

    def cross(
        origin: tuple[float, float],
        first: tuple[float, float],
        second: tuple[float, float],
    ) -> float:
        return (
            (first[0] - origin[0]) * (second[1] - origin[1])
            - (first[1] - origin[1]) * (second[0] - origin[0])
        )

    lower: list[tuple[float, float]] = []
    for point in values:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)

    upper: list[tuple[float, float]] = []
    for point in reversed(values):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)

    hull = lower[:-1] + upper[:-1]
    return hull + [hull[0]]


def _grid_direction(
    start: tuple[int, int], end: tuple[int, int]
) -> int:
    direction = (end[0] - start[0], end[1] - start[1])
    return {(1, 0): 0, (0, 1): 1, (-1, 0): 2, (0, -1): 3}[direction]


def _turn_priority(incoming: int, outgoing: int) -> tuple[int, int]:
    turn = (outgoing - incoming) % 4
    return ((0, 1, 2, 3)[turn], outgoing)


def _remove_collinear(
    points: list[tuple[int, int]],
) -> list[tuple[float, float]]:
    if len(points) <= 3:
        return [(float(x), float(y)) for x, y in points]
    result = points[:]
    changed = True
    while changed and len(result) > 4:
        changed = False
        for index in range(1, len(result) - 1):
            first = result[index - 1]
            middle = result[index]
            second = result[index + 1]
            if (
                (middle[0] - first[0]) * (second[1] - middle[1])
                == (middle[1] - first[1]) * (second[0] - middle[0])
            ):
                result.pop(index)
                changed = True
                break
    return [(float(x), float(y)) for x, y in result]


def pad_polygon(
    polygon: list[tuple[float, float]], minimum: int, padding: float
) -> list[tuple[float, float]]:
    if padding == 0:
        return polygon
    center = (
        sum(point[0] for point in polygon) / len(polygon),
        sum(point[1] for point in polygon) / len(polygon),
    )
    distance = padding * minimum
    return [
        (
            x + (x - center[0]) / (hypot(x - center[0], y - center[1]) or 1) * distance,
            y + (y - center[1]) / (hypot(x - center[0], y - center[1]) or 1) * distance,
        )
        for x, y in polygon
    ]


def simplify_closed(
    points: list[tuple[float, float]], tolerance: float
) -> list[tuple[float, float]]:
    if tolerance == 0 or len(points) <= 3:
        return points
    simplified = rdp(points + [points[0]], tolerance)[:-1]
    return simplified if len(simplified) >= 3 else points


def rdp(points: list[tuple[float, float]], tolerance: float) -> list[tuple[float, float]]:
    if len(points) <= 2:
        return points
    start, end = points[0], points[-1]
    distances = [_segment_distance(point, start, end) for point in points[1:-1]]
    longest = max(distances, default=0.0)
    if longest <= tolerance:
        return [start, end]
    index = distances.index(longest) + 1
    return rdp(points[: index + 1], tolerance)[:-1] + rdp(points[index:], tolerance)


def _segment_distance(point, start, end) -> float:
    dx, dy = end[0] - start[0], end[1] - start[1]
    if dx == dy == 0:
        return hypot(point[0] - start[0], point[1] - start[1])
    scale = ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / (dx * dx + dy * dy)
    scale = max(0.0, min(1.0, scale))
    return hypot(point[0] - (start[0] + scale * dx), point[1] - (start[1] + scale * dy))
