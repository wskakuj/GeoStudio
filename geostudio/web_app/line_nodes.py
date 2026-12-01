"""Native node editing for boundary lines, independent of polygon ring rules.

5214 is a line network even when an individual polyline is geometrically
closed. Keep original P suffixes, P0 separators, closure records and all
non-P records. Plan and validate every affected line before changing MAP.
"""
from __future__ import annotations

from math import hypot
from geostudio.geomap import POINT_RE
from geostudio.interactions import closest_point_on_edge
from .ring_nodes import _coordinates, _flag, _new

LINE_CODES=frozenset({"5214","2364","4588","5741","5200","5219","2613","6000","6301"})
MAX_LINE_NODES=10000


def is_line_node_object(obj):
    return obj.code=="5214" or (obj.code in LINE_CODES and not obj.is_closed)


def _xy(obj,index):
    point=obj.points[index]
    return point.x,point.y


def layout(obj):
    if not is_line_node_object(obj):
        raise ValueError("Obiekt nie jest edytowalną linią.")
    if not 2<=len(obj.points)<=MAX_LINE_NODES:
        raise ValueError("Linia wymaga 2–10 000 punktów.")
    positions={id(p):i for i,p in enumerate(obj.points)}
    parts=[]
    for part in obj.display_parts:
        indices=[positions[id(p)] for p in part]
        if len(indices)<2:
            raise ValueError("Nieprawidłowa część linii.")
        closed=_xy(obj,indices[0])==_xy(obj,indices[-1])
        if closed and len(indices)<4:
            raise ValueError("Nieprawidłowe domknięcie linii.")
        parts.append((indices,closed))
    flat=[i for indices,_ in parts for i in indices]
    if not flat or flat!=list(range(len(flat))):
        raise ValueError("Nietypowe rekordy P0 linii.")
    tail=list(range(len(flat),len(obj.points)))
    if tail and not (len(tail)==1 and all(closed for _,closed in parts)
                     and obj.points[tail[0]].point_type==1
                     and _xy(obj,tail[0])==_xy(obj,0)):
        raise ValueError("Nieprawidłowe globalne domknięcie linii.")
    if any(p.point_type not in (0,1) for p in obj.points):
        raise ValueError("Nieobsługiwane znaczniki P linii.")
    return parts,tail


def node_info(obj):
    if not is_line_node_object(obj):
        return None
    try:
        parts,_=layout(obj)
    except ValueError:
        return None
    return {"vertexParts":[indices[:-1] if closed else indices for indices,closed in parts],
            "segmentIndices":[i for indices,_ in parts for i in indices[:-1]],
            "vertexPartClosed":[closed for _,closed in parts],
            "lineNodeEditable":True}


def _part_for(obj,index,action):
    parts,_=layout(obj)
    for indices,closed in parts:
        allowed=indices[:-1] if action=="insert" or closed else indices
        if index in allowed:
            return indices,closed
    raise ValueError("Wskazany węzeł lub odcinek nie należy do linii.")


def source_position(obj,action,index,x=None,y=None,edge_radius=0):
    _part_for(obj,index,action)
    if action!="insert":
        return _xy(obj,index)
    a,b=_xy(obj,index),_xy(obj,index+1)
    px,py=closest_point_on_edge(x,y,*a,*b)
    if hypot(px-x,py-y)>max(.002,edge_radius):
        raise ValueError("Kliknij bezpośrednio na odcinku linii.")
    result=(round(px,3),round(py,3))
    if min(hypot(result[0]-p[0],result[1]-p[1]) for p in (a,b))<.006:
        raise ValueError("Kliknięto zbyt blisko istniejącego węzła.")
    return result


def line_plan(doc,obj,action,index,origin,destination,shared):
    """Plan same-code node or T-junction changes, never touch foreign codes."""
    plan={obj.uid:(action,index,destination)}
    if not shared:
        return plan
    tolerance=.005 if obj.code=="5214" else .0015
    def distance(point):
        return hypot(point[0]-origin[0],point[1]-origin[1])
    checked=0
    for other in doc.objects:
        if other is obj or other.code!=obj.code or not is_line_node_object(other):
            continue
        if not other.points:
            continue
        checked+=len(other.points)
        if checked>500000:
            raise ValueError("Za duża sieć linii dla edycji wspólnych węzłów.")
        xs=[p.x for p in other.points];ys=[p.y for p in other.points]
        if not (min(xs)-tolerance<=origin[0]<=max(xs)+tolerance and
                min(ys)-tolerance<=origin[1]<=max(ys)+tolerance):
            continue
        parts,_=layout(other)
        vertices=[i for indices,closed in parts
                  for i in (indices[:-1] if closed else indices)]
        matches=[i for i in vertices if distance(_xy(other,i))<=tolerance]
        if len(matches)>1:
            raise ValueError("Niejednoznaczny wspólny węzeł linii.")
        if matches:
            if action=="insert":
                continue
            op=(action,matches[0],destination)
        else:
            segments=[]
            for indices,_ in parts:
                for i in indices[:-1]:
                    a,b=_xy(other,i),_xy(other,i+1)
                    if a==b:
                        continue
                    px,py=closest_point_on_edge(*origin,*a,*b)
                    if distance((px,py))<=tolerance and min(
                        hypot(px-p[0],py-p[1]) for p in (a,b))>tolerance:
                        segments.append(i)
            if not segments:
                continue
            if len(segments)>1:
                raise ValueError("Niejednoznaczne połączenie z innym odcinkiem.")
            if action=="delete":
                raise ValueError("Węzeł jest połączeniem z inną linią. Wyłącz wspólne węzły, aby rozłączyć.")
            op=("insert",segments[0],destination)
        if not other.uid or doc.by_id.get(other.uid) is not other or other.uid in plan:
            raise ValueError("Niejednoznaczny identyfikator wspólnej linii.")
        plan[other.uid]=op
    return plan


def _patch(doc,obj,action,index,destination):
    parts,tail=layout(obj)
    _part_for(obj,index,action)
    records=[i for i in range(obj.start+1,obj.end)
             if POINT_RE.match(doc.lines[i].rstrip(b"\r\n"))]
    if (len(records)!=len(obj.points) or not records or
            records[-1]-records[0]+1!=len(records)):
        raise ValueError("Przeplatane rekordy P. Nie można bezpiecznie edytować linii.")
    raw=[doc.lines[i] for i in records]
    rows=[]
    first=None
    for indices,closed in parts:
        points=[_xy(obj,i) for i in indices]
        block=[raw[i] for i in indices]
        if index in indices:
            at=indices.index(index)
            if action=="move":
                points[at]=destination
                block[at]=_coordinates(block[at],*destination)
                if closed and at==0:
                    points[-1]=destination
                    block[-1]=_coordinates(block[-1],*destination)
            elif action=="insert":
                points.insert(at+1,destination)
                block.insert(at+1,_flag(_new(block[at],*destination),1))
            elif action=="delete":
                closing_flag=obj.points[indices[-1]].point_type
                del points[at];del block[at]
                if closed and at==0:
                    points[-1]=points[0]
                    block[-1]=_coordinates(block[-1],*points[0])
                elif not closed and at==len(points) and points:
                    block[-1]=_flag(block[-1],closing_flag)
            minimum=4 if closed else 2
            if len(points)<minimum or len(set(points[:-1] if closed else points))<(3 if closed else 2):
                raise ValueError("Linia musi zachować co najmniej 2 węzły (zamknięta: 3).")
            if any(hypot(a[0]-b[0],a[1]-b[1])<.0005 for a,b in zip(points,points[1:])):
                raise ValueError("Edycja złączyłaby dwa sąsiednie węzły linii.")
            if not closed and points[0]==points[-1] and len(points)<4:
                raise ValueError("Domknięty obwód wymaga co najmniej 3 wierzchołków.")
        if first is None:
            first=points[0]
        rows.extend(block)
    if tail:
        rows.append(_coordinates(raw[tail[0]],*first) if first!=_xy(obj,0) else raw[tail[0]])
    return records[0],records[-1]+1,rows


def apply_line_plan(doc,plan,code,uid_counts):
    patches=[]
    for uid,(action,index,destination) in plan.items():
        obj=doc.by_id.get(uid)
        if obj is None or obj.code!=code or uid_counts.get(uid)!=1:
            raise ValueError("Zablokowano zmianę innego kodu lub niejednoznacznej linii.")
        patches.append(_patch(doc,obj,action,index,destination))
    for start,end,rows in sorted(patches,reverse=True):
        doc.lines[start:end]=rows
    doc._parse()
