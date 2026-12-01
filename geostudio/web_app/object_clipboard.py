"""Native document-local clipboard. Clients never supply MAP records."""
from copy import deepcopy
from math import isfinite
import uuid

from geostudio.geomap import FIELD_RE, POINT_RE

MAX_OBJECTS=500
MAX_POINTS=50000
MAX_BYTES=16*1024*1024


def capture(doc,selected,counts,styles,labels,live_items):
    """Snapshot native records and visual state, independent of later edits."""
    chosen={o.uid for o in selected}
    sheet=styles.get("cartography:sheet",{})
    groups=sheet.get("groups",{})
    items=[]
    for item in live_items:
        ids=groups.get(item["id"],[])
        if ids and chosen.intersection(ids):
            chosen.update(ids)
            items.append((deepcopy(item),list(ids)))
    if not chosen or len(chosen)>MAX_OBJECTS:
        raise ValueError("Schowek obsługuje maksymalnie 500 obiektów.")
    objects=[]
    total_bytes=total_points=0
    xmin=ymin=float("inf")
    xmax=ymax=float("-inf")
    for obj in doc.objects:
        if obj.uid not in chosen:
            continue
        if not obj.uid or counts.get(obj.uid)!=1 or not obj.points:
            raise ValueError("Kopiowanie wymaga jednoznacznego ID i poprawnej geometrii.")
        records=tuple(doc.lines[obj.start:obj.end])
        ids=[m for raw in records if (m:=FIELD_RE.match(raw.rstrip(b"\r\n"))) and m.group(1).upper()==b"ID"]
        points=[m for raw in records if (m:=POINT_RE.match(raw.rstrip(b"\r\n")))]
        if len(ids)!=1 or len(points)!=len(obj.points):
            raise ValueError("Niejednoznaczne rekordy źródłowe obiektu.")
        total_bytes+=sum(map(len,records))
        total_points+=len(points)
        if total_bytes>MAX_BYTES or total_points>MAX_POINTS:
            raise ValueError("Za duże zaznaczenie do skopiowania.")
        for p in obj.points:
            if not all(isfinite(v) and abs(v)<1e9 for v in (p.x,p.y)):
                raise ValueError("Niepoprawne współrzędne kopiowanego obiektu.")
            xmin=min(xmin,p.x);xmax=max(xmax,p.x)
            ymin=min(ymin,p.y);ymax=max(ymax,p.y)
        objects.append({"uid":obj.uid,"records":records,"style":deepcopy(styles.get(obj.uid,{})),
                        "labels":deepcopy(labels.get(obj.uid,{}))})
    if len(objects)!=len(chosen):
        raise ValueError("Nie znaleziono wszystkich obiektów zaznaczonej grupy.")
    return {"objects":objects,"items":items,"center":((xmin+xmax)/2,(ymin+ymax)/2)}


def translated(doc,snapshot,x,y):
    if any(type(v) not in (int,float) or not isfinite(v) or abs(v)>=1e9 for v in (x,y)):
        raise ValueError("Wybierz prawidłowe miejsce wklejenia.")
    dx=round(x-snapshot["center"][0],3)
    dy=round(y-snapshot["center"][1],3)
    existing=set(doc.by_id)
    mapping={}
    lines=[]
    styles={}
    labels={}
    items=[]
    groups={}
    eol=b"\r\n" if doc.lines[0].endswith(b"\r\n") else b"\n"
    for obj in snapshot["objects"]:
        uid=str(uuid.uuid4()).upper()
        while uid in existing:
            uid=str(uuid.uuid4()).upper()
        existing.add(uid)
        mapping[obj["uid"]]=uid
        for raw in obj["records"]:
            text=raw.rstrip(b"\r\n")
            ending=raw[len(text):] or eol
            field=FIELD_RE.match(text)
            if field and field.group(1).upper()==b"ID":
                text=b":ID["+uid.encode("ascii")+b"]"
            elif (point:=POINT_RE.match(text)):
                nx=round(float(point.group(2))+dx,3)
                ny=round(float(point.group(3))+dy,3)
                if not all(isfinite(v) and abs(v)<1e9 for v in (nx,ny)):
                    raise ValueError("Kopia przekracza zakres współrzędnych MAP.")
                text=(text[:point.start(2)]+f"{nx:.3f}".encode("ascii")+
                      b"   "+f"{ny:.3f}".encode("ascii")+point.group(4))
            # L records store relative offsets, so they translate with P.
            lines.append(text+ending)
        if obj["style"]:
            styles[uid]=deepcopy(obj["style"])
        if obj["labels"]:
            shifted={}
            for field,xy in obj["labels"].items():
                nx,ny=round(xy[0]+dx,3),round(xy[1]+dy,3)
                if not all(isfinite(v) and abs(v)<1e9 for v in (nx,ny)):
                    raise ValueError("Kopia etykiety przekracza zakres współrzędnych.")
                shifted[field]=[nx,ny]
            labels[uid]=shifted
    for item,ids in snapshot["items"]:
        new_id=uuid.uuid4().hex
        items.append({**item,"id":new_id,"x":item["x"]+dy,"y":item["y"]-dx})
        groups[new_id]=[mapping[uid] for uid in ids]
    return {"uids":list(mapping.values()),"lines":lines,"styles":styles,"labels":labels,
            "items":items,"groups":groups,"eol":eol}
