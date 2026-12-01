"""Conservative polygonization of 5214 boundary lines for native 6900 labels.

No snapping, gap filling, parcel geometry changes or speculative numbering.
Only a bounded face with an unambiguous numeric A2 is eligible.
"""
from __future__ import annotations

import re
from shapely.geometry import LineString, Point
from shapely.ops import polygonize, unary_union
from shapely.errors import GEOSException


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


def number_placement(doc, boundary_uid):
    """Return ((text, northing, easting), notice) or (None, notice).

    The newly written/edited line must lie on the exterior boundary of
    exactly one eligible polygonized face. Number-like A2 values on the
    contributing 5214 segments must agree; cadastral names are not numbers.
    A 6900 already located in that face always takes precedence.
    """
    trigger=doc.by_id.get(boundary_uid)
    if trigger is None or trigger.code!="5214":
        return None,""
    supplied=(trigger.fields.get("A2") or "").strip()
    if supplied and not _number(supplied):
        return None,"A2 nie jest numerem oddziału (np. 70 lub 2a); nie dodano 6900."
    try:
        lines=[]
        chosen=[]
        total=0
        for obj in doc.objects:
            if obj.code!="5214":
                continue
            total+=len(obj.points)
            if total>100000:
                return None,"Za dużo punktów granic 5214 do automatycznego rozpoznania obwodu."
            for line in _lines(obj):
                lines.append((obj,line))
                if obj is trigger:
                    chosen.append(line)
        if not chosen or not lines:
            return None,"Brak granicy 5214 do zamknięcia."
        target=unary_union(chosen)
        network=unary_union([line for _,line in lines])
        candidates=[]
        ambiguous=False
        for face in polygonize(network):
            if face.is_empty or not face.is_valid or face.area<=0.000001:
                continue
            exterior=face.exterior
            if target.difference(exterior).length>max(1e-7,target.length*1e-12):
                continue
            numbers={_number(obj.fields.get("A2")) for obj,line in lines
                     if line.intersection(exterior).length>1e-7}
            numbers.discard("")
            if len(numbers)>1:
                ambiguous=True
                continue
            if len(numbers)==1:
                candidates.append((face,next(iter(numbers))))
        if ambiguous or len(candidates)>1:
            return None,"Niejednoznaczny obwód lub różne numery A2 — nie dodano 6900."
        if not candidates:
            return None,"Nie rozpoznano zamkniętego obwodu 5214 z numerem w A2."
        face,text=candidates[0]
        for obj in doc.objects:
            if obj.code!="6900" or not obj.points:
                continue
            points=[(p.x,p.y) for p in obj.points]
            center=(Point(points[0]) if len(set(points))==1 else
                    LineString(points).interpolate(.5,normalized=True))
            if face.covers(center):
                return None,"W obwodzie jest już numer oddziału 6900 — pozostawiono go bez zmian."
        center=face.representative_point()
        return (text,center.x,center.y),""
    except (GEOSException,ValueError):
        return None,"Nie można jednoznacznie odczytać geometrii granic 5214."
