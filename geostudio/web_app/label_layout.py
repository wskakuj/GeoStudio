"""Automatyczne układanie etykiet A1/A2 dla poligonów 5310.

Silnik jest deterministyczny i działa po stronie backendu, dzięki czemu ten sam
wynik trafia do pliku .MAP, eksportu i testów.

Model danych: etykieta jest opisana przesunięciem ``(dx, dy)`` wobec punktu
bazowego poligonu (tak jak rekord ``L``), a wysięgnik dodatkowo punktem
zaczepienia ``(ax, ay)`` i flagą 69 (napis na wschód od zaczepu) lub
133 (napis na zachód).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from shapely.geometry import box

# ── Metryka napisu zgodna z RYSOWANIEM (map.js → labelFontSize) ──────────
# Klient liczy wysokość glifu w metrach na gruncie jako:
#     worldTextHeight = px * 2500 * 0.0254 / 96
# czyli 16 px daje ~10,58 m. Wcześniejszy model (3,2 m na linię) był ponad
# trzykrotnie za mały, przez co silnik "nie widział" nakładań i wychodzenia
# napisów na linie — etykiety wyglądały źle mimo poprawnych współrzędnych.
LABEL_PX = 16.0             # bazowa wielkość napisu 5310 w stylu
LABEL_REF_SCALE = 2500.0    # kalibracja klienta (stała, nie zależna od skali)
GLYPH_H_M = LABEL_PX * LABEL_REF_SCALE * 0.0254 / 96.0     # ≈ 10,58 m
ADVANCE = 0.58              # średnia szerokość znaku / wysokość glifu
GAP_M = 0.8
PAD_M = 1.0

FLAG_PLAIN = 5
FLAG_RIGHT = 69      # 64 + 5 — napis na wschód od zaczepu
FLAG_LEFT = 133      # 128 + 5 — napis na zachód od zaczepu

# Wagi funkcji kary (identyczne jak w specyfikacji).
W_TEXT_COLLISION = 100_000
W_BOUNDARY = 20_000
W_LEADER_CROSS = 8_000
W_LEADER_THROUGH_TEXT = 5_000
W_INSIDE_FOREIGN = 1_500
W_PARCEL = 300
W_SHARP_ANGLE = 150
W_DISTANCE = 1.0


@dataclass(slots=True)
class LabelBox:
    """Prostokąt etykiety w metrach na gruncie (osie GEO-MAP)."""

    cx: float
    cy: float
    width: float
    height: float

    @property
    def rect(self):
        """Prostokąt w osiach mapy: x = PÓŁNOC, y = WSCHÓD.

        Napis biegnie poziomo na wydruku, czyli wschód–zachód (oś y), a jego
        wysokość odkłada się wzdłuż północy (oś x). Wcześniej szerokość szła
        po północy, więc model kolizji był obrócony o 90° — etykiety
        „wchodziły” na linie i na siebie mimo poprawnych współrzędnych.
        """
        half_w, half_h = self.width / 2, self.height / 2
        return box(self.cx - half_h, self.cy - half_w,
                   self.cx + half_h, self.cy + half_w)


def text_size(text: str, scale: int = 5000, *, fraction: bool = False) -> tuple[float, float]:
    """Szerokość i wysokość napisu w metrach na gruncie.

    Liczona TĄ SAMĄ metryką, którą rysuje klient (16 px × 2500 × 0,0254 / 96),
    żeby prostokąt kolizji odpowiadał temu, co naprawdę widać na mapie.
    """
    lines = str(text or "").replace("||", "\n").split("\n")
    if fraction:
        lines = [line.replace("|", "\n") for line in lines]
        lines = [part for line in lines for part in line.split("\n")]
    longest = max((len(line) for line in lines), default=1)
    width = longest * GLYPH_H_M * ADVANCE + 2 * PAD_M
    height = len(lines) * GLYPH_H_M + 2 * PAD_M
    return width, height


def rendered_label_metrics(label, ratio: float = 1.0) -> tuple[float, float, float]:
    """Estimate the interactive renderer's padded box in native world units.

    Match labelFontSize/labelTextRows in map.js, including style overrides,
    compilation/source ratio, six rows, 100 characters and vertical spacing.
    Width is a conservative font-independent estimate, not pixel measurement.
    """
    base = max(8., min(36., float(label.get("size") or 16)))
    styled = round(max(8., min(40., base * max(.1, min(10., ratio)))), 1)
    glyph = styled * LABEL_REF_SCALE * .0254 / 96
    rows = str(label.get("text") or "").split("\n")[:6]
    def width_of(row):
        return sum(.40 if c in "ilI1.,:;|! '"
                   else .92 if c in "WMwm@%&"
                   else .70 if label.get("bold") else .64
                   for c in row[:100])
    pad = glyph * 3 / 16
    width = max((width_of(row) for row in rows), default=0.) * glyph + 2 * pad
    height = len(rows) * 1.20 * glyph + 2 * pad
    return width, height, glyph


def rendered_label_boxes(labels, ratio: float = 1.0, *, stack=False):
    """Existing description rectangles (same native axis order as LabelBox)."""
    metrics = {label["field"]: rendered_label_metrics(label, ratio) for label in labels}
    default = [label for label in labels if stack and not label.get("manuallyPlaced")]
    offsets = {}
    total = sum(metrics[label["field"]][1] - metrics[label["field"]][2] * 3 / 8
                for label in default)
    used = 0.
    for label in default:
        _, height, glyph = metrics[label["field"]]
        height -= glyph * 3 / 8
        offsets[label["field"]] = used + height / 2 - total / 2
        used += height
    result = {}
    for label in labels:
        width, height, glyph = metrics[label["field"]]
        offset = 0. if label.get("manuallyPlaced") else offsets.get(
            label["field"], (label.get("offset") or 0.) * glyph / (label.get("size") or 16))
        result[label["field"]] = LabelBox(-label["y"] - offset, label["x"], width, height)
    return result


def polylabel(polygon, precision: float = 0.5) -> tuple[float, float]:
    """Pole of Inaccessibility — punkt najdalszy od krawędzi poligonu.

    Quadtree z kolejką priorytetową (algorytm Mapboxa) w czystym Pythonie.
    Dla zdegenerowanych poligonów zwraca centroid albo pierwszy wierzchołek.
    """
    from heapq import heappush, heappop
    from shapely.geometry import Point

    if polygon is None or polygon.is_empty:
        return (0.0, 0.0)
    if not polygon.is_valid:
        polygon = polygon.buffer(0)
        if polygon.is_empty:
            return (0.0, 0.0)

    boundary = polygon.boundary
    centroid = polygon.centroid
    minx, miny, maxx, maxy = polygon.bounds

    def signed_distance(x: float, y: float) -> float:
        point = Point(x, y)
        if not polygon.contains(point):
            return -boundary.distance(point)
        return boundary.distance(point)

    # True upper bound: signed distance is 1-Lipschitz. The old
    # distance-to-bounding-box bound evaluated to zero inside the box,
    # prematurely pruning cells even when a better centre existed.
    width, height = maxx - minx, maxy - miny
    if width <= 0 or height <= 0:
        return (minx, miny)
    precision = max(precision, min(2.0, max(width, height) / 200))
    start = polygon.representative_point()
    best = (signed_distance(start.x, start.y), start.x, start.y)
    middle = signed_distance(centroid.x, centroid.y)
    if middle > best[0]:
        best = (middle, centroid.x, centroid.y)
    # Bound initial cells for extremely long narrow parcels.
    cell = max(min(width, height) / 2, max(width, height) / 128)
    heap: list = []

    def push(cx, cy, half):
        value = signed_distance(cx, cy)
        heappush(heap, (-(value + half * math.sqrt(2)), cx, cy, half, value))

    x = minx
    while x < maxx:
        y = miny
        while y < maxy:
            push(x + cell / 2, y + cell / 2, cell / 2)
            y += cell
        x += cell

    guard = 0
    while heap and guard < 4000:
        guard += 1
        neg_bound, cx, cy, half, value = heappop(heap)
        if value > best[0]:
            best = (value, cx, cy)
        if -neg_bound <= best[0] + precision or half <= precision / 2:
            continue
        quarter = half / 2
        for dx in (-quarter, quarter):
            for dy in (-quarter, quarter):
                push(cx + dx, cy + dy, quarter)
    return (best[1], best[2])


def _box_clear(polygon, candidate: LabelBox) -> bool:
    """Czy prostokąt etykiety mieści się w poligonie bez dotykania granic."""
    rect = candidate.rect
    return bool(polygon.contains(rect))


def _fits(shape, box_: LabelBox, margin: float) -> bool:
    """Prostokąt leży wewnątrz poligonu i nie dotyka granicy (margines)."""
    rect = box_.rect
    if not shape.contains(rect):
        return False
    return rect.distance(shape.boundary) >= margin


def _fits_relaxed(shape, box_: LabelBox, coverage: float = 0.85) -> bool:
    """Napis w większości wewnątrz poligonu — dopuszczalne lekkie wystawanie.

    Ręczne układanie w GEO-MAP często zostawia napis częściowo na zewnątrz
    własnego obwodu (8 z 52 etykiet w MOKREJ WSI). Dzięki temu napis zostaje
    w poligonie zamiast wędrować na wysięgnik.
    """
    rect = box_.rect
    if not shape.contains(rect.centroid):
        return False
    try:
        return rect.intersection(shape).area >= coverage * rect.area
    except Exception:                                # noqa: BLE001
        return False


def _clear_of(box_: LabelBox, occupied: list, boundaries: list,
              foreign: list, own) -> bool:
    """Twarde warunki: brak kolizji z etykietami, obcymi granicami i obcymi poligonami."""
    rect = box_.rect
    for other in occupied:
        if rect.intersects(other):
            return False
    for boundary in boundaries:
        if boundary is own:
            continue
        try:
            # Tolerancja: w gęstej mapie granica sąsiedniego poligonu biegnie
            # kilka centymetrów od naszej — liczy się to, czy napis realnie
            # wchodzi na obcą linię, a nie czy jej dotyka.
            if rect.intersection(boundary).length > 2.0:
                return False
        except Exception:                            # noqa: BLE001
            if rect.intersects(boundary):
                return False
    for region in foreign:
        if region is own:
            continue
        if region.contains(rect.centroid):
            return False
    return True


def _single_spots(shape, width: float, height: float,
                  north: float, east: float, margin: float):
    """Kolejne pozycje wewnątrz poligonu: środek, potem siatka wokół niego."""
    yield LabelBox(north, east, width, height)
    minx, miny, maxx, maxy = shape.bounds
    span_n = maxx - minx
    span_e = maxy - miny
    for step_n in (-0.25, 0.25, -0.15, 0.15, 0.0):
        for step_e in (0.0, -0.25, 0.25, -0.15, 0.15):
            if not step_n and not step_e:
                continue
            yield LabelBox(north + step_n * span_n, east + step_e * span_e,
                           width, height)


def _inside_spots(shape, width1, height1, width2, height2,
                  north: float, east: float, margin: float):
    """Pary (A1, A2) do wypróbowania wewnątrz poligonu."""
    for a1_box in _single_spots(shape, width1, height1, north, east, margin):
        yield (a1_box, None)
    for a2_box in _single_spots(shape, width2, height2, north, east, margin):
        yield (None, a2_box)


def _column_spots(shape, north: float, east: float):
    """Kolejne środki kolumny A1+A2 wewnątrz poligonu: polylabel, potem siatka."""
    yield north, east
    minx, miny, maxx, maxy = shape.bounds
    span_n, span_e = maxx - minx, maxy - miny
    # Gęstsza siatka: więcej miejsc do wyboru = mniej wysięgników.
    steps = (0.0, -0.08, 0.08, -0.16, 0.16, -0.24, 0.24, -0.32, 0.32,
             -0.40, 0.40)
    for step_n in steps:
        for step_e in steps:
            if not step_n and not step_e:
                continue
            yield north + step_n * span_n, east + step_e * span_e


def layout_object(shape, a1: str, a2: str, *, scale: int,
                  occupied: list, boundaries=None, foreign=None, sizes=None) -> dict | None:
    """Planuje etykiety A1/A2 dla poligonu — każda na SWOIM miejscu.

    Klient rysuje etykietę dokładnie tam, gdzie wskazuje rekord L, więc A1 i A2
    mogą stać w różnych punktach poligonu (tak jak w ręcznym układaniu).
    Kolejność: (1) obie w środku, każda osobno, (2) A1 w środku + A2 na
    wysięgniku, (3) obie na wysięgniku ze wspólnym zaczepem w środku poligonu.
    """
    if shape is None or shape.is_empty:
        return None
    margin = 0.35 * GLYPH_H_M
    sizes = sizes or {}
    boundaries = boundaries or []
    foreign = foreign or []
    north, east = polylabel(shape, precision=max(0.25, scale / 20000))

    def fits(box_):
        return (_fits(shape, box_, margin) and
                _clear_of(box_, occupied, boundaries, foreign, shape))

    boxes: dict = {}
    # (1) obie etykiety w środku, każda na własnym miejscu.
    for field, text, fraction in (("A1", a1, False), ("A2", a2, True)):
        if not text:
            continue
        width, height = sizes.get(field) or text_size(text, scale, fraction=fraction)
        placed = None
        for margin_scale in (1.0, 0.55, 0.25):
            for cand_n, cand_e in _column_spots(shape, north, east):
                candidate = LabelBox(cand_n, cand_e, width, height)
                saved = margin
                try:
                    margin = 0.35 * GLYPH_H_M * margin_scale
                    if fits(candidate):
                        placed = candidate
                        break
                finally:
                    margin = saved
            if placed is not None:
                break
        if placed is None:
            # Łagodna próba: napis może minimalnie wystawać za własną granicę.
            for cand_n, cand_e in _column_spots(shape, north, east):
                candidate = LabelBox(cand_n, cand_e, width, height)
                if (_fits_relaxed(shape, candidate) and
                        _clear_of(candidate, occupied, boundaries, foreign,
                                  shape)):
                    placed = candidate
                    break
        if placed is not None:
            occupied.append(placed.rect)
            boxes[field] = placed

    wanted = {field for field, text in (("A1", a1), ("A2", a2)) if text}
    inside_all = boxes and set(boxes) == wanted
    if inside_all:
        return {"mode": "inside", "anchor": (north, east), "inside": boxes,
                "external": []}

    # (2)/(3) Missing descriptions use a leader. In a mixed placement
    # the pole of inaccessibility may be under A1 itself. Choose a nearby
    # point inside the same polygon and outside the existing text boxes.
    # Otherwise every line would intersect A1 at its very endpoint.
    from shapely.geometry import Point
    anchor = (north, east)
    def anchor_clear(position):
        point = Point(*position)
        return shape.contains(point) and not any(rect.intersects(point) for rect in occupied)
    if not anchor_clear(anchor):
        alternatives = sorted(set(_column_spots(shape, north, east)),
                              key=lambda p: (math.hypot(p[0]-north, p[1]-east), p))
        for candidate in alternatives:
            if anchor_clear(candidate):
                anchor = candidate
                break
    external = [field for field in ("A1", "A2")
                if (a1 if field == "A1" else a2) and field not in boxes]
    return {"mode": "mixed" if boxes else "external", "anchor": anchor,
            "inside": boxes, "external": external}


def candidate_positions(shape, width: float, height: float, *, steps=16,
                        distances=12, scale: int = 5000, anchor=None):
    """Nearby exterior candidates measured from the actual anchor.

    A long narrow strip must not push its descriptions hundreds of metres
    away just because its longest side is large. Start beyond the expanded
    bounding box in each direction and then examine progressively farther
    rings. Keep the legacy nominal scale argument for callers.
    """
    minx, miny, maxx, maxy = shape.bounds
    north, east = anchor if anchor is not None else (shape.centroid.x, shape.centroid.y)
    minx -= height / 2
    maxx += height / 2
    miny -= width / 2
    maxy += width / 2
    gap = max(1.0, height * .35)
    for index in range(steps):
        angle = 2 * math.pi * index / steps
        dx, dy = math.cos(angle), math.sin(angle)
        reach_n = ((maxx - north) / dx if dx > 1e-9 else
                   (minx - north) / dx if dx < -1e-9 else math.inf)
        reach_e = ((maxy - east) / dy if dy > 1e-9 else
                   (miny - east) / dy if dy < -1e-9 else math.inf)
        reach = min(reach_n, reach_e)
        for step in range(1, distances + 1):
            distance = max(0., reach) + gap * step
            yield dx * distance, dy * distance, distance


def score_candidate(box_: LabelBox, anchor: tuple[float, float], distance: float,
                    occupied: list, boundaries: list, foreign: list) -> float:
    """Kara według tabeli ze specyfikacji (im mniej, tym lepiej)."""
    rect = box_.rect
    cost = W_DISTANCE * distance
    for other in occupied:
        if rect.intersects(other):
            cost += W_TEXT_COLLISION
            break
    for boundary in boundaries:
        if rect.intersects(boundary):
            cost += W_BOUNDARY
            break
    for region in foreign:
        if region.contains(rect.centroid):
            cost += W_INSIDE_FOREIGN
            break
    return cost


def _external_spot(shape, anchor, width: float, height: float,
                   occupied: list, boundaries: list, foreign: list,
                   scale: int):
    """Najlepsze miejsce na zewnątrz dla pojedynczego napisu."""
    from shapely.geometry import LineString

    best = None
    # The renderer's leader flag determines which horizontal edge the line
    # starts at. Do not select a route that traverses another description.
    for dx, dy, distance in candidate_positions(shape, width, height,
                                               scale=scale, anchor=anchor):
        candidate = LabelBox(anchor[0] + dx, anchor[1] + dy, width, height)
        if candidate.rect.intersects(shape):
            continue
        if not _clear_of(candidate, occupied, boundaries, foreign, shape):
            continue
        start = (candidate.cx, candidate.cy + width / 2 if dy >= 0 else
                 candidate.cy - width / 2)
        leader = LineString([start, anchor])
        if any(leader.intersects(other) for other in occupied):
            continue
        cost = score_candidate(candidate, anchor, distance, occupied,
                               boundaries, foreign)
        # Penalize a line crossing someone else's polygon. This is a soft
        # penalty: in a dense map every route may cross a boundary.
        for region in foreign:
            if region is not shape and leader.intersects(region):
                cost += W_LEADER_CROSS
        if best is None or cost < best[0]:
            best = (cost, candidate)
    # Never knowingly choose a colliding fallback just to place every label.
    return best[1] if best is not None else None


def auto_layout_5310_labels(objects, *, scale: int = 5000,
                            selected_ids=None, label_sizes=None,
                            existing_boxes=None, fixed_boxes=()) -> dict:
    """Plan all requested A1/A2 placements without changing any geometry.

    Every 5310 boundary, including outside the selected scope, is an
    obstacle. The workspace supplies only 5310 label boxes (including
    extra fields and other 5310 objects outside the selection).
    Descriptions of other codes do not constrain this layout.
    Release only this object's current labels while testing it.
    If no complete collision-free placement exists, retain its old
    positions, count unresolved descriptions, and continue.
    """
    label_sizes = label_sizes or {}
    existing_boxes = existing_boxes or {}
    occupied = list(fixed_boxes)
    for boxes in existing_boxes.values():
        occupied.extend(boxes)
    boundaries: list = []
    foreign: list = []
    entries = []
    for uid, shape, base, a1, a2 in objects:
        if shape is None or shape.is_empty:
            continue
        boundaries.append(shape.boundary)
        foreign.append(shape)
        if selected_ids is not None and uid not in selected_ids:
            continue
        if a1 or a2:
            entries.append((uid, shape, base, a1, a2))

    changes = []
    inside_count = leader_count = unresolved = 0
    entries.sort(key=lambda item: (-item[1].area, str(item[0])))
    for uid, shape, base, a1, a2 in entries:
        sizes = label_sizes.get(uid, {})
        own_rects = {id(rect) for rect in existing_boxes.get(uid, ())}
        trial = [rect for rect in occupied if id(rect) not in own_rects]
        plan = layout_object(shape, a1, a2, scale=scale, occupied=trial,
                             boundaries=boundaries, foreign=foreign, sizes=sizes)
        if not plan:
            unresolved += int(bool(a1)) + int(bool(a2))
            continue
        labels = {}
        anchor = plan["anchor"]

        def position(box_):
            dx, dy = round(box_.cx - base[0], 3), round(box_.cy - base[1], 3)
            # Zero offsets are interpreted as automatic stacking by the
            # renderer. A millimetre preserves the planned explicit position.
            return {"dx": dx if dx or dy else .001, "dy": dy}

        for field, box_ in plan["inside"].items():
            labels[field] = {**position(box_), "flags": FLAG_PLAIN}
        leaders = 0
        for field in plan["external"]:
            text = a1 if field == "A1" else a2
            width, height = sizes.get(field) or text_size(text, scale, fraction=(field == "A2"))
            spot = _external_spot(shape, anchor, width, height, trial,
                                  boundaries, foreign, scale)
            if spot is None:
                break
            trial.append(spot.rect)
            east = spot.cy - anchor[1]
            labels[field] = {**position(spot),
                             "flags": FLAG_RIGHT if east >= 0 else FLAG_LEFT,
                             "anchor": (round(anchor[0] - base[0], 3),
                                        round(anchor[1] - base[1], 3))}
            leaders += 1
        if len(labels) != int(bool(a1)) + int(bool(a2)):
            unresolved += int(bool(a1)) + int(bool(a2))
            continue
        occupied = trial
        inside_count += bool(plan["inside"])
        leader_count += leaders
        changes.append({"uid": uid, "mode": plan["mode"], "labels": labels})
    return {"changes": changes,
            "stats": {"objects": len(entries), "placed": len(changes),
                      "inside": inside_count, "leaders": leader_count,
                      "unresolved": unresolved}}
