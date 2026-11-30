"""Read-only Shapefile ZIP exporter for current native GEO-MAP objects.

SHP axes are easting/northing (the reverse of native GEO-MAP X/Y).
Never connect separate P0 parts, invent a projection or repair a source polygon.
"""
from io import BytesIO
import json
from zipfile import ZipFile, ZIP_DEFLATED

import shapefile
from shapely.geometry.polygon import orient

from .geometry_6a import geometry_of

MAX_EXPORT_BYTES = 120 * 1024 * 1024
FIELDS = ("A1", "A2", "A3", "A4", "A5", "A6", "TX", "MP", "KR")
# Closed administrative boundaries and the 4100 mark are lines, not areas.
LINE_CODES = {"5214", "4100", "6900", "7900", "6000", "6301", "2364"}


def _dbf_text(value):
    # dBASE character widths count bytes, not Unicode code points.
    return str(value).replace("\x00", "").encode("utf-8")[:254].decode("utf-8", errors="ignore")


def _xy(part):
    return [(p.y, p.x) for p in part]


def _polygon_parts(obj):
    shape = geometry_of(obj)
    polys = [shape] if shape.geom_type == "Polygon" else shape.geoms
    result = []
    for polygon in polys:
        # Positive native winding becomes clockwise in east/north axes.
        polygon = orient(polygon, sign=1.0)
        result.append([(y, x) for x, y in polygon.exterior.coords])
        result.extend([(y, x) for x, y in ring.coords] for ring in polygon.interiors)
    return result


def export_archive(entries, *, epsg=None):
    """One feature per native object/type, with unabridged attributes in JSONL."""
    if epsg is not None:
        from pyproj import CRS
        prj = CRS.from_epsg(epsg).to_wkt(version="WKT1_ESRI").encode("utf-8")
    else:
        prj = None
    # Compute actual DBF widths once, rather than padding every empty field
    # to 254 bytes (important for cadastral maps with many thousands of objects).
    entries = list(entries)
    widths = {field: 1 for field in ("UID", *FIELDS)}
    for _, obj in entries:
        for field in widths:
            value = obj.uid if field == "UID" else obj.fields.get(field, "")
            widths[field] = max(widths[field], len(_dbf_text(value).encode("utf-8")))
    layers = {}
    attributes = BytesIO()
    invalid = 0
    count = 0

    def writer_for(layer, shape_type):
        if layer not in layers:
            buffers = [BytesIO(), BytesIO(), BytesIO()]
            writer = shapefile.Writer(shp=buffers[0], shx=buffers[1], dbf=buffers[2],
                                      shapeType=shape_type, encoding="utf-8")
            writer.field("FID", "C", size=24)
            writer.field("CODE", "C", size=8)
            writer.field("UID", "C", size=widths["UID"])
            writer.field("GEOM_NOTE", "C", size=32)
            for field in FIELDS:
                writer.field(field, "C", size=widths[field])
            layers[layer] = (writer, buffers)
        return layers[layer][0]

    def record(writer, fid, obj, note=""):
        writer.record(fid, obj.code, _dbf_text(obj.uid), note,
                      *(_dbf_text(obj.fields.get(field, "")) for field in FIELDS))

    def check_size():
        if attributes.tell() + sum(b.tell() for _, buffers in layers.values()
                                   for b in buffers) > MAX_EXPORT_BYTES:
            raise ValueError("Eksport SHP jest zbyt duży (120 MB przed kompresją). Zawęź obszar.")

    for fid, obj in entries:
        parts = [part for part in obj.display_parts if part]
        # An isolated native P0 may not be a drawable component in display_parts.
        if not parts and len(obj.points) == 1:
            parts = [obj.points]
        if not parts:
            continue
        note = ""
        if obj.is_closed and obj.code not in LINE_CODES:
            try:
                rings = _polygon_parts(obj)
            except ValueError:
                # Keep the original boundaries instead of silently fabricating
                # areas, dropping invalid objects or changing their topology.
                invalid += 1
                note = "INVALID_POLYGON"
            else:
                writer = writer_for("poligony", shapefile.POLYGON)
                writer.poly(rings)
                record(writer, fid, obj)
                parts = []
        lines = [_xy(part) for part in parts if len(part) >= 2]
        if lines:
            writer = writer_for("linie", shapefile.POLYLINE)
            writer.line(lines)
            record(writer, fid, obj, note)
        for part in parts:
            if len(part) == 1:
                writer = writer_for("punkty", shapefile.POINT)
                writer.point(part[0].y, part[0].x)
                record(writer, fid, obj, note)
        attributes.write((json.dumps({"FID": fid, "CODE": obj.code, "UID": obj.uid,
                                      "fields": obj.fields}, ensure_ascii=False) + "\n").encode("utf-8"))
        count += 1
        check_size()

    if not layers:
        raise ValueError("Brak geometrii w wybranym zakresie eksportu SHP.")
    # Close writers before reading the streams: headers and counts are patched.
    for writer, _ in layers.values():
        writer.close()
    out = BytesIO()
    with ZipFile(out, "w", compression=ZIP_DEFLATED) as archive:
        for layer, (_, buffers) in layers.items():
            for extension, buffer in zip(("shp", "shx", "dbf"), buffers):
                archive.writestr(layer + "." + extension, buffer.getvalue())
            archive.writestr(layer + ".cpg", "UTF-8")
            if prj is not None:
                archive.writestr(layer + ".prj", prj)
        archive.writestr("atrybuty.jsonl", attributes.getvalue())
        archive.writestr("README.txt", (
            "GeoStudio — eksport SHP\n"
            f"Obiekty źródłowe: {count}. Układ: "
            + (f"EPSG:{epsg}" if epsg is not None else "nieustalony; bez PRJ") + "\n"
            "Osie SHP: X=wschód, Y=północ; bez transformacji układu.\n"
            "Eksport obejmuje bazową geometrię aktualnej edycji MAP, nie style, rastry ani "
            "odwracalne wycięcia widoczne tylko w GeoStudio. Prostokąt wybiera całe obiekty "
            "przecinające zakres, bez przycinania.\n"
            "DBF zawiera CODE, UID, A1–A6, TX, MP, KR i klucz FID. Długie pola są skracane "
            "do 254 bajtów UTF-8. Pełne atrybuty źródłowe: atrybuty.jsonl.\n"
            f"Poligony o nieprawidłowej topologii przeniesione jako linie: {invalid}; "
            "oznaczenie GEOM_NOTE=INVALID_POLYGON.\n"
        ).encode("utf-8"))
    if out.tell() > MAX_EXPORT_BYTES:
        raise ValueError("Archiwum SHP przekracza 120 MB. Zawęź obszar.")
    return out.getvalue()
