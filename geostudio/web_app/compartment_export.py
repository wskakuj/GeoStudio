"""Lossless native object subsets of the existing 5214 partition.

Never cut a source polygon, invent a compartment number or silently drop a
record. A shared parcel/line is copied intact; crossing or unassigned 5310
and other unassigned records go to a clearly named review MAP.
"""
from __future__ import annotations

from collections import Counter
from io import BytesIO
from math import isfinite
import re
from zipfile import ZIP_DEFLATED, ZipFile

from shapely.errors import GEOSException
from shapely.geometry import GeometryCollection, LineString, Point, Polygon
from shapely.strtree import STRtree

from geostudio.geomap import EXT_RE, GeoMap
from .compartment_boundary import BOUNDARY_TOLERANCE, _label_center
from .geometry_6a import geometry_of


MAX_TOTAL_BYTES = 512 * 1024 * 1024
MAX_ARCHIVE_BYTES = 120 * 1024 * 1024
MAX_COPIES = 500_000


def _safe_name(value):
    # No path separators, reserved device names or trailing dots/spaces.
    return re.sub(r"[^\w-]+", "_", str(value), flags=re.UNICODE).strip("_")[:48]


def _area_name(row, index):
    numbers = row.get("numbers") or []
    hints = row.get("suggestions") or []
    name = row.get("name") or (numbers[0] if len(numbers) == 1 else "")
    if not name and not numbers:
        name = row.get("defaultNumber") or (hints[0] if len(hints) == 1 else "")
    suffix = _safe_name(name) or "bez_numeru"
    return f"Oddzial_{index + 1:03d}_{suffix}.MAP"


def _shape(obj):
    if obj.is_closed and obj.code != "5214":
        return geometry_of(obj)
    parts = []
    for part in obj.display_parts:
        coords = [(p.x, p.y) for p in part]
        if len(set(coords)) >= 2:
            parts.append(LineString(coords))
        elif coords:
            parts.append(Point(coords[0]))
    # A native P0 singleton or object with no drawable parts is retained
    # rather than making up a spatial membership.
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else GeometryCollection(parts)


def _intersects_in_dimension(face, shape):
    overlap = face.intersection(shape)
    if shape.area > 0:
        return overlap.area > 1e-6
    if shape.length > 0:
        return overlap.length > 1e-7
    return not overlap.is_empty


def _subset(doc, indices):
    """Keep original object spans byte-for-byte; recalculate EXT, N and CHK."""
    header = list(doc.lines[:doc.objects[0].start])
    xmin = ymin = float("inf")
    xmax = ymax = -float("inf")
    body = []
    for idx in indices:
        obj = doc.objects[idx]
        body.extend(doc.lines[obj.start:obj.end])
        for p in obj.points:
            if not (isfinite(p.x) and isfinite(p.y)):
                raise ValueError("Nieprawidłowe współrzędne w źródłowym MAP.")
            xmin, xmax = min(xmin, p.x), max(xmax, p.x)
            ymin, ymax = min(ymin, p.y), max(ymax, p.y)
    if xmin != float("inf"):
        for i, line in enumerate(header):
            match = EXT_RE.match(line)
            if match:
                extent = f"{xmin:.3f} {ymin:.3f} {xmax:.3f} {ymax:.3f}".encode("ascii")
                header[i] = line[:match.start(1)] + extent + line[match.end(4):]
                break
    subset = GeoMap(b"".join(header + body))
    if len(subset.objects) != len(indices):
        raise ValueError("Nie udało się zachować pełnych rekordów obiektów.")
    return subset.to_bytes()


def export_compartments(doc, report, *, source_name, prj=None, visual_warning=False):
    """Build one ZIP; all source records occur at least once in its MAPs.

    5310 membership follows exactly the existing 5 mm 5214 report. Other
    records use positive-dimensional spatial intersection (points use
    coverage). A 6900 number is assigned by the same label center as the
    report, never duplicated on a shared edge. Source 5214 lines remain
    intact even when a long object runs outside a face.
    """
    rows = report["areas"]
    if not rows:
        raise ValueError("Brak zamkniętych oddziałów 5214. Najpierw sprawdź podział.")
    faces = [Polygon([(-y, x) for x, y in row["geometry"][0]],
                     [[(-y, x) for x, y in ring] for ring in row["geometry"][1:]])
             for row in rows]
    if any(not face.is_valid or face.is_empty for face in faces):
        raise ValueError("Nieprawidłowy obszar 5214. Odśwież podział.")
    tree = STRtree(faces)
    buffers = [face.buffer(BOUNDARY_TOLERANCE) for face in faces]
    inside = {}
    crossing = set()
    for i, row in enumerate(rows):
        for fid in row["divisionIds"]:
            index = int(fid[1:])
            if index in inside:
                raise ValueError("Wydzielenie przypisane do kilku oddziałów.")
            inside[index] = i
        crossing.update(int(fid[1:]) for fid in row["crossingIds"])
    groups = [[] for _ in rows]
    review = []
    notes = []
    counts = Counter()
    copies = 0

    def issue(index, obj, reason):
        review.append(index)
        notes.append(f"f{index} | {obj.code} | {obj.uid or '(brak ID)'} | {reason}")

    for index, obj in enumerate(doc.objects):
        if obj.code == "5310":
            if index in inside:
                groups[inside[index]].append(index)
                copies += 1
            else:
                issue(index, obj, "5310 przecina granicę oddziału" if index in crossing
                      else "5310 poza oddziałami lub nieprawidłowa geometria")
            continue
        try:
            if obj.code == "6900" and obj.points:
                point = _label_center(obj)
                matches = sorted(int(i) for i in tree.query(point, predicate="intersects"))
                if len(matches) != 1:
                    issue(index, obj, "6900 poza oddziałem lub na wspólnej granicy")
                    continue
                shape = _shape(obj)
            else:
                shape = _shape(obj)
                if shape is None or shape.is_empty:
                    issue(index, obj, "Brak geometrii pozwalającej przypisać obiekt")
                    continue
                if obj.code == "5214":
                    candidates = tree.query(shape.buffer(BOUNDARY_TOLERANCE))
                    matches = sorted(int(i) for i in candidates
                                     if _intersects_in_dimension(buffers[int(i)], shape))
                else:
                    matches = sorted(int(i) for i in tree.query(shape, predicate="intersects")
                                     if _intersects_in_dimension(faces[int(i)], shape))
            if not matches:
                issue(index, obj, "Poza zamkniętymi oddziałami")
                continue
            for i in matches:
                groups[i].append(index)
            copies += len(matches)
            if len(matches) > 1:
                counts["sharedObjects"] += 1
            extends = shape is not None and any(not buffers[i].covers(shape) for i in matches)
            if extends:
                counts["extendingObjects"] += 1
            if len(matches) > 1 or extends:
                areas = ", ".join(rows[i]["id"] for i in matches)
                notes.append(f"f{index} | {obj.code} | {obj.uid or '(brak ID)'} | "
                             f"pełna kopia w: {areas}" +
                             ("; geometria wychodzi poza obszar" if extends else ""))
        except (ValueError, GEOSException):
            issue(index, obj, "Nieprawidłowa geometria — zachowano oryginalny rekord")
        if copies > MAX_COPIES:
            raise ValueError("Za dużo kopii obiektów. Zmniejsz zakres źródłowej mapy.")

    if copies + len(review) > MAX_COPIES:
        raise ValueError("Za dużo obiektów w eksporcie oddziałów.")
    covered = set(review)
    for indices in groups:
        covered.update(indices)
    if covered != set(range(len(doc.objects))):
        raise ValueError("Podział nie obejmuje wszystkich obiektów źródłowych.")

    report_lines = [
        f"GeoStudio — podział MAP: {source_name}",
        f"Oddziały: {len(rows)} | Obiekty źródłowe: {len(doc.objects)}",
        "",
        "Polityka: całe oryginalne rekordy MAP, bez automatycznego cięcia geometrii.",
        "5310 jest przypisany tylko do jednego rozpoznanego oddziału.",
        "Pozostałe obiekty przecinające oddziały, w tym długie granice 5214,",
        "mogą znaleźć się w kilku plikach i wystawać poza granicę oddziału.",
        "Nie sumuj takich kopii bez usunięcia duplikatów.",
        "DO_SPRAWDZENIA.MAP zachowuje nieprzypisane i przecinające 5310",
        "oraz inne obiekty bez jednoznacznego przypisania.",
        "Pliki zawierają natywne rekordy P/L i atrybuty; ustawienia GeoStudio",
        "z plików towarzyszących, biblioteki i rastry nie są częścią eksportu.",
        "Nie nadpisano mapy źródłowej.",
        "",
    ]
    if visual_warning:
        report_lines.append("UWAGA: źródło ma dodatkowe ustawienia wizualne GeoStudio.")
    diagnostics = report.get("diagnostics", {})
    if any(diagnostics.get(k) for k in ("danglingSegments", "cutSegments", "invalidRings")):
        report_lines.append(f"UWAGA: niezamknięte/nieprawidłowe elementy sieci 5214: {diagnostics}")
    archive = BytesIO()
    total_bytes = 0

    def write_map(zf, name, indices):
        nonlocal total_bytes
        if not indices:
            # Faces without any native boundary records are a broken partition.
            raise ValueError(f"Brak obiektów dla {name}. Sprawdź granice 5214.")
        # Bound uncompressed data before allocating a large output.
        raw_size = sum(len(line) for line in doc.lines[:doc.objects[0].start])
        raw_size += sum(sum(len(line) for line in doc.lines[doc.objects[i].start:doc.objects[i].end])
                        for i in indices)
        if total_bytes + raw_size > MAX_TOTAL_BYTES:
            raise ValueError("Podział przekracza limit 512 MB nieskompresowanych MAP.")
        raw = _subset(doc, indices)
        total_bytes += len(raw)
        zf.writestr(name, raw)
        if prj:
            zf.writestr(name[:-4] + ".prj", prj)
        if archive.tell() > MAX_ARCHIVE_BYTES:
            raise ValueError("Archiwum oddziałów przekracza 120 MB.")

    with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=4) as zf:
        for i, (row, indices) in enumerate(zip(rows, groups)):
            name = _area_name(row, i)
            write_map(zf, name, indices)
            report_lines.append(f"{name} | {row['areaM2']/10000:.4f} ha | "
                                f"{len(indices)} obiektów | {len(row['divisionIds'])} wydzieleń")
            if len(row.get("numbers") or []) > 1:
                report_lines.append("  Niejednoznaczne numery 6900: " + ", ".join(row["numbers"]))
            elif not row.get("name") and not row.get("numbers") and not row.get("defaultNumber"):
                report_lines.append("  Brak jednoznacznego numeru oddziału.")
        if review:
            write_map(zf, "DO_SPRAWDZENIA.MAP", review)
        report_lines.extend(["", f"Do sprawdzenia: {len(review)} obiektów",
                             f"Obiekty kopiowane do kilku MAP: {counts['sharedObjects']}",
                             f"Obiekty wykraczające poza obszar: {counts['extendingObjects']}",
                             "", "Szczegóły (fID | kod | ID | uwagi):", *notes])
        zf.writestr("Raport_podzialu.txt", ("\r\n".join(report_lines) + "\r\n").encode("utf-8-sig"))
    result = archive.getvalue()
    if len(result) > MAX_ARCHIVE_BYTES:
        raise ValueError("Archiwum oddziałów przekracza 120 MB.")
    return result, {"compartments": len(rows), "reviewObjects": len(review),
                    "sharedObjects": counts["sharedObjects"],
                    "extendingObjects": counts["extendingObjects"],
                    "sourceObjects": len(doc.objects), "copies": copies + len(review)}
