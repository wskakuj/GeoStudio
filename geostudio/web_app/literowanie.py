"""Literowanie 5310 on the active GEO-MAP document.

Port of FORESTLY app/core/literacja.py, commit
d8280a4a9e9cfc19a65e22f5fe0ee2c9b7530757 (Literacja_UPUL 1.3).
The alphabet and complex/frontier order are retained. The geometry is read
from GeoStudio's native P0 contours, with robust centroids and STRtree
instead of flattened P records and exhaustive pair/edge scans.
No files are opened, saved or normalized by the planner.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from heapq import heappop, heappush
from math import isfinite
import re
from typing import Iterable

from shapely.errors import GEOSException
from shapely.geometry import box
from shapely.strtree import STRtree

from geostudio.geomap import FIELD_RE
from .geometry_6a import geometry_of


DEFAULT_TOLERANCE = 1.0
MAX_OBJECTS = 20_000
MAX_CANDIDATE_PAIRS = 2_000_000
ALLOWED_BASE = ["a", "b", "c", "d", "f", "g", "h", "i", "j", "k", "l", "m", "n", "o", "p", "r", "s", "t", "w", "x", "y", "z"]
ODDZIAL_RE = re.compile(r"^\s*([0-9]+)")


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


def validated_tolerance(value):
    if (type(value) not in (int, float) or not 0 <= value <= 1000
            or not isfinite(value)):
        raise ValueError("Tolerancja łączenia kompleksów musi wynosić 0–1000 m.")
    return float(value)


def _spatial_keys(positions):
    """FORESTLY spatial_order: normalized native X+Y, then X, then Y.

    Its variable names call X east and Y north; GEO-MAP stores X northing
    and Y easting. Retain the original numeric X/Y tie-break explicitly.
    """
    xmin=min(x for x,y in positions)
    ymin=min(y for x,y in positions)
    dx=max(max(x for x,y in positions)-xmin,1.0)
    dy=max(max(y for x,y in positions)-ymin,1.0)
    result=[]
    for x,y in positions:
        a,b=(x-xmin)/dx,(y-ymin)/dy
        result.append((-(a+b),-a,-b))
    return result


def _ordered_complexes(shapes, positions, tolerance):
    """Return lists of source indices in FORESTLY complex/frontier order."""
    tree=STRtree(shapes)
    adjacency=[set() for _ in shapes]
    examined=0
    for i,shape in enumerate(shapes):
        x0,y0,x1,y1=shape.bounds
        for raw in tree.query(box(x0-tolerance,y0-tolerance,
                                  x1+tolerance,y1+tolerance)):
            j=int(raw)
            if j<=i:
                continue
            examined+=1
            if examined>MAX_CANDIDATE_PAIRS:
                raise ValueError("Zbyt wiele nakładających się wydzieleń w jednym oddziale. Sprawdź topologię.")
            if shape.distance(shapes[j])<=tolerance:
                adjacency[i].add(j)
                adjacency[j].add(i)
    seen=set()
    components=[]
    for i in range(len(shapes)):
        if i in seen:
            continue
        stack=[i]
        seen.add(i)
        members=[]
        while stack:
            current=stack.pop()
            members.append(current)
            for nxt in adjacency[current]:
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        # Deterministic sum/ties in original source order.
        components.append(sorted(members))
    means=[(sum(positions[i][0] for i in c)/len(c),
            sum(positions[i][1] for i in c)/len(c)) for c in components]
    keys=_spatial_keys(means)
    for k in sorted(range(len(components)),key=lambda i:(keys[i],components[i][0])):
        members=components[k]
        local=_spatial_keys([positions[i] for i in members])
        ranked=sorted(zip(local,members))
        rank={i:n for n,(_,i) in enumerate(ranked)}
        # Same rule as FORESTLY: visit the best spatially ranked member of
        # the frontier adjacent to ANY already visited vertex, not just
        # the previous polygon. Restart only for another whole complex.
        frontier=[(0,ranked[0][1])]
        queued={ranked[0][1]}
        ordered=[]
        while frontier:
            _,i=heappop(frontier)
            ordered.append(i)
            for j in adjacency[i]:
                if j not in queued:
                    queued.add(j)
                    heappush(frontier,(rank[j],j))
        yield ordered


def _attr_indices(doc,obj,key):
    return [i for i in range(obj.start+1,obj.end)
            if (m:=FIELD_RE.match(doc.lines[i].rstrip(b"\r\n")))
            and m.group(1).upper()==key]


def validated_fallback_oddzial(value):
    """An explicit number for otherwise unnumbered 5310 objects only."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("Numer oddziału dla brakujących wydzieleń musi być tekstem z cyframi.")
    value=value.strip()
    if value and not re.fullmatch(r"[0-9]{1,128}",value):
        raise ValueError("Numer oddziału dla brakujących wydzieleń musi zawierać od 1 do 128 cyfr.")
    return value


def plan_literation(doc, tolerance=DEFAULT_TOLERANCE, *, fallback_oddzial=None,
                    area_id=None, area_number=None):
    tolerance=validated_tolerance(tolerance)
    fallback=validated_fallback_oddzial(fallback_oddzial)
    selected=[(f"f{i}",o) for i,o in enumerate(doc.objects) if o.code=="5310"]
    # Resolve missing numbers for each complete 5310 in the 5214 network.
    # Global lettering preserves existing numeric A1/A6; selected-area
    # lettering deliberately assigns its chosen number before ordering.
    auto_numbers={}
    selected_area=None
    forced_number=""
    needs_number=any(not (ODDZIAL_RE.match(o.fields.get("A1","")) or
                          ODDZIAL_RE.match(o.fields.get("A6",""))) for _,o in selected)
    if area_id is not None or needs_number:
        from .compartment_boundary import area_report
        areas=area_report(doc)["areas"]
        if area_id is not None:
            selected_area=next((a for a in areas if a["id"]==area_id),None)
            if selected_area is None:
                raise ValueError("Nie znaleziono oddziału. Przelicz podział 5214.")
            forced_number=validated_fallback_oddzial(area_number) or selected_area["defaultNumber"]
            if not forced_number:
                raise ValueError("Nie ustalono jednoznacznego numeru oddziału. Wpisz go w inspektorze.")
            members=set(selected_area["divisionIds"])
            selected=[(fid,obj) for fid,obj in selected if fid in members]
        else:
            for area in areas:
                if area["defaultNumber"]:
                    for fid in area["divisionIds"]:
                        auto_numbers[fid]=area["defaultNumber"]
    if not selected:
        raise ValueError("Na mapie nie znaleziono wydzieleń kodu 5310 w wybranym zakresie.")
    if len(selected)>MAX_OBJECTS:
        raise ValueError(f"Literowanie obsługuje maksymalnie {MAX_OBJECTS:,} wydzieleń w jednej mapie.")
    counts=Counter(o.uid for o in doc.objects if o.uid)
    groups=defaultdict(list)
    missing=[]
    invalid=[]
    fallback_count=0
    auto_count=0
    for fid,obj in selected:
        # A1 first, then A6, exactly as FORESTLY. Use an explicit user
        # supplied number only if neither source starts with a number.
        a1=obj.fields.get("A1","")
        a6=obj.fields.get("A6","")
        match=ODDZIAL_RE.match(a1)
        source="A1"
        if match is None:
            match=ODDZIAL_RE.match(a6)
            source="A6"
        if selected_area is not None:
            oddzial=forced_number
            source="5214"
        elif match is None:
            if fid in auto_numbers:
                oddzial=auto_numbers[fid]
                source="5214"
                auto_count+=1
            elif fallback:
                oddzial=fallback
                source="manual"
            else:
                missing.append(f"{obj.uid or fid} (wiersz {obj.start+1}, A1={a1[:60]!r}, A6={a6[:60]!r})")
                continue
        else:
            oddzial=match.group(1)
        if (not obj.uid or counts[obj.uid]!=1 or doc.by_id.get(obj.uid) is not obj or
                len(oddzial)>128 or
                any(len(_attr_indices(doc,obj,key))>1 for key in (b"ID",b"A1",b"A6")) or
                any(len(_attr_indices(doc,obj,key))!=int(key.decode() in obj.fields)
                    for key in (b"A1",b"A6"))):
            invalid.append(obj.uid or fid)
            continue
        try:
            shape=geometry_of(obj)
            center=shape.centroid
            if not all(isfinite(v) and abs(v)<1e9 for v in (*shape.bounds,center.x,center.y)):
                raise ValueError("Nieprawidłowe współrzędne.")
        except (ValueError,GEOSException):
            invalid.append(obj.uid)
            continue
        fallback_count+=source=="manual"
        groups[oddzial].append((fid,obj,shape,(center.x,center.y),source))
    if missing or invalid:
        messages=[]
        if missing:
            messages.append(f"Brak numeru oddziału w A1/A6: {len(missing)} wydzieleń (np. {', '.join(missing[:5])}). Nie rozpoznano jednoznacznego numeru z podziału 5214. Możesz podać numer oddziału dla brakujących wydzieleń w oknie literowania.")
        if invalid:
            messages.append(f"Nieprawidłowa geometria lub niejednoznaczne atrybuty/ID: {len(invalid)} wydzieleń (np. {', '.join(invalid[:5])}).")
        raise ValueError(" ".join(messages)+" Popraw mapę i ponów literowanie; niczego nie zmieniono.")
    rows=[]
    summary=[]
    for oddzial,group in sorted(groups.items(),key=lambda item:int(item[0])):
        shapes=[item[2] for item in group]
        positions=[item[3] for item in group]
        letters=forestry_letters()
        sequence=complex_count=changed=0
        first=last=""
        try:
            for complex_no,ordered in enumerate(_ordered_complexes(shapes,positions,tolerance),1):
                complex_count=complex_no
                for i in ordered:
                    fid,obj,shape,(x,y),source=group[i]
                    sequence+=1
                    after=oddzial+next(letters)
                    before=obj.fields.get("A1","")
                    if sequence==1:
                        first=after
                    last=after
                    changed+=before!=after
                    rows.append({"id":fid,"uid":obj.uid,"oddzial":oddzial,
                                 "oddzialSource":source,
                                 "complex":complex_no,"sequence":sequence,
                                 "before":before,"after":after,
                                 "tx":obj.fields.get("TX","").strip(),
                                 "areaM2":round(shape.area,2),
                                 "x":round(x,3),"y":round(y,3),
                                 "line":obj.start+1})
        except GEOSException as exc:
            raise ValueError(f"Nie można ustalić kompleksów oddziału {oddzial}. Sprawdź topologię.") from exc
        summary.append({"oddzial":oddzial,"count":len(group),"complexes":complex_count,
                        "changed":changed,"first":first,"last":last})
    changed=sum(item["changed"] for item in summary)
    return {"selected":len(selected),"changedObjects":changed,
            "unchanged":len(selected)-changed,"groups":summary,
            "complexes":sum(item["complexes"] for item in summary),
            "tolerance":tolerance,"fallbackOddzial":fallback,
            "fallbackCount":fallback_count,"autoCount":auto_count,
            "areaId":area_id,"number":forced_number,
            "crossingSkipped":len(selected_area["crossingIds"]) if selected_area else 0,
            "rows":rows,"canApply":bool(changed)}


def apply_literation(doc,report):
    """Apply the exact server preview in one source rewrite.

    Preserve every byte outside A1. As with ordinary 5310 attribute edits,
    insert any missing native L descriptors for changed objects; existing L
    records, P coordinates, A2/A6/TX, IDs and all other bytes are retained.
    The caller wraps this in the existing History transaction.
    """
    edits={}
    for row in report["rows"]:
        if row["before"]==row["after"]:
            continue
        uid=row["uid"]
        obj=doc.by_id.get(uid)
        if (obj is None or obj.code!="5310" or
                obj.fields.get("A1","")!=row["before"]):
            raise RuntimeError("Mapa zmieniła się od podglądu literowania.")
        existing=_attr_indices(doc,obj,b"A1")
        if len(existing)>1:
            raise ValueError("Niejednoznaczne pole A1.")
        value=b":A1["+row["after"].encode("ascii")+b"]"
        block=doc.lines[obj.start:obj.end]
        if existing:
            ix=existing[0]-obj.start
            original=block[ix]
            if not original.startswith(b":A1["):
                raise ValueError("Nietypowy zapis pola A1.")
            eol=original[len(original.rstrip(b"\r\n")):]
            block[ix]=value+eol
        else:
            ids=_attr_indices(doc,obj,b"ID")
            if len(ids)!=1:
                raise ValueError("Nie można bezpiecznie dodać A1 bez :ID.")
            ix=ids[0]-obj.start+1
            previous=block[ix-1]
            eol=previous[len(previous.rstrip(b"\r\n")):]
            if not eol:
                raise ValueError("Nie można bezpiecznie dodać rekordu A1.")
            block.insert(ix,value+eol)
        edits[uid]=(obj.start,obj.end,block,row["after"])
    if not edits:
        return 0
    output=[]
    cursor=0
    for start,end,block,_ in sorted(edits.values()):
        output.extend(doc.lines[cursor:start])
        output.extend(block)
        cursor=end
    output.extend(doc.lines[cursor:])
    doc.lines[:]=output
    doc._parse()
    # Descending order is safe with deferred reparse: earlier object spans
    # are unaffected by inserting records into a later object.
    labels=0
    for uid in sorted(edits,key=lambda uid:doc.by_id[uid].start,reverse=True):
        if doc.by_id[uid].fields.get("A1")!=edits[uid][3]:
            raise ValueError("Kontrola zapisu A1 nie powiodła się.")
        labels+=doc.ensure_native_label_records(uid,reparse=False)
    if labels:
        doc._parse()
    return labels
