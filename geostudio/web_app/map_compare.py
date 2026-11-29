"""Read-only, geometry-based comparison of two native MAP working copies.

Reference may be incomplete. Never call candidate-only polygons erroneous
solely because they are absent from the reference.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from math import isfinite

from pyproj import CRS
from shapely.errors import GEOSException
from shapely.ops import unary_union
from shapely.strtree import STRtree

from .geometry_6a import geometry_of, shape_parts

CODES = frozenset({"5216", "5220", "5230", "5310"})
MAX_OBJECTS = 5000
MAX_POINTS = 250000
MAX_OBJECT_POINTS = 5000
MAX_PAIRS = 100000
MAX_ROWS = 300
MIN_IOU = .50
MIN_LINK = .10


@dataclass(frozen=True)
class Snapshot:
    name: str
    epsg: object
    token: str
    revision: int
    objects: tuple

    @property
    def identity(self):
        return self.token, self.revision, self.epsg


def snapshot(objects, *, name, epsg=None, token="", revision=0, code="5310"):
    if code not in CODES:
        raise ValueError("Wybierz obsługiwany kod poligonowy.")
    selected = tuple(obj for obj in objects if obj.code == code)
    if len(selected) > MAX_OBJECTS or sum(len(o.points) for o in selected) > MAX_POINTS:
        raise ValueError("Za duży zakres porównania (5000 obiektów lub 250 000 punktów P na mapę).")
    # Independent records: no GEOS work or later edits under a workspace lock.
    return Snapshot(name, epsg, token, revision, deepcopy(selected))


@dataclass
class PolygonRecord:
    obj: object
    shape: object
    vertices: int

    @property
    def a1(self):
        return str(self.obj.fields.get("A1", "") or "").strip()


def _prepare(snap):
    valid, excluded = [], Counter()
    for obj in snap.objects:
        if len(obj.points) > MAX_OBJECT_POINTS:
            excluded["complex"] += 1
            continue
        if not obj.is_closed:
            excluded["open"] += 1
            continue
        try:
            if not all(isfinite(p.x) and isfinite(p.y) for p in obj.points):
                raise ValueError("Non-finite point")
            shape = geometry_of(obj)
            if not isfinite(shape.area) or shape.area <= 0:
                raise ValueError("Invalid area")
        except (ValueError, GEOSException):
            excluded["invalid"] += 1
            continue
        vertices = sum(len(part)-1 for part in obj.display_parts)
        valid.append(PolygonRecord(obj, shape, vertices))
    return valid, dict(excluded)


def _crs_warning(reference, candidate):
    parsed = []
    for value in (reference.epsg, candidate.epsg):
        if value in (None, ""):
            parsed.append(None)
            continue
        try:
            crs = CRS.from_user_input(value)
        except Exception as exc:
            raise ValueError("Nie można rozpoznać układu współrzędnych mapy.") from exc
        if not crs.is_projected or not all(
                abs(axis.unit_conversion_factor-1) < 1e-9 for axis in crs.axis_info[:2]):
            raise ValueError("Porównanie wymaga układu płaskiego w metrach.")
        parsed.append(crs)
    if all(parsed) and parsed[0] != parsed[1]:
        raise ValueError("Mapy mają różne układy współrzędnych. Porównaj je w jednym układzie.")
    return not all(parsed)


def _summary(snap, records, excluded):
    return {"name": snap.name, "revision": snap.revision, "total": len(snap.objects),
            "valid": len(records), "excluded": excluded,
            "withA1": sum(bool(r.a1) for r in records)}


def _preview(first, candidates=()):
    """Bound the illustration only; all metrics use original geometry."""
    selected = list(candidates[:8])
    shapes = [first, *selected]
    bounds = [shape.bounds for shape in shapes]
    span = max(max(b[2] for b in bounds)-min(b[0] for b in bounds),
               max(b[3] for b in bounds)-min(b[1] for b in bounds), .001)
    budget = max(40, 1000//len(shapes))
    result = []
    for shape in shapes:
        parts = shape_parts(shape)
        for divisor in (500, 200, 80):
            if sum(map(len, parts)) <= budget:
                break
            parts = shape_parts(shape.simplify(span/divisor, preserve_topology=True))
        if sum(map(len, parts)) > budget:
            return None
        result.append(parts)
    # Each candidate stays a separate set of rings, so overlapping
    # candidates cannot cancel each other through the SVG even-odd rule.
    return {"reference": result[0], "candidates": result[1:]}

def _a1_status(ref, cand):
    if not ref.a1:
        return "no_reference"
    if not cand.a1:
        return "missing"
    return "same" if ref.a1.casefold() == cand.a1.casefold() else "different"


def compare(reference, candidate, *, code="5310"):
    """Match only unambiguous spatial pairs; show coverage independently.

    A pair is accepted when it is the only substantial link on both sides
    and intersection-over-union >= 0.5. Substantial means at least 10% of
    the smaller polygon. Splits, merges and competing links need review.
    """
    if code not in CODES or any(
            obj.code != code for s in (reference, candidate) for obj in s.objects):
        raise ValueError("Zakres kodu porównania jest niezgodny z migawką.")
    unknown_crs = _crs_warning(reference, candidate)
    refs, ref_excluded = _prepare(reference)
    cands, cand_excluded = _prepare(candidate)
    if not refs:
        raise ValueError("Brak poprawnych poligonów w mapie referencyjnej dla wybranego kodu.")
    shapes = [r.shape for r in cands]
    tree = STRtree(shapes) if shapes else None
    ref_links = [[] for _ in refs]
    cand_links = [[] for _ in cands]
    covered = []
    overlap_links = [[] for _ in refs]
    any_overlap = set()
    pairs = 0

    for i, ref in enumerate(refs):
        intersections = []
        hits = tree.query(ref.shape) if tree is not None else ()
        pairs += len(hits)
        if pairs > MAX_PAIRS:
            raise ValueError("Za wiele par geometrii (100 000). Zawęź zakres porównania.")
        for raw_j in hits:
            j = int(raw_j)
            cand = cands[j]
            overlap = ref.shape.intersection(cand.shape)
            area = overlap.area
            if area <= 0:
                continue
            any_overlap.add(j)
            intersections.append(overlap)
            overlap_links[i].append((j, area))
            if area >= MIN_LINK * min(ref.shape.area, cand.shape.area):
                iou = area/(ref.shape.area + cand.shape.area - area)
                ref_links[i].append((j, iou, area))
                cand_links[j].append(i)
        union_area = unary_union(intersections).area if intersections else 0
        covered.append(min(ref.shape.area, max(0., union_area)))

    rows = []
    accepted = set()
    states, a1_counts = Counter(), Counter()
    ious = []
    for i, ref in enumerate(refs):
        ref_area = ref.shape.area
        links = ref_links[i]
        j, iou, intersection = links[0] if len(links) == 1 else (None, None, None)
        matched = j is not None and len(cand_links[j]) == 1 and iou >= MIN_IOU
        status = "matched" if matched else "review" if covered[i] > 0 else "missing"
        states[status] += 1
        row = {
            "status": status, "referenceId": str(ref.obj.uid),
            "referenceA1": ref.a1, "referenceArea": round(ref_area, 4),
            "referenceVertices": ref.vertices, "coverage": min(1., covered[i]/ref_area),
            "uncoveredArea": round(max(0., ref_area-covered[i]), 4),
            "links": len(links), "overlapCount": len(overlap_links[i]),
            "candidateId": None, "candidateA1": None,
            "candidateArea": None, "candidateVertices": None, "iou": None,
            "areaDelta": None, "boundaryDistance": None, "a1Status": None,
        }
        cand = cands[j] if matched else None
        if matched:
            accepted.add(j)
            ious.append(iou)
            a1 = _a1_status(ref, cand)
            a1_counts[a1] += 1
            # Discrete vertex-to-boundary Hausdorff indicator, not a survey
            # error bound. Skip pathological products rather than hang UI.
            distance = (ref.shape.boundary.hausdorff_distance(cand.shape.boundary)
                        if ref.vertices*cand.vertices <= 2000000 else None)
            row.update(candidateId=str(cand.obj.uid), candidateA1=cand.a1,
                       candidateArea=round(cand.shape.area, 4),
                       candidateVertices=cand.vertices, iou=min(1., iou),
                       areaDelta=round(cand.shape.area-ref_area, 4),
                       boundaryDistance=round(distance, 4) if distance is not None and isfinite(distance) else None,
                       a1Status=a1)
        preview_indices = ([j] if matched else [idx for idx, _ in sorted(
            overlap_links[i], key=lambda item: (-item[1], item[0]))[:8]])
        rows.append((row, ref, preview_indices))

    # Missing and uncertain references first, then worst accepted matches.
    rank = {"missing": 0, "review": 1, "matched": 2}
    rows.sort(key=lambda t: (rank[t[0]["status"]],
                             t[0]["iou"] if t[0]["iou"] is not None else t[0]["coverage"]))
    displayed = []
    for row, ref, indices in rows[:MAX_ROWS]:
        row["preview"] = _preview(ref.shape, [cands[idx].shape for idx in indices])
        displayed.append(row)
    total_area = sum(r.shape.area for r in refs)
    return {
        "code": code, "unknownCrs": unknown_crs,
        "reference": _summary(reference, refs, ref_excluded),
        "candidate": _summary(candidate, cands, cand_excluded),
        "matched": states["matched"], "review": states["review"], "missing": states["missing"],
        "candidateOutsideReference": len(cands)-len(any_overlap),
        "candidateNotMatched": len(cands)-len(accepted),
        "referenceArea": round(total_area, 4),
        "uncoveredArea": round(max(0., total_area-sum(covered)), 4),
        "coverage": min(1., sum(covered)/total_area),
        "meanIoU": sum(ious)/len(ious) if ious else None,
        "a1": dict(a1_counts), "rows": displayed, "totalRows": len(rows),
        "truncated": len(rows) > MAX_ROWS,
    }
