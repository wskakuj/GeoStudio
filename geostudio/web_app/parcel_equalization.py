"""Exact equal-share adjustment of settled parcel areas, never geometry."""
from .reconciliation import allocate


def equal_amounts(amounts, target):
    """Add/subtract equally; use 1 m² remainder and cap negative at zero."""
    if not amounts or any(type(a) is not int or a<0 for a in amounts) or type(target) is not int or target<0:
        raise ValueError("Nieprawidłowe powierzchnie do wyrównania.")
    result=list(amounts)
    delta=target-sum(result)
    if delta>=0:
        q,r=divmod(delta,len(result))
        return [v+q+(i<r) for i,v in enumerate(result)]
    remaining=-delta
    while remaining:
        active=[i for i,v in enumerate(result) if v>0]
        if not active:
            raise ValueError("Nie można wyrównać ujemnych powierzchni.")
        q,r=divmod(remaining,len(active))
        for order,i in enumerate(active):
            take=min(result[i],q+(order<r))
            result[i]-=take
            remaining-=take
    return result


def equalize_parts(detail, target):
    """Split each current A1 total by original overlap before equal changes.

    A1 groups with zero settled area stay excluded (tiny/touching parts).
    Adjust individual physical polygons, then regroup to keep the existing
    Forestly export format. No group or other parcel is silently modified.
    """
    objects=[]
    for group_index,part in enumerate(detail):
        if not part["settledM2"] or not part.get("objectAreas"):
            continue
        values=part["objectAreas"]
        weights=[max(1,round(v["areaM2"]*1000000)) for v in values]
        baseline=allocate(weights,part["settledM2"])
        for value,amount in zip(values,baseline):
            objects.append((value["id"],group_index,part["a1"],amount))
    if not objects or len({o[0] for o in objects})!=len(objects):
        raise ValueError("Brak jednoznacznych rozliczonych poligonów do wyrównania.")
    objects.sort(key=lambda item:int(item[0][1:]))
    result=equal_amounts([o[3] for o in objects],target)
    by_group={}
    rows=[]
    for (fid,group_index,a1,old),new in zip(objects,result):
        by_group[group_index]=by_group.get(group_index,0)+new
        rows.append(dict(id=fid,a1=a1,beforeM2=old,settledM2=new,deltaM2=new-old))
    for group_index,amount in by_group.items():
        part=detail[group_index]
        part["settledM2"]=amount
        part["reason"]="Wyrównano równą różnicą do ewidencji"
        if amount==0:
            part["removedM2"]=0
    return rows
