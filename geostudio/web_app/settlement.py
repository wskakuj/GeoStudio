"""Read-only, code-specific 5216/5310 settlement for Inspector and Excel.

Use full VAL's contour interpretation and intersection algorithm. Unlike
VAL, keep every native object (even without A1/A2) and the unrounded
geometric areas, so a real sub-square-metre intersection is not lost.
The caller supplies the same baked document as full VAL for active masks.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from math import fsum, isfinite

from shapely.errors import GEOSException
from shapely.strtree import STRtree

from geostudio.geomap import POINT_RE
from .val_export import _shape, _parcel, intersection_area, MAX_OBJECTS, MAX_CANDIDATES

MAX_XLSX_ROWS = 100000
MAX_INSPECTOR_ROWS = 2000


@dataclass(frozen=True, slots=True)
class SettlementObject:
    fid: str
    uid: str
    label: str
    line: int
    shape: object
    warnings: tuple[str, ...]

    @property
    def area(self):
        return None if self.shape is None else float(self.shape.area)


def _record(doc, obj, fid):
    label = obj.fields.get("A1" if obj.code == "5310" else "A2", "").strip()
    if obj.code == "5216":
        label = _parcel(label) or label
    notes = []
    if not label:
        notes.append("Brak " + ("A1" if obj.code == "5310" else "A2"))
    points = [(p.point_type, p.x, p.y) for p in obj.points]
    bad = (any(not isfinite(x) or not isfinite(y) for _, x, y in points)
           or any(raw.startswith(b"P ") and not POINT_RE.match(raw.rstrip(b"\r\n"))
                  for raw in doc.lines[obj.start+1:obj.end]))
    geom = None
    if not bad:
        try:
            geom, repaired, legacy = _shape({"points": points, "bad": False})
            if geom is not None:
                if not geom.is_valid or not isfinite(geom.area):
                    geom = None
                else:
                    if repaired:
                        notes.append("Geometria naprawiona obliczeniowo")
                    if legacy:
                        notes.append("Starszy zapis P0")
                    if not obj.is_closed:
                        notes.append("Kontur domknięty obliczeniowo")
        except (ValueError, GEOSException, OverflowError):
            geom = None
    if geom is None:
        notes.append("Nieprawidłowa geometria")
    return SettlementObject(fid, obj.uid, label, obj.start+1, geom, tuple(notes))


class SettlementIndex:
    """Immutable geometry snapshot; STRtrees are reused across parcel picks."""

    def __init__(self, doc):
        selected = [(i, o) for i, o in enumerate(doc.objects)
                    if o.code in {"5216", "5310"}]
        if len(selected) > MAX_OBJECTS:
            raise ValueError("Za wiele działek i wydzieleń do rozliczenia.")
        parcels, divisions = [], []
        for i, obj in selected:
            target = parcels if obj.code == "5216" else divisions
            target.append(_record(doc, obj, f"f{i}"))
        self.parcels = tuple(parcels)
        self.divisions = tuple(divisions)
        self.parcel_by_id = {p.fid: p for p in parcels}
        self.valid_parcels = tuple(p for p in parcels if p.shape is not None)
        self.valid_divisions = tuple(d for d in divisions if d.shape is not None)
        self.parcel_tree = STRtree([p.shape for p in self.valid_parcels])
        self.division_tree = STRtree([d.shape for d in self.valid_divisions])
        self.a1_counts = Counter(d.label for d in divisions if d.label)
        self.a2_counts = Counter(p.label for p in parcels if p.label)
        self.invalid_parcels = len(parcels)-len(self.valid_parcels)
        self.invalid_divisions = len(divisions)-len(self.valid_divisions)

    def notes(self, obj, division):
        result = list(obj.warnings)
        counts = self.a1_counts if division else self.a2_counts
        if obj.label and counts[obj.label] > 1:
            result.append("Powtórzone " + ("A1" if division else "A2"))
        return "; ".join(result)

    @staticmethod
    def _pairs(obj, tree, records, budget, *, parcel_first):
        if obj.shape is None:
            return []
        indexes = sorted(tree.query(obj.shape))
        budget[0] += len(indexes)
        if budget[0] > MAX_CANDIDATES:
            raise ValueError("Za wiele potencjalnych przecięć do rozliczenia.")
        pairs = []
        for idx in indexes:
            other = records[int(idx)]
            try:
                parcel, division = ((obj, other) if parcel_first else (other, obj))
                # Same operand order in both reports and in VAL, including
                # floating-point behaviour for nearly coincident boundaries.
                area = float(intersection_area(parcel.shape, division.shape))
            except (ValueError, GEOSException, OverflowError) as exc:
                raise ValueError(f"Nie można obliczyć przecięcia {obj.fid} / {other.fid}.") from exc
            if not isfinite(area):
                raise ValueError("Nieprawidłowa powierzchnia przecięcia.")
            if area > 0:
                pairs.append((other, area))
        return pairs

    def parcel_report(self, fid):
        obj = self.parcel_by_id.get(fid)
        if obj is None or obj.shape is None:
            raise ValueError("Działka nie ma geometrii umożliwiającej rozliczenie.")
        pairs = self._pairs(obj, self.division_tree, self.valid_divisions, [0],
                            parcel_first=True)
        # The Inspector displays four decimal places in hectares. Omit
        # only positions that would display as 0.0000 ha; VAL and the
        # reconciliation/export paths retain their unrounded intersections.
        pairs = [(d,a) for d,a in pairs if a >= .5]
        total = fsum(a for _, a in pairs)
        return {
            "parcel": obj.label, "areaM2": obj.area,
            "count": len(pairs), "totalIntersectionM2": total,
            "differenceM2": obj.area-total,
            "invalidDivisions": self.invalid_divisions,
            "parcelWarnings": self.notes(obj, False),
            "truncated": len(pairs) > MAX_INSPECTOR_ROWS,
            "rows": [{"id": d.fid, "uid": d.uid, "a1": d.label,
                      "areaM2": area, "warnings": self.notes(d, True)}
                     for d, area in pairs[:MAX_INSPECTOR_ROWS]],
        }

    def division_reports(self):
        budget = [0]
        rows = 0
        for division in self.divisions:
            pairs = self._pairs(division, self.parcel_tree, self.valid_parcels, budget,
                                parcel_first=False)
            rows += max(1, len(pairs))
            if rows > MAX_XLSX_ROWS:
                raise ValueError("Za wiele wierszy przecięć do jednego pliku Excel (maks. 100 000).")
            yield division, pairs
