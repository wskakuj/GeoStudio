"""Native 5310 subtraction from the same parcels shown as red by ownership_overlay.

Plan before mutation. The caller applies the plan in a single History
transaction, validates the resulting native geometry and keeps other records
byte-identical. Parcel boundaries are never changed. Only a cut result that
cannot be encoded directly may be reduced to the native 1 mm precision.
Separately, remove narrow disconnected red-boundary remnants requested by
the user, including remnants of an earlier cut. Never buffer the cut mask.
"""
from hashlib import sha256
from math import fsum
from shapely import set_precision, make_valid
from shapely.geometry import Polygon, MultiPolygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree
from shapely.errors import GEOSException
from shapely.validation import explain_validity

from geostudio.geomap import POINT_RE
from .geometry_6a import geometry_of, rings_from_shape
from .ownership_overlay import ownership_overlay

MAX_CUTS = 10000
MAX_VERTICES = 1000000
EPS = 1e-8
GRID = .001
MIN_NATIVE_AREA = .000001
# Long almost coincident edges can leave a strip much larger than
# a square millimetre despite being narrower than the coordinate grid.
# Allow only collapsed pieces within the cut boundary band, with a
# separate absolute cap. Never reuse the Ls reconciliation tolerance.
STRIP = .0015
MAX_COLLAPSED_AREA = .05

# Explicit cleanup rule, NOT a change to the precision/error tolerance.
# A small component alone is not evidence of a leftover. Require near
# coincident boundary and a narrow band; for >1 m² also elongated shape.
REMNANT_MAX_AREA = 100.
REMNANT_MICRO_AREA = 1.
REMNANT_MICRO_BAND = .05
REMNANT_BAND = 1.5
REMNANT_CONTACT = .003
REMNANT_CONTACT_FRACTION = .4
REMNANT_EFFECTIVE_WIDTH = 1.
REMNANT_ELONGATION = 40.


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


def _remove_boundary_remnants(result, mask):
    """Remove whole disconnected slivers only; never reshape kept parts.

    For tiny pieces require the whole polygon to lie within 5 cm of a
    red boundary. Larger pieces must be elongated, <=100 m², have
    effective width <=1 m and lie within 1.5 m of that boundary.
    At least 40% of the perimeter must coincide within 3 mm in both
    cases. This also recognizes previously cut native-grid remnants.
    Geometry alone cannot prove provenance, so ordinary compact small
    polygons and unrelated/distant fragments are deliberately excluded.
    """
    if result.is_empty:
        return result,0,0.
    kept=[]
    removed=[]
    contact_band=None
    bands={}
    for part in _polygons(result):
        area,length=part.area,part.length
        if area<=0 or area>REMNANT_MAX_AREA or length<=0 or part.distance(mask)>REMNANT_CONTACT:
            kept.append(part)
            continue
        micro=area<=REMNANT_MICRO_AREA
        if not micro and (2*area/length>REMNANT_EFFECTIVE_WIDTH or
                          length*length<REMNANT_ELONGATION*area):
            kept.append(part)
            continue
        if contact_band is None:
            contact_band=mask.boundary.buffer(REMNANT_CONTACT)
        if part.boundary.intersection(contact_band).length<REMNANT_CONTACT_FRACTION*length:
            kept.append(part)
            continue
        width=REMNANT_MICRO_BAND if micro else REMNANT_BAND
        if width not in bands:
            bands[width]=mask.boundary.buffer(width)
        if part.difference(bands[width]).area>EPS:
            kept.append(part)
            continue
        removed.append(part.area)
    if not removed:
        return result,0,0.
    # Preserve the exact coordinates and holes of each retained component.
    native=Polygon() if not kept else kept[0] if len(kept)==1 else MultiPolygon(kept)
    return native,len(removed),fsum(removed)


def _encoding_tolerance(shape):
    return max(.1,shape.area*1e-5)


def _shape_from_rings(rings):
    shape=Polygon()
    for ring in rings or []:
        shape=shape.symmetric_difference(Polygon(ring))
    return shape


def _check_native_result(result,native,mask):
    """Check the exact difference in double precision, also spatially."""
    if not native.is_valid:
        raise ValueError("Nie można bezpiecznie zapisać konturu na siatce 1 mm.")
    lost=result.difference(native)
    added=native.difference(result)
    difference=lost.area+added.area
    collapsed=[p for p in _polygons(result) if p.intersection(native).area<=EPS]
    filled=[Polygon(r) for p in _polygons(result) for r in p.interiors
            if Polygon(r).difference(native).area<=EPS]
    if (fsum(p.area for p in collapsed+filled)>MAX_COLLAPSED_AREA or
            difference>_encoding_tolerance(result) or
            native.intersection(mask).area>_encoding_tolerance(result)):
        raise ValueError("Wycięcie utraciłoby zbyt dużą powierzchnię na siatce 1 mm.")
    if collapsed or filled:
        band=mask.boundary.buffer(STRIP)
        if any(p.difference(band).area>EPS for p in collapsed+filled):
            raise ValueError("Wycięcie utraciłoby zbyt dużą powierzchnię poza pasem granicy działki.")
    if difference>EPS:
        strip=result.boundary.buffer(STRIP)
        if lost.difference(strip).area+added.difference(strip).area>EPS:
            raise ValueError("Korekta siatki 1 mm zmieniłaby obszar poza granicą wycięcia.")
    if native.intersection(mask.buffer(-STRIP)).area>EPS:
        raise ValueError("Po wycięciu pozostała powierzchnia wewnątrz czerwonej działki.")
    return lost.area,added.area


def _technical_overlap(shape,mask,result):
    """A representational edge residue must not move again on each import."""
    if result.is_empty:
        return False
    overlap=shape.intersection(mask)
    return (overlap.area<=min(_encoding_tolerance(result),.01*shape.area) and
            overlap.difference(mask.boundary.buffer(STRIP)).area<=EPS)


def _source_geometry(obj):
    """Accept an unambiguous single-ring self-touch, not a crossed polygon.

    Both polygonization and the existing settlement buffer(0) must agree.
    The original ring area must be preserved; no arbitrary polygon repair.
    """
    try:
        return geometry_of(obj),False
    except ValueError:
        parts=obj.display_parts
        if not obj.is_closed or len(parts)!=1:
            raise
        original=Polygon([(p.x,p.y) for p in parts[0]])
        if not explain_validity(original).startswith("Ring Self-intersection"):
            raise
        fixed=unary_union(_polygons(make_valid(original)))
        baseline=original.buffer(0)
        if (fixed.is_empty or not fixed.is_valid or
                fixed.geom_type not in {"Polygon","MultiPolygon"} or
                abs(fixed.area-original.area)>max(EPS,original.area*1e-10) or
                fixed.symmetric_difference(baseline).area>EPS):
            raise ValueError("Samoprzecięcie wydzielenia nie daje jednoznacznej powierzchni.")
        return fixed,True


def _encode_result(result, mask, anchor):
    """Try exact native encoding first; repair only precision-related failures."""
    if result.is_empty:
        return None,False,0.,0.
    try:
        rings=rings_from_shape(result,prefer_anchor=anchor)
        lost,added=_check_native_result(result,_shape_from_rings(rings),mask)
        return rings,False,lost,added
    except ValueError as original:
        if not result.is_valid or result.geom_type not in {"Polygon","MultiPolygon"}:
            raise
        if str(original) not in {
                "Kontur zanikł po zaokrągleniu do 1 mm.",
                "Po zaokrągleniu powstał niepoprawny kontur.",
                "Kontury poligonu mają niepoprawne relacje.",
                "Samoprzecięcie albo pusta część poligonu.",
                "Niepoprawnie zamknięty kontur P 0.",
                "Siatka 1 mm zmienia geometrię o zbyt dużą powierzchnię.",
                "Wycięcie utraciłoby zbyt dużą powierzchnię na siatce 1 mm.",
                "Wycięcie utraciłoby zbyt dużą powierzchnię poza pasem granicy działki.",
                "Korekta siatki 1 mm zmieniłaby obszar poza granicą wycięcia.",
                "Po wycięciu pozostała powierzchnia wewnątrz czerwonej działki.",
                "Nie można bezpiecznie zapisać konturu na siatce 1 mm."}:
            raise
        snapped=set_precision(result,GRID,mode="valid_output")
        pieces=[Polygon(poly.exterior.coords,[list(r.coords) for r in poly.interiors
                                               if Polygon(r).area>=MIN_NATIVE_AREA])
                for poly in _polygons(snapped) if poly.area>=MIN_NATIVE_AREA]
        # Drop the GEOS precision metadata: checks must compare against
        # the original exact difference, not a second snap-rounded result.
        native=set_precision(unary_union(pieces),0)
        rings=None if native.is_empty else rings_from_shape(native,prefer_anchor=anchor)
        lost,added=_check_native_result(result,_shape_from_rings(rings),mask)
        return rings,True,lost,added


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
        # Include directly adjacent components from an earlier import.
        # A disjoint ordinary polygon away from red never enters cleanup.
        hits=sorted(int(i) for i in tree.query(envelope.buffer(REMNANT_CONTACT),
                                               predicate="intersects"))
        if not hits:
            continue
        potential={i for i in hits if envelope.intersection(bounds[i]).area>EPS}
        try:
            try:
                shape,source_repaired=_source_geometry(obj)
            except (ValueError,ArithmeticError,GEOSException):
                if not potential:
                    continue
                raise
            nearby=[]
            for i in hits:
                if i not in masks:
                    try:
                        masks[i]=geometry_of(candidates[i].obj)
                    except (ValueError,ArithmeticError,GEOSException):
                        if i not in potential:
                            continue
                        raise
                if shape.distance(masks[i])<=REMNANT_CONTACT:
                    nearby.append(masks[i])
            if not nearby:
                continue
            mask=unary_union(nearby)
            overlap=shape.intersection(mask).area
            exact=shape.difference(mask) if overlap>EPS else shape
            if not exact.is_empty and exact.geom_type not in {"Polygon","MultiPolygon"}:
                raise ValueError("Wycięcie nie tworzy poprawnej powierzchni poligonowej.")
            technical=(overlap<=EPS or
                       (not source_repaired and _technical_overlap(shape,mask,exact)))
            # Do not repeatedly move a native edge due to sub-mm overlap.
            # Cleanup may still remove an entire qualified leftover component.
            result,remnant_count,remnant_area=_remove_boundary_remnants(
                shape if technical else exact,mask)
            if technical and not remnant_count:
                continue
            if (not obj.uid or uid_counts.get(obj.uid)!=1 or
                    doc.by_id.get(obj.uid) is not obj):
                raise ValueError("Wydzielenie nie ma jednoznacznego :ID.")
            rings,precision,precision_lost,precision_added=_encode_result(
                result,mask,(obj.points[0].x,obj.points[0].y))
            if not source_repaired and _shape_from_rings(rings).equals(shape):
                continue
            vertices+=sum(len(r) for r in rings or [])
            plan.append(dict(uid=obj.uid,index=int(entry.fid[1:]),rings=rings,
                             expected=result,mask=mask,
                             removed=shape.area-result.area+precision_lost-precision_added,
                             sourceRepaired=source_repaired,
                             remnantsRemoved=remnant_count,remnantAreaM2=remnant_area,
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
        _check_native_result(item["expected"],Polygon(),item["mask"])
    for item in changed:
        obj=doc.by_id.get(item["uid"])
        if obj is None or obj.code!="5310" or _records(doc,obj,non_points=True)!=item["records"]:
            raise ValueError("Wycięcie zmieniło atrybuty lub rekordy inne niż P.")
        actual=geometry_of(obj)
        _check_native_result(item["expected"],actual,item["mask"])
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
                sourceRepaired=sum(item["sourceRepaired"] for item in plan),
                remnantsRemoved=sum(item["remnantsRemoved"] for item in plan),
                remnantAreaM2=round(fsum(item["remnantAreaM2"] for item in plan),9),
                precisionLostM2=round(fsum(item["precisionLost"] for item in plan),9),
                precisionAddedM2=round(fsum(item["precisionAdded"] for item in plan),9),
                parcelFids=parcel_fids)
