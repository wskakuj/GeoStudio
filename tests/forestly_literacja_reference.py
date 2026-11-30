"""Test-only original FORESTLY lettering functions, from user-owned
app/core/literacja.py at d8280a4a9e9cfc19a65e22f5fe0ee2c9b7530757.
Keep as an independent regression oracle for ordinary single-ring maps.
No FORESTLY runtime or network dependency.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Optional, Iterable
import math
import re

ALLOWED_BASE = ["a", "b", "c", "d", "f", "g", "h", "i", "j", "k", "l", "m", "n", "o", "p", "r", "s", "t", "w", "x", "y", "z"]

ATTR_RE = re.compile(r"^:([A-Za-z0-9_]+)\[(.*)\]\s*$")
OBJECT_RE = re.compile(r"^\*(\d+)\b")
POINT_RE = re.compile(r"^P\s+\d+\s+([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)")
ODDZIAL_RE = re.compile(r"^\s*(\d+)")

@dataclass
class GeoObject:
    start: int
    end: int
    layer: str
    lines: list[str]
    attrs: dict[str, str]
    points: list[tuple[float, float]]
    oddzial: Optional[str]
    tx: str
    area: float
    cx: float
    cy: float
    new_a1: str = ""
    sequence_no: int = 0
    complex_no: int = 0

def polygon_area_centroid(points: list[tuple[float, float]]) -> tuple[float, float, float]:
    if not points:
        return 0.0, 0.0, 0.0
    pts = points[:]
    if len(pts) > 1 and pts[0] != pts[-1]:
        pts.append(pts[0])
    if len(pts) < 4:
        x = sum(p[0] for p in points) / len(points)
        y = sum(p[1] for p in points) / len(points)
        return 0.0, x, y
    twice_area = 0.0
    cx_num = 0.0
    cy_num = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        cross = x1 * y2 - x2 * y1
        twice_area += cross
        cx_num += (x1 + x2) * cross
        cy_num += (y1 + y2) * cross
    if abs(twice_area) < 1e-9:
        x = sum(p[0] for p in points) / len(points)
        y = sum(p[1] for p in points) / len(points)
        return 0.0, x, y
    signed_area = twice_area / 2.0
    cx = cx_num / (3.0 * twice_area)
    cy = cy_num / (3.0 * twice_area)
    return abs(signed_area), cx, cy


def suffixes_xyz() -> Iterable[str]:
    alphabet = "xyz"
    length = 1
    while True:
        total = len(alphabet) ** length
        for n in range(total):
            chars = []
            v = n
            for _ in range(length):
                chars.append(alphabet[v % len(alphabet)])
                v //= len(alphabet)
            yield "".join(reversed(chars))
        length += 1


def forestry_letters() -> Iterable[str]:
    for letter in ALLOWED_BASE:
        yield letter
    for suffix in suffixes_xyz():
        for letter in ALLOWED_BASE:
            yield letter + suffix


def parse_objects(lines: list[str]) -> list[GeoObject]:
    starts = [i for i, line in enumerate(lines) if OBJECT_RE.match(line)]
    objects: list[GeoObject] = []
    for pos, start in enumerate(starts):
        end = starts[pos + 1] if pos + 1 < len(starts) else len(lines)
        block = lines[start:end]
        m = OBJECT_RE.match(block[0])
        if not m:
            continue
        attrs: dict[str, str] = {}
        points: list[tuple[float, float]] = []
        for line in block[1:]:
            am = ATTR_RE.match(line)
            if am:
                attrs[am.group(1).upper()] = am.group(2)
            pm = POINT_RE.match(line)
            if pm:
                points.append((float(pm.group(1)), float(pm.group(2))))
        a1 = attrs.get("A1", "")
        om = ODDZIAL_RE.match(a1)
        oddzial = om.group(1) if om else None
        if not oddzial:
            # A1 bez numeru oddziału (np. "ax") — bierzemy go z A6 (np. "2ax")
            om6 = ODDZIAL_RE.match(attrs.get("A6", ""))
            if om6:
                oddzial = om6.group(1)
        area, cx, cy = polygon_area_centroid(points)
        objects.append(
            GeoObject(
                start=start,
                end=end,
                layer=m.group(1),
                lines=block,
                attrs=attrs,
                points=points,
                oddzial=oddzial,
                tx=attrs.get("TX", "").strip(),
                area=area,
                cx=cx,
                cy=cy,
            )
        )
    return objects


def spatial_order(group: list[GeoObject]) -> list[GeoObject]:
    """Zwraca kolejność od północnego wschodu do południowego zachodu.

    Położenie X i Y jest normalizowane osobno w każdym oddziale, dzięki czemu
    wschód i północ mają równy wpływ na kolejność. Większa suma znormalizowanych
    współrzędnych oznacza położenie bliższe północnemu wschodowi.
    """
    if not group:
        return []
    min_x = min(obj.cx for obj in group)
    max_x = max(obj.cx for obj in group)
    min_y = min(obj.cy for obj in group)
    max_y = max(obj.cy for obj in group)
    span_x = max(max_x - min_x, 1.0)
    span_y = max(max_y - min_y, 1.0)

    def key(obj: GeoObject) -> tuple:
        east = (obj.cx - min_x) / span_x
        north = (obj.cy - min_y) / span_y
        return (
            -(east + north),  # północny wschód -> południowy zachód
            -east,
            -north,
            obj.start,
        )

    return sorted(group, key=key)



def _segments(points: list[tuple[float, float]]) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    if len(points) < 2:
        return []
    pts = points[:] if points[0] == points[-1] else points + [points[0]]
    return list(zip(pts, pts[1:]))


def _sub(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    return a[0] - b[0], a[1] - b[1]


def _dot(a: tuple[float, float], b: tuple[float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _cross(a: tuple[float, float], b: tuple[float, float]) -> float:
    return a[0] * b[1] - a[1] * b[0]


def _orientation(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    return _cross(_sub(b, a), _sub(c, a))


def _on_segment(a: tuple[float, float], b: tuple[float, float], p: tuple[float, float], eps: float = 1e-8) -> bool:
    return (
        abs(_orientation(a, b, p)) <= eps
        and min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
        and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
    )


def _segments_intersect(
    a: tuple[float, float], b: tuple[float, float],
    c: tuple[float, float], d: tuple[float, float],
) -> bool:
    o1 = _orientation(a, b, c)
    o2 = _orientation(a, b, d)
    o3 = _orientation(c, d, a)
    o4 = _orientation(c, d, b)
    if ((o1 > 0 > o2) or (o2 > 0 > o1)) and ((o3 > 0 > o4) or (o4 > 0 > o3)):
        return True
    return _on_segment(a, b, c) or _on_segment(a, b, d) or _on_segment(c, d, a) or _on_segment(c, d, b)


def _point_segment_distance(
    p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> float:
    ab = _sub(b, a)
    ap = _sub(p, a)
    den = _dot(ab, ab)
    if den <= 1e-18:
        return math.dist(p, a)
    t = max(0.0, min(1.0, _dot(ap, ab) / den))
    q = (a[0] + t * ab[0], a[1] + t * ab[1])
    return math.dist(p, q)


def _segment_distance(
    a: tuple[float, float], b: tuple[float, float],
    c: tuple[float, float], d: tuple[float, float],
) -> float:
    if _segments_intersect(a, b, c, d):
        return 0.0
    return min(
        _point_segment_distance(a, c, d),
        _point_segment_distance(b, c, d),
        _point_segment_distance(c, a, b),
        _point_segment_distance(d, a, b),
    )


def _point_in_polygon(point: tuple[float, float], polygon: list[tuple[float, float]]) -> bool:
    if len(polygon) < 3:
        return False
    x, y = point
    inside = False
    pts = polygon[:] if polygon[0] == polygon[-1] else polygon + [polygon[0]]
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        if _on_segment((x1, y1), (x2, y2), point):
            return True
        if (y1 > y) != (y2 > y):
            x_cross = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < x_cross:
                inside = not inside
    return inside


def _bbox(obj: GeoObject) -> tuple[float, float, float, float]:
    if not obj.points:
        return obj.cx, obj.cy, obj.cx, obj.cy
    xs = [p[0] for p in obj.points]
    ys = [p[1] for p in obj.points]
    return min(xs), min(ys), max(xs), max(ys)


def polygons_connected(a: GeoObject, b: GeoObject, tolerance: float) -> bool:
    """Czy dwa wydzielenia należą do jednego kompleksu przestrzennego."""
    aminx, aminy, amaxx, amaxy = _bbox(a)
    bminx, bminy, bmaxx, bmaxy = _bbox(b)
    if amaxx + tolerance < bminx or bmaxx + tolerance < aminx:
        return False
    if amaxy + tolerance < bminy or bmaxy + tolerance < aminy:
        return False

    seg_a = _segments(a.points)
    seg_b = _segments(b.points)
    for p1, p2 in seg_a:
        for q1, q2 in seg_b:
            if _segment_distance(p1, p2, q1, q2) <= tolerance:
                return True

    # Obsługa nakładania / enklawy bez przecięcia samych krawędzi.
    if a.points and _point_in_polygon(a.points[0], b.points):
        return True
    if b.points and _point_in_polygon(b.points[0], a.points):
        return True
    return False


def order_by_forest_complexes(
    group: list[GeoObject], tolerance: float
) -> tuple[list[GeoObject], list[list[GeoObject]]]:
    """Najpierw kończy kompleks, potem przechodzi do kolejnego NE -> SW."""
    if not group:
        return [], []

    adjacency: dict[int, set[int]] = {i: set() for i in range(len(group))}
    for i in range(len(group)):
        for j in range(i + 1, len(group)):
            if polygons_connected(group[i], group[j], tolerance):
                adjacency[i].add(j)
                adjacency[j].add(i)

    components_idx: list[list[int]] = []
    seen: set[int] = set()
    for start in range(len(group)):
        if start in seen:
            continue
        stack = [start]
        seen.add(start)
        component: list[int] = []
        while stack:
            current = stack.pop()
            component.append(current)
            for nxt in adjacency[current]:
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        components_idx.append(component)

    components = [[group[i] for i in comp] for comp in components_idx]
    min_x = min(sum(o.cx for o in comp) / len(comp) for comp in components)
    max_x = max(sum(o.cx for o in comp) / len(comp) for comp in components)
    min_y = min(sum(o.cy for o in comp) / len(comp) for comp in components)
    max_y = max(sum(o.cy for o in comp) / len(comp) for comp in components)
    span_x = max(max_x - min_x, 1.0)
    span_y = max(max_y - min_y, 1.0)

    def component_key(comp: list[GeoObject]) -> tuple[float, float, float]:
        cx = sum(o.cx for o in comp) / len(comp)
        cy = sum(o.cy for o in comp) / len(comp)
        east = (cx - min_x) / span_x
        north = (cy - min_y) / span_y
        return (-(east + north), -east, -north)

    components.sort(key=component_key)
    flattened: list[GeoObject] = []

    for complex_no, comp in enumerate(components, start=1):
        rank = {obj.start: pos for pos, obj in enumerate(spatial_order(comp))}
        comp_starts = {obj.start for obj in comp}
        idx_by_start = {obj.start: group.index(obj) for obj in comp}
        remaining = set(comp_starts)
        ordered: list[GeoObject] = []

        # Zaczynamy od wydzielenia najbardziej na północnym wschodzie.
        current_start = min(remaining, key=lambda st: rank[st])
        ordered.append(next(o for o in comp if o.start == current_start))
        remaining.remove(current_start)
        visited_starts = {current_start}

        while remaining:
            # Preferujemy obiekt stykający się z już przejrzaną częścią kompleksu.
            frontier = []
            for st in remaining:
                gi = idx_by_start[st]
                if any(group.index(next(o for o in comp if o.start == vst)) in adjacency[gi] for vst in visited_starts):
                    frontier.append(st)
            candidates = frontier if frontier else list(remaining)
            next_start = min(candidates, key=lambda st: rank[st])
            ordered.append(next(o for o in comp if o.start == next_start))
            remaining.remove(next_start)
            visited_starts.add(next_start)

        for obj in ordered:
            obj.complex_no = complex_no
        flattened.extend(ordered)

    return flattened, components
