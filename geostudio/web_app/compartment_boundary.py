"""Read-only partition of the complete 5214 line network, not individual rings.

GEOS nodes intersecting lines, then polygonizes every bounded face. A 5 mm
tolerance connects nearly coincident endpoints in the *derived* network;
never rewrite MAP vertices, close larger gaps or cut source 5310 polygons.
"""
from __future__ import annotations

import re
from hashlib import sha256
from shapely.geometry import LineString, MultiPoint, Point
from shapely.ops import polygonize_full, snap, unary_union
from shapely.errors import GEOSException
from shapely.strtree import STRtree
from .geometry_6a import geometry_of

BOUNDARY_TOLERANCE = .005


def _number(value):
    text=(value or "").strip()
    if not re.fullmatch(r"[0-9][\w./ -]{0,23}",text):
        return ""
    try:
        text.encode("cp1250")
    except UnicodeEncodeError:
        return ""
    return text


def _lines(obj):
    for part in obj.display_parts:
        coords=[(p.x,p.y) for p in part]
        if len(coords)>=2 and len(set(coords))>=2:
            line=LineString(coords)
            if line.length>0.001:
                yield line


def _label_center(obj):
    points=[(p.x,p.y) for p in obj.points]
    return (Point(points[0]) if len(set(points))==1 else
            LineString(points).interpolate(.5,normalized=True))


def boundary_areas(doc,*,with_diagnostics=False):
    """Return bounded faces, the derived lines, and the 6900 labels.

    Endpoint anchors may insert a nearly coincident vertex into a line,
    including an outer ring with no vertex at the end of a dividing line.
    All geometry remains in native northing/easting coordinates.
    """
    lines=[]
    anchors=[]
    total=0
    for obj in doc.objects:
        if obj.code!="5214":
            continue
        total+=len(obj.points)
        if total>100000:
            raise ValueError("Za dużo punktów granic 5214 (limit 100 000).")
        for line in _lines(obj):
            lines.append((obj,line))
            if not line.is_closed:
                anchors.extend((line.coords[0],line.coords[-1]))
    if not lines:
        result=([],[],[])
        return (*result,{"boundaries":0,"danglingSegments":0,"cutSegments":0,"invalidRings":0}) if with_diagnostics else result
    if len(anchors)>10000:
        raise ValueError("Za dużo końców linii 5214 (limit 10 000).")
    if anchors:
        reference=MultiPoint(sorted(set(anchors)))
        lines=[(obj,snap(line,reference,BOUNDARY_TOLERANCE)) for obj,line in lines]
    try:
        network=unary_union([line for _,line in lines])
        parts=list(network.geoms) if hasattr(network,"geoms") else [network]
        polygons,cuts,dangles,invalid=polygonize_full(parts)
        faces=[face for face in polygons.geoms
               if face.is_valid and not face.is_empty and face.area>0.000001]
        if len(faces)>512 or sum(len(f.exterior.coords)+sum(len(r.coords) for r in f.interiors)
                                  for f in faces)>200000:
            raise ValueError("Za dużo obszarów lub węzłów granic 5214.")
        faces.sort(key=lambda f:(f.bounds,-f.area,f.wkb))
        labels=[(obj,_label_center(obj)) for obj in doc.objects
                if obj.code=="6900" and obj.points and obj.fields.get("TX","").strip()]
        diagnostics={"boundaries":len({id(obj) for obj,_ in lines}),
                     "danglingSegments":len(dangles.geoms),"cutSegments":len(cuts.geoms),
                     "invalidRings":len(invalid.geoms)}
        result=(faces,lines,labels)
        return (*result,diagnostics) if with_diagnostics else result
    except GEOSException as exc:
        raise ValueError("Nie można odczytać geometrii sieci 5214.") from exc


def _face_numbers(face,lines):
    return sorted({_number(obj.fields.get("A2")) for obj,line in lines
                   if line.intersection(face.boundary).length>1e-7}-{""})


def _face_labels(face,labels):
    return [(obj,point) for obj,point in labels if face.covers(point)]


def number_placement(doc,boundary_uid):
    """Auto-create only when the edited line identifies one numbered face.

    A shared dividing line may border two faces. Never guess which side its
    A2 describes; the user can choose the desired face in Obszary 5214.
    """
    trigger=doc.by_id.get(boundary_uid)
    if trigger is None or trigger.code!="5214":
        return None,""
    supplied=(trigger.fields.get("A2") or "").strip()
    if supplied and not _number(supplied):
        return None,"A2 nie jest numerem oddziału. Obszary 5214 pozostają dostępne."
    try:
        faces,lines,labels=boundary_areas(doc)
        target_lines=[line for obj,line in lines if obj is trigger]
        if not target_lines:
            return None,"Brak granicy 5214."
        target=unary_union(target_lines)
        adjacent=[f for f in faces if target.intersection(f.boundary).length>1e-7]
        if len(adjacent)>1:
            return None,"Rozpoznano "+str(len(adjacent))+" obszary po obu stronach granicy. Wybierz obszar w zakładce Oddziały, aby wstawić numer."
        if not adjacent:
            return None,"Nie rozpoznano zamkniętego obwodu 5214."
        face=adjacent[0]
        if target.difference(face.boundary).length>max(1e-7,target.length*1e-12):
            return None,"Linia nie leży w całości na granicy jednego obszaru."
        numbers=_face_numbers(face,lines)
        if len(numbers)!=1:
            return None,"Brak jednoznacznego numeru A2. Wybierz obszar w zakładce Oddziały."
        if _face_labels(face,labels):
            return None,"W obwodzie jest już numer oddziału 6900 — pozostawiono go bez zmian."
        center=face.representative_point()
        return (numbers[0],center.x,center.y),""
    except (GEOSException,ValueError):
        return None,"Nie można jednoznacznie odczytać geometrii granic 5214."


def area_report(doc):
    """Partition all bounded faces; classify complete and crossing 5310.

    Whole divisions are selectable; crossing ones are reported separately
    rather than silently split or selected in two regions.
    """
    faces,lines,labels,diagnostics=boundary_areas(doc,with_diagnostics=True)
    shapes=[]
    fids=[]
    invalid=0
    if faces:
        for index,obj in enumerate(doc.objects):
            if obj.code!="5310":
                continue
            try:
                shape=geometry_of(obj)
            except (ValueError,GEOSException):
                invalid+=1
                continue
            shapes.append(shape)
            fids.append("f"+str(index))
            if len(shapes)>20000:
                raise ValueError("Za dużo wydzieleń 5310 do przypisania (limit 20 000).")
    index=STRtree(shapes) if shapes else None
    membership={}
    # Imported lines and 5310 can differ by millimetres. Treat a tiny
    # boundary sliver as belonging to the single region covering the
    # polygon within the same 5 mm tolerance. Never assign to two regions.
    if index is not None:
        for i,face in enumerate(faces):
            buffered=face.buffer(BOUNDARY_TOLERANCE)
            for j in sorted(map(int,index.query(face,predicate="intersects"))):
                shape=shapes[j]
                area=face.intersection(shape).area
                if area<=1e-6:
                    continue
                rank=2 if face.covers(shape) else 1 if area>shape.area*.5 and buffered.covers(shape) else 0
                membership.setdefault(j,[]).append((i,rank))
    insides=[[] for _ in faces];crossings=[[] for _ in faces]
    for j,candidates in membership.items():
        best=max(rank for _,rank in candidates)
        choices=[i for i,rank in candidates if rank==best]
        if best and len(choices)==1:
            insides[choices[0]].append(fids[j])
        else:
            for i,_ in candidates:
                crossings[i].append(fids[j])
    rows=[]
    for i,face in enumerate(faces):
        inside=insides[i]
        crossing=crossings[i]
        matched=_face_labels(face,labels)
        numbers=sorted({obj.fields["TX"].strip() for obj,_ in matched})
        suggestions=_face_numbers(face,lines)
        # Match the prefix convention of the existing literowanie tool.
        a1_counts={}
        inferred=set()
        a1_missing=0
        for fid in inside:
            fields=doc.objects[int(fid[1:])].fields
            match=re.match(r"^\s*([0-9]+)",fields.get("A1",""))
            fallback_match=match or re.match(r"^\s*([0-9]+)",fields.get("A6",""))
            if fallback_match:
                inferred.add(fallback_match.group(1))
            if match:
                key=match.group(1)
                a1_counts[key]=a1_counts.get(key,0)+1
            else:
                a1_missing+=1
        # Prefer the visible 6900, then boundary A2, then unanimous A1/A6.
        # Ambiguous labels are never guessed or truncated.
        candidates=numbers or suggestions or sorted(inferred)
        default_number=(candidates[0] if len(candidates)==1 and
                        re.fullmatch(r"[0-9]{1,128}",candidates[0]) else "")
        rings=[face.exterior,*face.interiors]
        # Browser geometry uses easting and negative northing.
        geometry=[[[y,-x] for x,y in ring.coords] for ring in rings]
        x0,y0,x1,y1=face.bounds
        rows.append({"id":"area-"+str(i+1),"areaM2":face.area,
                     "geometryKey":sha256(face.normalize().wkb).hexdigest(),
                     "defaultNumber":default_number,
                     "geometry":geometry,"bounds":[y0,-x1,y1,-x0],
                     "numbers":numbers,"numberCount":len(matched),
                     "numberUids":[obj.uid for obj,_ in matched if obj.uid],
                     "suggestions":suggestions,"divisionIds":inside,
                     "crossingIds":crossing,"a1Numbers":a1_counts,"a1Missing":a1_missing})
    return {"areas":rows,"invalidDivisions":invalid,
            "toleranceM":BOUNDARY_TOLERANCE,"diagnostics":diagnostics}


def placement_in_area(doc,area_id,text):
    if not isinstance(text,str) or not _number(text):
        raise ValueError("Wpisz numer oddziału (np. 70 lub 2a, maks. 24 znaki).")
    faces,_,labels=boundary_areas(doc)
    face=next((face for i,face in enumerate(faces) if area_id=="area-"+str(i+1)),None)
    if face is None:
        raise ValueError("Nie znaleziono obszaru. Odśwież podział 5214.")
    if _face_labels(face,labels):
        raise ValueError("Obszar ma już numer 6900. Edytuj istniejący numer na mapie.")
    point=face.representative_point()
    return _number(text),point.x,point.y
