"""Non-destructive GEO-MAP topology diagnostics.

Only FLAG potential problems. Never snap, merge or rewrite native P records.
Checks are code-aware: polygons of different GEO-MAP codes may legitimately
overlap or touch and must not be auto-corrected together.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
from math import floor, hypot
from shapely.geometry import Point, box
from shapely.strtree import STRtree
from shapely.errors import GEOSException
from shapely.ops import polygonize, unary_union

from geostudio.web_app.geometry_6a import geometry_of

POLYGON_CODES = {"5216", "5220", "5230", "5310"}
# Tight native-coordinate tolerances in metres; GEO-MAP P records are 1 mm.
NODE_TOLERANCE = .0015
GAP_TOLERANCE = .025
MIN_OVERLAP_AREA = .002
MAX_AUDIT_OBJECTS = 25000
MAX_PAIR_CHECKS = 150000
MAX_ISSUES = 600
MAX_NODE_TESTS = 1000000
MAX_HOLE_VERTICES = 200000
ISSUE_KINDS = frozenset({
    "open", "invalid", "duplicate", "overlap", "gap", "node",
    "missing_a1", "repeated_a1", "missing_id", "duplicate_id", "repeated_vertex",
})


def _point_location(native_x: float, native_y: float) -> dict:
    # GEO-MAP X = northing, Y = easting; Canvas = (Y, -X).
    return {"x": round(float(native_y), 4), "y": round(-float(native_x), 4)}


def _bounds(entry, other=None) -> list:
    if other is None:
        return list(entry.bbox)
    return [
        min(entry.bbox[0], other.bbox[0]),
        min(entry.bbox[1], other.bbox[1]),
        max(entry.bbox[2], other.bbox[2]),
        max(entry.bbox[3], other.bbox[3]),
    ]


def _vertex_grid(vertices):
    cells = defaultdict(list)
    for x, y in vertices:
        cells[(floor(x / NODE_TOLERANCE), floor(y / NODE_TOLERANCE))].append((x, y))
    return cells


def _has_node(grid, x, y):
    i, j = floor(x / NODE_TOLERANCE), floor(y / NODE_TOLERANCE)
    return any(hypot(x-vx, y-vy) <= NODE_TOLERANCE
               for a in range(i-1, i+2) for b in range(j-1, j+2)
               for vx, vy in grid.get((a,b), ()))


def inspect_topology(entries, *, document_token: str, revision: int,
                     limit: int = MAX_ISSUES, kind: str = "all",
                     attributes: bool = False, repeated_a1: bool = False,
                     uid_counts=None) -> dict:
    """Survey the current in-memory revision without changing it.

    Results are intentionally *suspicions*, not cadastral corrections:
    topological overlap may be an intended GEO-MAP overlay; enclosed
    courtyards and uncatalogued land-use regions can be legitimate.
    """
    if type(limit) is not int or not 1 <= limit <= MAX_ISSUES:
        raise ValueError("Limit błędów musi być w zakresie 1–600.")
    if kind != "all" and kind not in ISSUE_KINDS:
        raise ValueError("Nieznany rodzaj problemu.")
    if type(attributes) is not bool or type(repeated_a1) is not bool:
        raise ValueError("Nieprawidłowe opcje kontroli.")
    total = len(entries)
    included = entries[:MAX_AUDIT_OBJECTS]
    skipped = total-len(included)
    issues = []
    counts = defaultdict(int)
    severity_counts = defaultdict(int)
    code_counts = defaultdict(int)
    matching = 0
    partial_reasons = set()
    if skipped:
        partial_reasons.add("object_limit")
    pair_checks = 0
    node_tests = 0
    by_code = defaultdict(list)
    # Build node grids only for touching pairs and keep memory bounded.
    node_grid = lru_cache(maxsize=256)(_vertex_grid)
    repeated_values = Counter(
        str(entry.obj.fields.get("A1", "") or "").strip().casefold()
        for entry in included
        if repeated_a1 and attributes and entry.obj.code == "5310"
        and entry.obj.is_closed
    )
    if uid_counts is None:
        uid_counts = Counter(entry.obj.uid for entry in entries if entry.obj.uid)

    requested_kind = kind

    def append(kind, severity, title, description, entry, other=None,
               *, location=None, area=None, can_delete_duplicate=False):
        nonlocal matching
        counts[kind] += 1
        severity_counts[severity] += 1
        code_counts[entry.obj.code] += 1
        if requested_kind != "all" and kind != requested_kind:
            return
        matching += 1
        if len(issues) >= limit:
            return
        source = entry.bbox
        bounds = _bounds(entry, other) if entry else None
        x = (source[0]+source[2])/2 if entry else 0
        y = (source[1]+source[3])/2 if entry else 0
        if location is None:
            location = {"x":round(x,4),"y":round(y,4)}
        item = {
            "id": "audit-" + str(len(issues)+1), "kind": kind,
            "severity": severity, "title": title,
            "description": description,
            "ids": [entry.fid] + ([other.fid] if other else []),
            "code": entry.obj.code,
            "nativeIds": [str(entry.obj.uid or "")[:160]] + ([str(other.obj.uid or "")[:160]] if other else []),
            "a1": [str(entry.obj.fields.get("A1", "") or "")[:160]] + ([str(other.obj.fields.get("A1", "") or "")[:160]] if other else []),
            "bounds": bounds, "location": location,
            "canDeleteDuplicate": can_delete_duplicate,
        }
        if area is not None:
            item["areaM2"] = round(float(area), 5)
        issues.append(item)

    # Create valid geometry only for plausible cadastral polygons.
    # Open lines of unrelated codes are not "broken polygons".
    for entry in included:
        obj = entry.obj
        if obj.code not in POLYGON_CODES:
            continue
        closed = obj.is_closed
        if attributes and (closed or len(obj.points) >= 3):
            if not obj.uid:
                append("missing_id", "high", "Brak identyfikatora :ID",
                       "Obiekt nie ma identyfikatora. Bez niego edycja może być niemożliwa.", entry)
            elif uid_counts.get(obj.uid, 0) > 1:
                append("duplicate_id", "high", "Niejednoznaczny identyfikator :ID",
                       "Ten sam identyfikator występuje w więcej niż jednym obiekcie. "
                       "Sprawdź dane przed edycją. Nie zmieniaj ID automatycznie.", entry)
            if closed and obj.code == "5310":
                a1 = str(obj.fields.get("A1", "") or "").strip()
                if not a1:
                    append("missing_a1", "medium", "Brak A1 wydzielenia",
                           "Zamknięte wydzielenie 5310 nie ma numeru A1. "
                           "Uzupełnij go po sprawdzeniu mapy źródłowej.", entry)
                elif repeated_values.get(a1.casefold(), 0) > 1:
                    append("repeated_a1", "info", "Powtarzający się A1",
                           "Ten sam A1 występuje w kilku wydzieleniach 5310. "
                           "To może być prawidłowe; sprawdź tylko w razie potrzeby.", entry)
            for part in obj.display_parts:
                repeated = next((a for a, b in zip(part, part[1:])
                                 if a.x == b.x and a.y == b.y), None)
                if repeated is not None:
                    append("repeated_vertex", "medium", "Powtórzony punkt P",
                           "Dwa kolejne punkty konturu mają identyczne współrzędne. "
                           "Sprawdź zbędny węzeł; nie usuwamy go automatycznie.", entry,
                           location=_point_location(repeated.x, repeated.y))
                    break
        if not closed:
            if len(obj.points) >= 3 and obj.code in {"5216", "5220", "5230", "5310"}:
                append("open", "high", "Niezamknięty obrys",
                       "Obiekt o kodzie poligonowym nie ma zamkniętego konturu P. "
                       "Sprawdź, czy nie jest celowo linią.", entry)
            continue
        try:
            shape = geometry_of(obj)
        except (ValueError, TypeError, ArithmeticError, GEOSException):
            append("invalid", "high", "Niepoprawny poligon",
                   "Obrys jest pusty, samoprzecinający się albo zawiera "
                   "nieprawidłowe pierścienie. Sprawdź węzły i części P.",
                   entry)
            continue
        if shape.is_empty or not shape.is_valid or shape.area < .000001:
            append("invalid", "high", "Niepoprawny poligon",
                   "Poligon ma zerową powierzchnię lub nieprawidłowy obrys.",
                   entry)
            continue
        # Display parts omit the structural closing P0/P1 records. Use
        # actual vertices of every contour, including holes and islands.
        vertices = tuple((p.x, p.y) for part in obj.display_parts for p in part[:-1])
        by_code[obj.code].append((entry, shape, vertices))

    # Independent per-code STRtrees: compare only genuine same-code peers.
    for code, records in by_code.items():
        if len(records) < 2:
            continue
        geoms = [r[1] for r in records]
        tree = STRtree(geoms)
        for first, (entry, shape, vertices) in enumerate(records):
            if pair_checks >= MAX_PAIR_CHECKS:
                partial_reasons.add("pair_limit")
                break
            # Query a slightly expanded bounding box to catch narrow slits
            # even when polygons are disjoint but almost adjacent.
            lowx, lowy, highx, highy = shape.bounds
            around = box(lowx-GAP_TOLERANCE, lowy-GAP_TOLERANCE,
                         highx+GAP_TOLERANCE, highy+GAP_TOLERANCE)
            for raw_index in tree.query(around):
                second = int(raw_index)
                if second <= first:
                    continue
                if pair_checks >= MAX_PAIR_CHECKS:
                    partial_reasons.add("pair_limit")
                    break
                pair_checks += 1
                other, neighbor, neighbor_vertices = records[second]
                try:
                    intersects = shape.intersects(neighbor)
                    if intersects:
                        common = shape.intersection(neighbor)
                        overlap = common.area if not common.is_empty else 0.
                        duplicated = overlap > 0 and shape.equals(neighbor)
                        if duplicated or overlap > MIN_OVERLAP_AREA:
                            # Same geometry is suspicious even with distinct
                            # attributes, even for very small polygons.
                            # Offer deletion only for matching native attributes.
                            # :ID is the identity, not a semantic
                            # cadastral attribute. Naturally two distinct
                            # records cannot share the same :ID. Ignore
                            # only that field, still compare every OTHER
                            # attribute and the native symbol/pen style.
                            fields_a = {
                                key:value for key,value in entry.obj.fields.items()
                                if str(key).upper() != "ID"
                            }
                            fields_b = {
                                key:value for key,value in other.obj.fields.items()
                                if str(key).upper() != "ID"
                            }
                            safe_delete = (
                                duplicated and fields_a == fields_b and
                                entry.obj.style == other.obj.style and
                                bool(entry.obj.uid) and bool(other.obj.uid) and
                                uid_counts.get(entry.obj.uid) == 1 and
                                uid_counts.get(other.obj.uid) == 1
                            )
                            center = common.representative_point()
                            append(
                                "duplicate" if duplicated else "overlap",
                                "high" if duplicated else "medium",
                                "Powielony poligon" if duplicated else "Nakładające się poligony",
                                ("Dwa obiekty o tym samym kodzie mają identyczną "
                                 "geometrię. Atrybuty są jednakowe; sprawdź, "
                                 "czy drugi obiekt jest zbędny."
                                 if safe_delete else
                                 "Poligony mają identyczną geometrię, ale "
                                 "różnią się atrybutami — nie usuwaj automatycznie."
                                 if duplicated else
                                 "Części obiektów tego samego kodu zajmują "
                                 "ten sam obszar. Sprawdź, czy nakładka jest celowa."),
                                entry, other,
                                location=_point_location(center.x, center.y),
                                area=overlap,
                                can_delete_duplicate=safe_delete,
                            )
                    else:
                        distance = shape.distance(neighbor)
                        if 0 < distance <= GAP_TOLERANCE:
                            edge_area = (shape.boundary.buffer(GAP_TOLERANCE)
                                         .intersection(neighbor.boundary.buffer(
                                             GAP_TOLERANCE))).area
                            if edge_area > GAP_TOLERANCE * .35:
                                near = shape.boundary.interpolate(
                                    shape.boundary.project(neighbor.representative_point()))
                                append(
                                    "gap", "medium", "Wąska szczelina między obrysami",
                                    "Granice obiektów tego samego kodu są bardzo "
                                    "blisko, ale się nie stykają. Oceń, czy "
                                    "szczelina jest zamierzona.",
                                    entry, other, location=_point_location(near.x, near.y),
                                )

                    # T-junction: a vertex of one same-code polygon lies
                    # on the other's edge without an explicit native P.
                    # Do not require FOREIGN-CODE shared nodes.
                    if shape.distance(neighbor) <= NODE_TOLERANCE:
                        if len(vertices) > 1500 or len(neighbor_vertices) > 1500:
                            partial_reasons.add("complex_nodes")
                            continue
                        if node_tests + len(vertices) + len(neighbor_vertices) > MAX_NODE_TESTS:
                            partial_reasons.add("node_limit")
                            continue
                        node_tests += len(vertices) + len(neighbor_vertices)
                        grid, neighbor_grid = node_grid(vertices), node_grid(neighbor_vertices)
                        found = None
                        for src, dst, edge in (
                                (vertices, neighbor_grid, neighbor.boundary),
                                (neighbor_vertices, grid, shape.boundary)):
                            if found is not None:
                                break
                            lowx, lowy, highx, highy = edge.bounds
                            for vx, vy in src:
                                if not (lowx-NODE_TOLERANCE <= vx <= highx+NODE_TOLERANCE
                                        and lowy-NODE_TOLERANCE <= vy <= highy+NODE_TOLERANCE):
                                    continue
                                if _has_node(dst, vx, vy):
                                    continue
                                if edge.distance(Point(vx, vy)) <= NODE_TOLERANCE:
                                    found = (vx, vy)
                                    break
                        if found is not None:
                            append(
                                "node", "medium", "Brak odpowiadającego węzła",
                                "Punkt P jednego obiektu leży na krawędzi innego "
                                "obiektu tego samego kodu, ale sąsiad nie ma "
                                "w tym miejscu własnego punktu P. Edytuj "
                                "węzły z włączonymi wspólnymi węzłami.",
                                entry, other,
                                location=_point_location(*found),
                            )
                except (ValueError, ArithmeticError, GEOSException):
                    # The invalid single-object geometry was already warned
                    # about above. One pair must not kill the entire scan.
                    partial_reasons.add("geometry_error")
                    continue
            if "pair_limit" in partial_reasons:
                break
        if "pair_limit" in partial_reasons:
            break

    # Detect *small enclosed* holes in an otherwise joined parcel/use
    # mosaic. Never invent a missing surrounding parcel outside the map.
    # Not a blanket "any empty map is a gap" check.
    for code in sorted(POLYGON_CODES):
        group = by_code.get(code, [])
        if len(group) < 2:
            continue
        if (len(group) > 1800 or sum(len(record[2]) for record in group) > MAX_HOLE_VERTICES
                or "pair_limit" in partial_reasons):
            partial_reasons.add("enclosed_gap_limit")
            continue
        try:
            shapes = [record[1] for record in group]
            coverage = unary_union(shapes)
            edges = unary_union([g.boundary for g in shapes])
            detected = 0
            for candidate in polygonize(edges):
                area = candidate.area
                if not .0005 <= area <= 3.0:
                    continue
                probe = candidate.representative_point()
                if coverage.covers(probe):
                    continue
                # A closed internal gap is surrounded by the overall
                # coverage; outer empty space remains unreported.
                if not coverage.convex_hull.contains(probe):
                    continue
                neighbor = min(group, key=lambda r:r[1].distance(probe))[0]
                append(
                    "gap", "medium", "Mała zamknięta szczelina",
                    "Niewielki pusty obszar wewnątrz obrysów tego kodu. "
                    "Może to być zamierzona enklawa — sprawdź przed korektą.",
                    neighbor, location=_point_location(probe.x,probe.y),
                    area=area,
                )
                detected += 1
                if detected >= 40:
                    partial_reasons.add("enclosed_gap_limit")
                    break
        except (ValueError, ArithmeticError, GEOSException):
            partial_reasons.add("geometry_error")
            continue

    return {
        "documentToken": document_token,
        "revision": revision,
        "issues": issues,
        "counts": dict(counts),
        "severityCounts": dict(severity_counts),
        "codeCounts": dict(code_counts),
        "checkedByCode": dict(Counter(entry.obj.code for entry in included)),
        "kind": requested_kind,
        "attributes": attributes,
        "repeatedA1": repeated_a1 and attributes,
        "matching": matching,
        "omittedResults": matching-len(issues),
        "analysisComplete": not partial_reasons,
        "partialReasons": sorted(partial_reasons),
        "detected": sum(counts.values()),
        "returned": len(issues),
        "checked": len(included),
        "totalObjects": total,
        "truncated": bool(partial_reasons or matching > len(issues)),
        "skippedObjects": skipped,
        "pairChecks": pair_checks,
        "thresholds": {
            "nodeToleranceM": NODE_TOLERANCE,
            "narrowGapM": GAP_TOLERANCE,
            "minimumOverlapM2": MIN_OVERLAP_AREA,
        },
        "guidance": (
            "Raport pokazuje potencjalne problemy, nie decyzje geodezyjne. "
            "Nakładki, enklawy i styki mogą być prawidłowe. "
            "Sprawdź każdy przypadek przed korektą; Ctrl+Z cofa zmiany."
        ),
    }
