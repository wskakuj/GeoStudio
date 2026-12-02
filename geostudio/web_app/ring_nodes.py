"""Contour-aware node operations for native GEO-MAP P0 polygons.

Only the relevant native P records are changed. Ring closures, separators,
GMW's extra whole-object closing P, and point suffixes are kept consistent.
Called within the workspace's atomic history transaction.
"""
from __future__ import annotations

from math import isfinite, hypot, gcd
from shapely.geometry import Polygon
from shapely.errors import GEOSException

from geostudio.geomap import POINT_RE
from .geometry_6a import geometry_of


def _rings(obj):
    indices=obj.ring_indices
    return [Polygon([(obj.points[i].x,obj.points[i].y) for i in ring])
            for ring in indices]


def _relation(a,b):
    if a.equals(b):
        return "equal"
    if a.contains(b) and a.boundary.disjoint(b):
        return "contains"
    if b.contains(a) and b.boundary.disjoint(a):
        return "within"
    if a.disjoint(b):
        return "disjoint"
    if a.touches(b) and a.intersection(b).geom_type in ("Point","MultiPoint"):
        return "touch"
    return "invalid"


def _depth(shapes,i):
    return sum(_relation(other,shapes[i])=="contains"
               for j,other in enumerate(shapes) if j!=i)


def shared_5310_insert_plan(obj,index,projected,candidates):
    """Plan identical native MAP points on truly coincident 5310 edges.

    If exact millimetre collinearity is unavailable near the click, first
    preserve the endpoints of the real common interval on EVERY involved
    edge. Insert the same rounded point between those anchors. This keeps
    the non-shared portions unchanged even when the shared edge is shorter
    than the selected edge, or when the selected edge is the shorter one.
    """
    eps=1e-6
    a,b=obj.points[index:index+2]
    dx,dy=b.x-a.x,b.y-a.y
    size=hypot(dx,dy)
    if size<=eps:
        raise ValueError("Nieprawidłowa krawędź poligonu.")

    def along(x,y):
        return ((x-a.x)*dx+(y-a.y)*dy)/size

    def offset(x,y):
        return abs((x-a.x)*dy-(y-a.y)*dx)/size

    at=along(*projected)
    matched=[]
    for other in candidates:
        if other is obj or other.code!="5310" or not other.is_closed:
            continue
        for i in other.vertex_indices:
            c,d=other.points[i:i+2]
            if c.point_type==0 or offset(c.x,c.y)>eps or offset(d.x,d.y)>eps:
                continue
            lo,hi=sorted((along(c.x,c.y),along(d.x,d.y)))
            lo,hi=max(0.,lo),min(size,hi)
            if hi-lo>eps and lo-.0015<=at<=hi+.0015:
                matched.append((other,i,c,d,lo,hi))
    px,py=(round(v,3) for v in projected)
    if not matched:
        return (px,py),[(obj,index,[(px,py)])]
    existing={(p.x,p.y) for _,_,c,d,_,_ in matched for p in (c,d)
              if hypot(p.x-projected[0],p.y-projected[1])<=.0015
              and eps<along(p.x,p.y)<size-eps}
    if len(existing)>1:
        raise ValueError("Niejednoznaczne istniejące węzły na wspólnej granicy 5310.")
    if existing:
        px,py=next(iter(existing))
        if (px,py)!=(round(px,3),round(py,3)):
            raise ValueError("Wspólny węzeł ma dokładność większą niż zapis MAP.")
    full=all({(c.x,c.y),(d.x,d.y)}=={(a.x,a.y),(b.x,b.y)}
             for _,_,c,d,_,_ in matched)
    common_lo=max(row[4] for row in matched)
    common_hi=min(row[5] for row in matched)
    # Prefer the existing exact grid solution when it is close to the click
    # AND safely within the common interval. Do not reject merely because
    # the integer lattice has no nearby collinear point.
    if not full and not existing and offset(px,py)>eps:
        ax,ay,bx,by=(round(v*1000) for v in (a.x,a.y,b.x,b.y))
        if (a.x,a.y,b.x,b.y)==(ax/1000,ay/1000,bx/1000,by/1000):
            g=gcd(abs(bx-ax),abs(by-ay))
            if g:
                step=round(at/size*g)
                qx=(ax+step*((bx-ax)//g))/1000
                qy=(ay+step*((by-ay)//g))/1000
                if (0<step<g and hypot(qx-projected[0],qy-projected[1])<=.006
                        and common_lo+.006<=along(qx,qy)<=common_hi-.006):
                    px,py=qx,qy
    target=(px,py)
    if min(hypot(px-a.x,py-a.y),hypot(px-b.x,py-b.y))<.006:
        raise ValueError("Kliknięto zbyt blisko istniejącego węzła.")
    anchors=[]
    if not full and offset(px,py)>eps:
        t=along(px,py)
        if not common_lo+.006<=t<=common_hi-.006:
            raise ValueError("Kliknięto zbyt blisko końca wspólnej granicy 5310.")
        # Each anchor is an actual existing vertex, not an interpolation.
        ends={(p.x,p.y) for p in (a,b)}
        ends.update((p.x,p.y) for _,_,c,d,_,_ in matched for p in (c,d))
        for position in (common_lo,common_hi):
            possible=[p for p in ends if abs(along(*p)-position)<=eps]
            if len(possible)!=1:
                raise ValueError("Niejednoznaczny koniec wspólnej granicy 5310.")
            point=possible[0]
            if point!=(round(point[0],3),round(point[1],3)):
                raise ValueError("Koniec wspólnej granicy ma dokładność większą niż zapis MAP.")
            anchors.append(point)
    plan=[]
    used=set()
    edges=[(obj,index,a,b,0.,size),*matched]
    for other,i,c,d,lo,hi in edges:
        t=along(px,py)
        endpoints={(c.x,c.y),(d.x,d.y)}
        if not lo-eps<=t<=hi+eps and target not in endpoints:
            raise ValueError("Punkt poza rzeczywistą wspólną granicą 5310.")
        if target not in endpoints and min(hypot(px-c.x,py-c.y),hypot(px-d.x,py-d.y))<.006:
            raise ValueError("Kliknięto zbyt blisko węzła sąsiedniego wydzielenia.")
        path=sorted(set([target,*anchors])-endpoints,key=lambda p:along(*p),
                    reverse=along(d.x,d.y)<along(c.x,c.y))
        if not path:
            continue
        # The selected interval must be strictly interior to this native
        # edge, and every new coordinate must fit the millimetre precision.
        low,high=sorted((along(c.x,c.y),along(d.x,d.y)))
        if any(not low+eps<along(*p)<high-eps for p in path):
            raise ValueError("Węzeł poza wskazaną krawędzią 5310.")
        if id(other) in used:
            raise ValueError("Niejednoznaczna krawędź wspólna kodu 5310.")
        used.add(id(other))
        plan.append((other,i,path))
    return target,plan


def validate_shared_5310_insert(doc,before):
    """An anchored millimetre rounding may redistribute a tiny area, but
    must not change the combined footprint or add an overlap.
    """
    from shapely.ops import unary_union

    after={uid:geometry_of(doc.by_id[uid]) for uid in before}
    old_union=unary_union(list(before.values()))
    new_union=unary_union(list(after.values()))
    # Sub-square-millimetre numerical allowance scaled for large coordinates.
    tolerance=max(1e-8,old_union.length*1e-9)
    if old_union.symmetric_difference(new_union).area>tolerance:
        raise ValueError("Wstawienie węzła zmieniłoby wspólny obrys wydzieleń 5310.")
    uids=list(before)
    for i,uid in enumerate(uids):
        for other in uids[:i]:
            old_overlap=before[uid].intersection(before[other]).area
            new_overlap=after[uid].intersection(after[other]).area
            if new_overlap>old_overlap+tolerance:
                raise ValueError("Wstawienie węzła stworzyłoby nakładkę wydzieleń 5310.")


def enclave_neighbors(doc,obj,index,candidates):
    """Match a complete hole ring to an opposite-parity same-code shell.

    An enclave and its matching hole always share their border, even when
    the general shared-node switch is off. Ordinary adjacent polygons don't
    acquire this behavior. Collinear extra vertices do not defeat equality.
    """
    eligible=[o for o in candidates if o is not obj and o.code==obj.code
              and o.is_closed and (len(obj.display_parts)>1 or len(o.display_parts)>1)]
    if not eligible:
        return set()
    parts=obj.ring_indices
    selected=next((i for i,r in enumerate(parts) if index in r[:-1]),None)
    if selected is None:
        raise ValueError("Wskazany punkt nie jest węzłem konturu.")
    shapes=_rings(obj)
    shape=shapes[selected]
    if not shape.is_valid:
        return set()
    depth=_depth(shapes,selected)%2
    matches=[]
    for other in eligible:
        try:
            rings=_rings(other)
            for i,ring in enumerate(rings):
                if (ring.is_valid and ring.equals(shape) and
                        _depth(rings,i)%2!=depth):
                    matches.append(other)
                    break
        except GEOSException:
            continue
    if len(matches)>1:
        raise ValueError("Granica enklawy jest niejednoznaczna.")
    if not matches:
        return set()
    other=matches[0]
    if not other.uid or doc.by_id.get(other.uid) is not other or sum(
            o.uid==other.uid for o in doc.objects)!=1:
        raise ValueError("Niejednoznaczny identyfikator enklawy lub jej otworu.")
    return {other.uid}


def enclave_collapse_target(doc,obj,index,candidates):
    """The selected simple triangle can disappear only into its exact hole.

    Return the native parent ID and a vertex on the matching hole. No
    unrelated triangle, exterior island or approximate match is deletable
    by this gesture. A hole with extra collinear nodes can still be filled.
    """
    rings=obj.ring_indices
    if len(rings)!=1 or len(rings[0])!=4 or index not in rings[0][:-1]:
        return None
    neighbors=enclave_neighbors(doc,obj,index,candidates)
    if not neighbors:
        return None
    parent=doc.by_id[next(iter(neighbors))]
    shapes=_rings(parent)
    child=geometry_of(obj)
    matches=[i for i,shape in enumerate(shapes)
             if shape.equals(child) and _depth(shapes,i)%2==1]
    if len(matches)!=1:
        return None
    return parent.uid,parent.ring_indices[matches[0]][0]


def _coordinates(raw,x,y):
    match=POINT_RE.match(raw.rstrip(b"\r\n"))
    eol=raw[len(raw.rstrip(b"\r\n")):]
    return (raw[:match.start(2)]+f"{x:.3f}   {y:.3f}".encode("ascii")
            +match.group(4)+eol)


def _flag(raw,flag):
    match=POINT_RE.match(raw.rstrip(b"\r\n"))
    if int(match.group(1))==flag:
        return raw
    return raw[:match.start(1)]+str(flag).encode("ascii")+raw[match.end(1):]


def _new(raw,x,y):
    match=POINT_RE.match(raw.rstrip(b"\r\n"))
    eol=raw[len(raw.rstrip(b"\r\n")):] or b"\n"
    return f"P {int(match.group(1))}   {x:.3f}   {y:.3f}".encode("ascii")+eol


def edit_multipart(doc,uid,*,moves=None,insert=None,delete=None,fill_hole=None):
    """Edit one multipart object; return 1 only when an empty hole is removed.

    Each unique native vertex is addressable by its original raw P index.
    A triangular hole may be removed; a triangular exterior never may.
    The dedicated fill_hole operation removes a whole matched hole, including
    any extra collinear vertices, during an atomic enclave collapse.
    The caller checks whether added area would overlap another same-code
    polygon before committing the history transaction.
    """
    obj=doc.by_id[uid]
    parts=obj.ring_indices
    if len(parts)<2 or sum(v is not None for v in (moves,insert,delete,fill_hole))!=1:
        raise ValueError("Nieprawidłowa edycja konturu wieloczęściowego.")
    indices=[i for part in parts for i in part]
    if indices!=list(range(len(indices))):
        raise ValueError("Nietypowe rekordy P0. Nie można bezpiecznie edytować.")
    tail=obj.points[len(indices):]
    if tail and (len(tail)!=1 or tail[0].point_type!=1 or
                 (tail[0].x,tail[0].y)!=(obj.points[0].x,obj.points[0].y)):
        raise ValueError("Nieprawidłowe globalne domknięcie P0.")
    records=[i for i in range(obj.start+1,obj.end)
             if POINT_RE.match(doc.lines[i].rstrip(b"\r\n"))]
    if (len(records)!=len(obj.points) or not records or
            records[-1]-records[0]+1!=len(records)):
        raise ValueError("Przeplatane rekordy P. Nie można bezpiecznie edytować.")
    raw=[doc.lines[i] for i in records]
    coords=[[(obj.points[i].x,obj.points[i].y) for i in ring[:-1]]
            for ring in parts]
    rows=[[raw[i] for i in ring] for ring in parts]
    old=_rings(obj)
    geometry_of(obj)
    kept=list(range(len(parts)))
    removed=0

    def locate(index):
        for r,part in enumerate(parts):
            if index in part[:-1]:
                return r,part.index(index)
        raise ValueError("Punkt zamykający kontur nie jest osobnym węzłem.")

    def valid_point(point):
        x,y=point
        if not all(isfinite(v) and abs(v)<1e9 for v in (x,y)):
            raise ValueError("Nieprawidłowe współrzędne.")
        return round(x,3),round(y,3)

    if moves is not None:
        for index,point in moves.items():
            r,i=locate(index)
            x,y=valid_point(point)
            coords[r][i]=(x,y)
            rows[r][i]=_coordinates(rows[r][i],x,y)
            if i==0:
                rows[r][-1]=_coordinates(rows[r][-1],x,y)
    elif insert is not None:
        index,points=insert
        r,i=locate(index)
        new=[valid_point(point) for point in points]
        if not new:
            raise ValueError("Brak punktów do wstawienia.")
        coords[r][i+1:i+1]=new
        rows[r][i+1:i+1]=[_new(rows[r][i],x,y) for x,y in new]
    else:
        r,i=locate(fill_hole if fill_hole is not None else delete)
        if fill_hole is not None or len(coords[r])<=3:
            if _depth(old,r)%2!=1:
                raise ValueError("Nie można usunąć węzła z poligonu trójkątnego.")
            if any(_relation(old[r],other)=="contains"
                   for j,other in enumerate(old) if j!=r):
                raise ValueError("Otwór zawiera inny kontur. Usuń go najpierw.")
            del coords[r],rows[r],kept[r]
            removed=1
        else:
            del coords[r][i]
            del rows[r][i]
            if i==0:
                rows[r][-1]=_coordinates(rows[r][-1],*coords[r][0])

    new=[Polygon(ring) for ring in coords]
    for ring,shape,k in zip(coords,new,kept):
        if (len(ring)<3 or len(set(ring))!=len(ring) or
                not shape.is_valid or shape.area<.000001 or
                shape.exterior.is_ccw!=old[k].exterior.is_ccw):
            raise ValueError("Edycja stworzyłaby nieprawidłowy kontur lub odwróciła jego kierunek.")
    # Don't allow a hole to escape its shell, touch its edge, or intersect
    # another ring. Existing point-touching separate islands stay valid.
    for i,shape in enumerate(new):
        for j in range(i):
            before=_relation(old[kept[i]],old[kept[j]])
            after=_relation(shape,new[j])
            if after=="invalid" or before=="invalid" or (
                    after!=before and {before,after}!={"touch","disjoint"}):
                raise ValueError("Edycja naruszyłaby granice otworów lub konturów.")
    # Keep every untouched P byte. Only closing flags may need adjustment
    # when a ring disappears. The final global sentinel is structural.
    for i,ring in enumerate(rows):
        # Preserve the final P 0 of imported multipart rings as well as
        # their global closing P 1; don't rewrite an untouched hole merely
        # because its outer shell was edited.
        original_last_flag=int(POINT_RE.match(ring[-1].rstrip(b"\r\n")).group(1))
        flag=0 if i<len(rows)-1 or (len(rows)>1 and original_last_flag==0) else 1
        ring[-1]=_flag(ring[-1],flag)
    output=[line for ring in rows for line in ring]
    if tail and len(rows)>1:
        output.append(_coordinates(raw[-1],*coords[0][0]))
    doc.lines[records[0]:records[-1]+1]=output
    doc._parse()
    geometry_of(doc.by_id[uid])
    return removed


def before_shapes(doc,uids):
    """Only enable additional overlap checks for multipart/enclave edits."""
    uids=set(uids)
    if not any(len(doc.by_id[uid].display_parts)>1 for uid in uids):
        return {}
    return {uid:geometry_of(doc.by_id[uid]) for uid in uids}


def validate_added_area(doc,before,code):
    """Do not fill a hole (or move its border) over an existing same-code object.

    Check actual new area after ALL linked objects have been changed, so the
    valid coordinated movement of an enclave and its hole remains possible.
    Existing unrelated overlaps are not modified or silently repaired.
    """
    if not before:
        return
    for uid,old in before.items():
        new=geometry_of(doc.by_id[uid])
        added=new.difference(old)
        if added.is_empty or added.area<=1e-10:
            continue
        x0,y0,x1,y1=added.bounds
        for other in doc.objects:
            if other.uid==uid or other.code!=code or not other.is_closed:
                continue
            if (max(p.x for p in other.points)<=x0 or min(p.x for p in other.points)>=x1
                    or max(p.y for p in other.points)<=y0 or min(p.y for p in other.points)>=y1):
                continue
            if added.intersection(geometry_of(other)).area>1e-9:
                raise ValueError("Zmiana nakłada się na inny poligon tego samego kodu. "
                                 "Aby wypełnić otwór, usuń najpierw jego enklawę.")
