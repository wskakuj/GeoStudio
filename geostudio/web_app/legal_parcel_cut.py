"""Native 5310 subtraction from the same parcels shown as red by ownership_overlay.

Plan before mutation. The caller applies the plan in a single History
transaction, validates the resulting native geometry and keeps other records
byte-identical. Parcel boundaries are never changed. Only a cut result that
cannot be encoded directly may be reduced to the native 1 mm precision.
"""
from hashlib import sha256
from math import fsum
from shapely import set_precision
from shapely.geometry import Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree
from shapely.errors import GEOSException

from geostudio.geomap import POINT_RE
from .geometry_6a import geometry_of, rings_from_shape
from .ownership_overlay import ownership_overlay

MAX_CUTS = 10000
MAX_VERTICES = 1000000
EPS = 1e-8
GRID = .001
MIN_NATIVE_AREA = .000001
# At most 20 cm² of entirely disappearing components/holes per object.
# This is a fixed encoding safety limit, NOT the reconciliation tolerance.
MAX_COLLAPSED_AREA = .002


def _native_box(entry):
    y0, nx1, y1, nx0 = entry.bbox
    return box(-nx0, y0, -nx1, y1)


def _records(doc, obj, *, non_points=False):
    lines=doc.lines[obj.start:obj.end]
    if non_points:
        return tuple(line for line in lines if not POINT_RE.match(line.rstrip(b"\r\n")))
    return tuple(lines)


def _digest_other_records(doc, affected):
    digest=sha256()
    for obj in doc.objects:
        if obj.uid in affected:
            continue
        for line in _records(doc,obj):
            digest.update(line)
    return digest.digest()


def _polygons(shape):
    if shape.is_empty:
        return []
    if shape.geom_type=="Polygon":
        return [shape]
    if shape.geom_type in {"MultiPolygon","GeometryCollection"}:
        return [p for child in shape.geoms for p in _polygons(child)]
    return []


def _encoding_tolerance(shape):
    return max(.002,shape.area*1e-5)


def _encode_result(result, mask, anchor):
    """Try exact native encoding first; repair only precision-related failures.

    Snap-round the DIFFERENCE (never the inputs) using topology-aware GEOS
    precision. A zero-width ring can disappear, but an entire representable
    island or material hole must not silently disappear. Check against the
    original double-precision difference, not a second snapped comparison.
    The existing strict encoder remains unchanged for all other tools.
    """
    if result.is_empty:
        return None,False,0.,0.
    try:
        return rings_from_shape(result,prefer_anchor=anchor),False,0.,0.
    except ValueError as original:
        # Never use the precision fallback to bypass limits or repair an
        # invalid source polygon. Those remain explicit preflight failures.
        if not result.is_valid or result.geom_type not in {"Polygon","MultiPolygon"}:
            raise
        if str(original) not in {
                "Kontur zanikł po zaokrągleniu do 1 mm.",
                "Po zaokrągleniu powstał niepoprawny kontur.",
                "Kontury poligonu mają niepoprawne relacje.",
                "Samoprzecięcie albo pusta część poligonu.",
                "Niepoprawnie zamknięty kontur P 0.",
                "Siatka 1 mm zmienia geometrię o zbyt dużą powierzchnię."}:
            raise
        snapped=set_precision(result,GRID,mode="valid_output")
        # A lattice triangle can have 0.5 mm², below the native reader's
        # minimum polygon/ring area. Remove only those unencodable pieces.
        pieces=[]
        for poly in _polygons(snapped):
            if poly.area<MIN_NATIVE_AREA:
                continue
            holes=[list(r.coords) for r in poly.interiors
                   if Polygon(r).area>=MIN_NATIVE_AREA]
            pieces.append(Polygon(poly.exterior.coords,holes))
        native=set_precision(unary_union(pieces),0)
        if not native.is_valid:
            raise ValueError("Nie można bezpiecznie zapisać konturu na siatce 1 mm.") from original
        # Compare with double precision. set_precision(..., 0) above
        # prevents rounding the original expected geometry during checks.
        lost=result.difference(native)
        added=native.difference(result)
        difference=lost.area+added.area
        vanished=sum(p.area for p in _polygons(result)
                     if p.intersection(native).area<=EPS)
        filled=sum(Polygon(r).area for p in _polygons(result)
                   for r in p.interiors
                   if Polygon(r).difference(native).area<=EPS)
        if (vanished+filled>MAX_COLLAPSED_AREA or
                difference>_encoding_tolerance(result) or
                native.intersection(mask).area>_encoding_tolerance(result)):
            raise ValueError(
                "Wycięcie utraciłoby zbyt dużą powierzchnię na siatce 1 mm. "
                "Sprawdź przebieg granicy tego wydzielenia.") from original
        # Bound local displacement as well as total area. A tiny distant
        # island cannot be manufactured to compensate for a lost one.
        if difference>EPS:
            strip=result.boundary.buffer(.0015)
            if lost.difference(strip).area+added.difference(strip).area>EPS:
                raise ValueError("Korekta siatki 1 mm zmieniłaby obszar poza granicą wycięcia.") from original
        rings=None if native.is_empty else rings_from_shape(native,prefer_anchor=anchor)
        return rings,True,lost.area,added.area


def plan_cut(doc, map_entries, inventory, uid_counts):
    overlay=ownership_overlay(doc,inventory,map_entries)
    red=set(overlay["fids"])
    if not red:
        return []
    candidates=[entry for entry in map_entries if entry.fid in red]
    if not any(e.obj.code=="5310" for e in map_entries):
        return []
    # Index parcel bounds first. A malformed parcel can never be used as a
    # destructive mask; fail explicitly if a division might intersect it.
    bounds=[_native_box(e) for e in candidates]
    tree=STRtree(bounds)
    masks={}
    plan=[]
    vertices=0
    for entry in map_entries:
        obj=entry.obj
        if obj.code!="5310":
            continue
        envelope=_native_box(entry)
        hits=[int(i) for i in tree.query(envelope,predicate="intersects")
              if envelope.intersection(bounds[int(i)]).area>EPS]
        if not hits:
            continue
        try:
            shape=geometry_of(obj)
            for i in hits:
                if i not in masks:
                    masks[i]=geometry_of(candidates[i].obj)
            intersecting=[masks[i] for i in hits if shape.intersection(masks[i]).area>EPS]
            if not intersecting:
                continue
            if (not obj.uid or uid_counts.get(obj.uid)!=1 or
                    doc.by_id.get(obj.uid) is not obj):
                raise ValueError("Wydzielenie nie ma jednoznacznego :ID.")
            mask=unary_union(intersecting)
            result=shape.difference(mask)
            if not result.is_empty and result.geom_type not in {"Polygon","MultiPolygon"}:
                raise ValueError("Wycięcie nie tworzy poprawnej powierzchni poligonowej.")
            rings,precision,precision_lost,precision_added=_encode_result(
                result,mask,(obj.points[0].x,obj.points[0].y))
            vertices+=sum(len(r) for r in rings or [])
            plan.append(dict(uid=obj.uid,index=int(entry.fid[1:]),rings=rings,
                             expected=result,mask=mask,
                             removed=shape.area-result.area+precision_lost-precision_added,
                             precision=precision,precisionLost=precision_lost,
                             precisionAdded=precision_added,
                             records=_records(doc,obj,non_points=True)))
            if len(plan)>MAX_CUTS or vertices>MAX_VERTICES:
                raise ValueError("Przekroczono limit bezpiecznej partii wycięć.")
        except (ValueError,ArithmeticError,GEOSException) as exc:
            label=obj.fields.get("A1") or obj.uid or entry.fid
            raise ValueError(f"Nie wczytano ewidencji: nie można bezpiecznie wyciąć 5310 ({label}). {exc}") from exc
    return plan


def apply_cut(doc, plan):
    affected={item["uid"] for item in plan}
    before=_digest_other_records(doc,affected)
    old_count=len(doc.objects)
    deleted=[item for item in plan if item["rings"] is None]
    changed=[item for item in plan if item["rings"] is not None]
    # Process from the end, using the original object spans. Reparse once.
    for item in sorted(changed,key=lambda item:item["index"],reverse=True):
        doc.replace_polygon_components(item["uid"],item["rings"],
                                       reparse=False,preserve_vertices=True)
    if changed:
        doc._parse()
    if deleted:
        doc.delete_objects({item["uid"] for item in deleted})
    if len(doc.objects)!=old_count-len(deleted):
        raise ValueError("Nieoczekiwana liczba obiektów po wycięciu.")
    for item in deleted:
        if item["uid"] in doc.by_id:
            raise ValueError("Nie usunięto całkowicie przykrytego wydzielenia.")
        if (not item["expected"].is_empty and
                (not item["precision"] or item["expected"].area>MAX_COLLAPSED_AREA)):
            raise ValueError("Nie można usunąć całego zachowanego fragmentu.")
    for item in changed:
        obj=doc.by_id.get(item["uid"])
        if obj is None or obj.code!="5310" or _records(doc,obj,non_points=True)!=item["records"]:
            raise ValueError("Wycięcie zmieniło atrybuty lub rekordy inne niż P.")
        actual=geometry_of(obj)
        expected=item["expected"]
        tolerance=_encoding_tolerance(expected)
        if (actual.symmetric_difference(expected).area>tolerance or
                actual.intersection(item["mask"]).area>tolerance):
            raise ValueError("Geometria po zapisie na siatce 1 mm odbiega od wycięcia.")
    if _digest_other_records(doc,affected)!=before:
        raise ValueError("Wykryto zmianę poza wycinanymi wydzieleniami.")
    removed_indices=sorted(item["index"] for item in deleted)
    parcel_fids={}
    # Old parcel fIDs can shift when a fully covered 5310 is deleted.
    # Derive the remap from the stable order, not possibly duplicated :ID.
    for i,obj in enumerate(doc.objects):
        if obj.code!="5216" or not removed_indices:
            continue
        old=i
        for removed in removed_indices:
            if removed<=old:
                old+=1
            else:
                break
        if old!=i:
            parcel_fids["f"+str(old)]="f"+str(i)
    return dict(changed=bool(plan),deleted=len(deleted),trimmed=len(changed),
                removedM2=round(fsum(item["removed"] for item in plan),3),
                precisionAdjusted=sum(item["precision"] for item in plan),
                precisionLostM2=round(fsum(item["precisionLost"] for item in plan),9),
                precisionAddedM2=round(fsum(item["precisionAdded"] for item in plan),9),
                parcelFids=parcel_fids)
