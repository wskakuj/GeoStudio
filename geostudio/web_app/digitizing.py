"""Read-only native geometry proposals for assisted manual digitizing.

Never invent closure across gaps or write source geometry. Every accepted
outline goes through the ordinary transactional create operation.
"""
from math import hypot, isfinite
from shapely.geometry import Point, LineString, Polygon, MultiPoint
from shapely.ops import substring, unary_union, polygonize_full
from shapely.errors import GEOSException

from .geometry_6a import geometry_of, creation_overlap

MAX_NETWORK_POINTS=200000
MAX_PATH_POINTS=500
MAX_FILL_AREAS=100


def native_point(value):
    if (not isinstance(value,list) or len(value)!=2 or
            any(type(v) not in (int,float) or not isfinite(v) or abs(v)>=1e9 for v in value)):
        raise ValueError("Nieprawidłowe współrzędne.")
    return Point(*value)


def _line_parts(obj):
    for part in obj.display_parts:
        coords=[(p.x,p.y) for p in part]
        if len(coords)<2:
            continue
        if obj.is_closed and len(coords)>=3 and coords[0]!=coords[-1]:
            coords.append(coords[0])
        if len(set(coords))>=2:
            line=LineString(coords)
            if line.length>.001:
                yield line


def _rounded(coords):
    points=[]
    for x,y in coords:
        p=[round(x,3),round(y,3)]
        if not points or p!=points[-1]:
            points.append(p)
    return points


def _path(line,a,b):
    if abs(a-b)<1e-9:
        return []
    return list(substring(line,a,b).coords)


def boundary_paths(objects,start,end,tolerance,from_sketch):
    start,end=native_point(start),native_point(end)
    if (type(tolerance) not in (int,float) or not isfinite(tolerance)
            or not .002<=tolerance<=20 or type(from_sketch) is not bool):
        raise ValueError("Nieprawidłowy zasięg śledzenia.")
    if start.distance(end)<=.003:
        raise ValueError("Wskaż dwa różne miejsca granicy.")
    proposals=[]
    total=0
    start_tol=.002 if from_sketch else tolerance
    try:
        for fid,obj in objects:
            total+=len(obj.points)
            if total>MAX_NETWORK_POINTS:
                raise ValueError("Za dużo węzłów granic. Przybliż mapę.")
            for line in _line_parts(obj):
                if line.distance(start)>start_tol or line.distance(end)>tolerance:
                    continue
                a,b=line.project(start),line.project(end)
                if abs(a-b)<.003:
                    continue
                paths=[_path(line,a,b)]
                # On a closed contour both directions are meaningful.
                if line.is_closed:
                    if a<b:
                        wrap=_path(line,b,line.length)+_path(line,0,a)
                        paths.append(list(reversed(wrap)))
                    else:
                        paths.append(_path(line,a,line.length)+_path(line,0,b))
                for raw in paths:
                    points=_rounded(raw)
                    if len(points)<2 or len(points)>MAX_PATH_POINTS:
                        continue
                    length=sum(hypot(q[0]-p[0],q[1]-p[1])
                               for p,q in zip(points,points[1:]))
                    if length<=.003:
                        continue
                    # Rank precise endpoint agreement before path length.
                    score=line.distance(start)+line.distance(end)
                    proposals.append((score,length,{"fid":fid,"code":obj.code,
                        "points":points,"lengthM":length}))
    except GEOSException as exc:
        raise ValueError("Nie można odczytać wskazanej granicy.") from exc
    proposals.sort(key=lambda item:(round(item[0],3),item[1],item[2]["fid"]))
    paths=[]
    seen=set()
    for _,_,row in proposals:
        key=tuple(tuple(p) for p in row["points"])
        if key in seen:
            continue
        seen.add(key)
        paths.append(row)
        if len(paths)>=12:
            break
    if not paths:
        raise ValueError("Brak wspólnego konturu między punktami (maks. 500 węzłów). Wskaż punkty na tej samej granicy.")
    return paths


def empty_face(doc,point,codes):
    """Single-face compatibility helper."""
    return empty_faces(doc,point,codes)[0]


def empty_faces(doc,point,codes,previous_points=None):
    """Combine exact, edge-adjacent empty faces from one native network.

    Recompute all selected faces from click positions at the current revision;
    never trust a client-provided outline or fill across a gap. Return one
    simple exterior and the distinct accepted click positions.
    """
    if previous_points is None:
        previous_points=[]
    if not isinstance(previous_points,list) or len(previous_points)>MAX_FILL_AREAS:
        raise ValueError("Można połączyć maksymalnie 100 pustych obszarów.")
    seeds=[native_point(p) for p in [*previous_points,point]]
    if (not isinstance(codes,list) or not codes or any(not isinstance(c,str) for c in codes)
            or "5310" not in codes or not set(codes)<={"5310","5214","5216","5220","5230"}):
        raise ValueError("Wybierz prawidłowe kody granic.")
    selected=set(codes)
    lines=[]
    occupied=[]
    malformed=[]
    count=0
    try:
        for obj in doc.objects:
            if obj.code not in selected:
                continue
            count+=len(obj.points)
            if count>MAX_NETWORK_POINTS:
                raise ValueError("Sieć przekracza 200 000 punktów. Wypełnij obrys ręcznie lub wyłącz dodatkowe kody.")
            if obj.code=="5310" and obj.is_closed:
                try:
                    shape=geometry_of(obj)
                except (ValueError,GEOSException):
                    # An unrelated malformed legacy object must not disable
                    # digitizing throughout the entire document. Never repair
                    # or invent its occupied area: use its conservative native
                    # extent as a local exclusion zone.
                    extent=MultiPoint([(p.x,p.y) for p in obj.points]).envelope
                    if extent.is_empty:
                        raise ValueError("Nie można ustalić położenia nieprawidłowego obrysu 5310.")
                    label=obj.uid or "(bez ID)"
                    if any(extent.covers(seed) for seed in seeds):
                        raise ValueError(
                            f"Wskazane miejsce leży w zasięgu nieprawidłowego obrysu 5310 (ID: {label}). "
                            "Popraw topologię tego obiektu.")
                    malformed.append((extent,label))
                else:
                    if any(shape.covers(seed) for seed in seeds):
                        raise ValueError("Wskazane miejsce jest już zajęte przez 5310 lub leży na jego granicy.")
                    occupied.append(shape)
            lines.extend(_line_parts(obj))
        if not lines:
            raise ValueError("Brak granic do wypełnienia.")
        # Noding uses actual intersections, not a viewport rectangle or
        # heuristic gap closure. Exterior/unbounded regions cannot be filled.
        network=unary_union(lines)
        parts=list(network.geoms) if hasattr(network,"geoms") else [network]
        polygons,_,_,_=polygonize_full(parts)
        faces=list(polygons.geoms)
        face=None
        selected_ids=set()
        selected_points=[]
        for seed in seeds:
            choices=[(i,p) for i,p in enumerate(faces) if p.contains(seed) and p.is_valid]
            if len(choices)!=1:
                raise ValueError("Nie znaleziono zamkniętego pustego obszaru. Sprawdź szczeliny lub kody granic.")
            face_id,part=choices[0]
            if face_id in selected_ids:
                continue
            if len(selected_ids)>=MAX_FILL_AREAS:
                raise ValueError("Można połączyć maksymalnie 100 pustych obszarów.")
            if part.interiors:
                raise ValueError("Obszar zawiera wewnętrzne wyspy/otwory. Wymaga ręcznego wkreślania.")
            if face is None:
                face=part
            else:
                if face.boundary.intersection(part.boundary).length<=0:
                    raise ValueError("Dołączany obszar musi mieć wspólną krawędź z wybranym obrysem.")
                joined=face.union(part)
                if joined.geom_type!="Polygon" or not joined.is_valid:
                    raise ValueError("Wybrane obszary nie tworzą jednego prawidłowego poligonu.")
                face=joined
            selected_ids.add(face_id)
            selected_points.append([seed.x,seed.y])
        for extent,label in malformed:
            if face.intersects(extent):
                raise ValueError(
                    f"Wybrany obszar styka się z zasięgiem nieprawidłowego obrysu 5310 (ID: {label}). "
                    "Popraw topologię tego obiektu.")
        if face.interiors:
            raise ValueError("Obszar zawiera wewnętrzne wyspy/otwory. Wymaga ręcznego wkreślania.")
        coords=_rounded(list(face.exterior.coords)[:-1])
        if coords and coords[0]==coords[-1]:
            coords.pop()
        if not 3<=len(coords)<=MAX_PATH_POINTS:
            raise ValueError("Obrys ma więcej niż 500 węzłów lub jest zbyt mały.")
        fitted=Polygon(coords)
        if not fitted.is_valid or fitted.area<=1e-6 or not all(fitted.contains(seed) for seed in seeds):
            raise ValueError("Obrys jest nieprawidłowy po zaokrągleniu MAP.")
        # Repeat after MAP-grid rounding, which can move a boundary.
        for extent,label in malformed:
            if fitted.intersects(extent):
                raise ValueError(
                    f"Obrys po zaokrągleniu styka się z nieprawidłowym 5310 (ID: {label}). "
                    "Popraw topologię tego obiektu.")
        if any(creation_overlap(fitted,shape) for shape in occupied):
            raise ValueError("Obrys nakłada się na istniejący 5310.")
        return coords,selected_points
    except GEOSException as exc:
        raise ValueError("Nie można bezpiecznie wyznaczyć zamkniętego obszaru.") from exc


def compartment_number(doc,candidate):
    """Same numbering precedence as the compartment inspector; no guesses."""
    from .compartment_boundary import area_report, BOUNDARY_TOLERANCE
    matches=[]
    for area in area_report(doc)["areas"]:
        rings=[[( -y,x) for x,y in ring] for ring in area["geometry"]]
        shape=Polygon(rings[0],rings[1:])
        if (shape.covers(candidate) or
                (shape.buffer(BOUNDARY_TOLERANCE).covers(candidate) and
                 shape.intersection(candidate).area>candidate.area*.5)):
            matches.append(area["defaultNumber"])
    if len(matches)!=1 or not matches[0]:
        raise ValueError("Brak jednoznacznego numeru oddziału dla całego poligonu. Wpisz A1 ręcznie.")
    return matches[0]
