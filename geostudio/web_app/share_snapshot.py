"""Prepare explicitly selected, read-only browser snapshots from a GeoStudio map.

Never include raw MAP bytes, owner records, source paths, raster files, or
editing tokens. A snapshot is an export for a future independent viewer;
there is deliberately no local public URL or internet-facing editor.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from math import isfinite
from hashlib import sha256
import json
import re

from geostudio.coordinates import MODERN_EPSG

MAX_FEATURES = 100_000
MAX_SNAPSHOT_BYTES = 50 * 1024 * 1024
SAFE_CODES = frozenset({"5216", "5214", "5220", "5230", "5310", "6900"})
SAFE_FIELDS = frozenset({"A1", "A2", "A3", "A4", "A5", "A6", "TX"})
SAFE_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


# Classic Mazovia substitutes these Polish letters in the OEM 437 table.
# https://www.cs.put.poznan.pl/jjozefowska/wyklady/wspia/Informatyka11.pdf#page=7
_MAZOVIA_POLISH = dict(zip(bytes.fromhex("86 8D 91 92 A4 A2 9E A6 A7 8F 95 90 9C A5 A3 98 A0 A1"),
                           "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", strict=True))
_MAZOVIA_TABLE = "".join(_MAZOVIA_POLISH.get(i, bytes([i]).decode("cp437")) for i in range(256))
SHARE_ATTRIBUTE_ENCODINGS = ("cp1250", "mazovia", "cp852", "utf-8")


def _published_fields(doc, obj, encoding):
    if encoding == "cp1250":
        values = obj.fields
    else:
        # Decode from the original field bytes, never by replacing letters
        # in already-decoded text. Limit this override to the published copy.
        import codecs
        from ..geomap import FIELD_RE

        values = {}
        for i in range(obj.start + 1, obj.end):
            field = FIELD_RE.match(doc.lines[i].rstrip(b"\r\n"))
            if not field:
                continue
            key = field[1].decode("ascii")
            if key not in SAFE_FIELDS:
                continue
            raw = field[2]
            if encoding == "mazovia":
                values[key] = codecs.charmap_decode(raw, "strict", _MAZOVIA_TABLE)[0]
            else:
                try:
                    values[key] = raw.decode(encoding, errors="strict")
                except UnicodeDecodeError as exc:
                    raise ValueError("Wybrane kodowanie nie pasuje do atrybutów mapy. Sprawdź inne kodowanie.") from exc
    return {key: str(value)[:160] for key, value in values.items() if key in SAFE_FIELDS and value}


def _crop_bounds(crop):
    """Use a frame rounded inward to the public coordinate resolution."""
    if (not isinstance(crop, dict) or set(crop) != {"bounds", "documentToken", "revision"}
            or not isinstance(crop["documentToken"], str)
            or not 1 <= len(crop["documentToken"]) <= 128
            or type(crop["revision"]) is not int or crop["revision"] < 0
            or not isinstance(crop["bounds"], list) or len(crop["bounds"]) != 4
            or not all(type(v) in (float, int) and -1e12 <= v <= 1e12 for v in crop["bounds"])):
        raise ValueError("Nieprawidłowy prostokąt udostępniania.")
    grid = Decimal("0.0001")
    bounds = [float(Decimal(str(value)).quantize(grid,
                    rounding=ROUND_CEILING if i < 2 else ROUND_FLOOR))
              for i, value in enumerate(crop["bounds"])]
    if not bounds[0] < bounds[2] or not bounds[1] < bounds[3]:
        raise ValueError("Prostokąt udostępniania jest zbyt mały lub odwrócony.")
    return bounds


def _components(shape, kind):
    if shape.is_empty:
        return
    if shape.geom_type == kind:
        yield shape
    elif hasattr(shape, "geoms"):
        for child in shape.geoms:
            yield from _components(child, kind)


def _cropped_geometry(obj, parts, frame, bounds):
    """Clip in (east, south) coordinates; keep dimension and even/odd holes."""
    from shapely import affinity
    from shapely.geometry import LineString, MultiPolygon, Point, Polygon
    from shapely.errors import GEOSException
    from .geometry_6a import geometry_of

    def coords(ring, *, rounded=True):
        return [[min(bounds[2], max(bounds[0], round(x, 4) if rounded else x)),
                 min(bounds[3], max(bounds[1], round(y, 4) if rounded else y))]
                for x, y in ring]

    try:
        if obj.is_closed:
            # geometry_of reconstructs holes and islands from native P records.
            shape = geometry_of(obj)
            clipped = affinity.affine_transform(shape, (0, 1, -1, 0, 0, 0)).intersection(frame)
            polygons = list(_components(clipped, "Polygon"))
            if not polygons:
                return [], 0.
            # Keep the existing representation unless its rounding collapses
            # a sliver, moves a hole onto its shell, or joins distinct parts.
            # In those cases serialize the already-clipped coordinates at full
            # precision. Never repair the source or move/expand the frame.
            for rounded in (True, False):
                rings = []
                published = []
                for poly in polygons:
                    exterior = coords(poly.exterior.coords, rounded=rounded)
                    holes = [coords(ring.coords, rounded=rounded) for ring in poly.interiors]
                    rings.extend([exterior, *holes])
                    published.append(Polygon(exterior, holes))
                if any(not poly.is_valid or poly.area <= 0 for poly in published):
                    continue
                result = published[0] if len(published) == 1 else MultiPolygon(published)
                if result.is_valid and frame.covers(result):
                    return rings, round(result.area, 3)
            raise ValueError("Przycięty kontur nie zachowuje poprawnej geometrii.")
        output = []
        for part in parts:
            if len(part) == 1:
                if frame.covers(Point(*part[0])):
                    output.append(coords(part))
            elif len(part) > 1:
                clipped = LineString(part).intersection(frame)
                for line in _components(clipped, "LineString"):
                    segment = coords(line.coords)
                    if any(pt != segment[0] for pt in segment[1:]):
                        output.append(segment)
        return output, None
    except (GEOSException, ValueError) as err:
        raise ValueError(
            "Nie można bezpiecznie przyciąć obiektu przy granicy. Zmień prostokąt lub popraw geometrię mapy."
        ) from err


def build_snapshot(workspace, *, include_attributes: bool = True,
                   include_inventory: bool = False, include_ownership: bool = False, allowed_codes=None,
                   attribute_encoding: str = "cp1250", crop=None, ortho_epsg=None) -> bytes:
    """Export a defensive allowlist of public map fields.

    Reads from the workspace under its lock: no edit history or original
    MAP, owner names, addresses, inventory, identifiers or editable endpoints.
    """
    if ortho_epsg is not None and (type(ortho_epsg) is not int or ortho_epsg not in MODERN_EPSG):
        raise ValueError("Ortofotomapa wymaga potwierdzonego układu EPSG:2180 lub 2176–2179.")
    if attribute_encoding not in SHARE_ATTRIBUTE_ENCODINGS:
        raise ValueError("Nieobsługiwane kodowanie atrybutów.")
    codes = set(SAFE_CODES if allowed_codes is None else allowed_codes)
    if not codes or not codes.issubset(SAFE_CODES):
        raise ValueError("Nieobsługiwane kody mapy.")
    bounds = _crop_bounds(crop) if crop is not None else None
    frame = None
    if bounds is not None:
        from shapely.geometry import box
        frame = box(*bounds)
    with workspace._lock:
        if workspace._doc is None or not workspace._meta.get("loaded"):
            raise ValueError("Najpierw otwórz mapę.")
        if crop is not None and (crop["documentToken"] != workspace._document_token
                                 or crop["revision"] != workspace._revision):
            raise ValueError("Mapa zmieniła się od zaznaczenia. Zaznacz prostokąt ponownie.")
        if crop is None and len(workspace._entries) > MAX_FEATURES:
            raise ValueError("Mapa jest zbyt duża do publikacji (limit 100 000 obiektów).")
        from .reconciliation import map_key, inventory_match
        # A map can contain repeated parcel numbers. Never match registry
        # values to ambiguous identifiers or copy ownership records.
        entries = workspace._parcel_inventory_entries if include_inventory else {}
        parcel_keys = [map_key(item.obj) for item in workspace._entries
                       if item.obj.code == "5216"]
        parcel_counts = Counter(parcel_keys)
        scopes = {key[0] for key in parcel_keys}
        entry_scopes = {key[0] for key in entries if key[0]}
        ownership_fids = (set(workspace._legal_owner_overlay()["fids"])
                          if include_ownership and workspace._parcel_inventory_entries else set())
        result = []
        for entry in workspace._entries:
            obj = entry.obj
            if obj.code not in codes:
                continue
            whole = True
            if bounds is not None:
                left, top, right, bottom = entry.bbox
                if right < bounds[0] or left > bounds[2] or bottom < bounds[1] or top > bounds[3]:
                    continue
                whole = bounds[0] <= left <= right <= bounds[2] and bounds[1] <= top <= bottom <= bounds[3]
            parts = [[(float(p.y), -float(p.x)) for p in ring]
                     for ring in obj.display_parts if ring]
            if not parts:
                continue
            area = round(float(obj.area_m2), 3) if obj.is_closed else None
            if whole:
                geometry = [[[round(x, 4), round(y, 4)] for x, y in ring] for ring in parts]
            else:
                geometry, area = _cropped_geometry(obj, parts, frame, bounds)
                if not geometry:
                    continue
            fields = _published_fields(workspace._doc, obj, attribute_encoding) if include_attributes else {}
            if frame is not None and not whole and not obj.is_closed and obj.code == "6900" and fields.get("TX", "").strip():
                # 6900 text belongs at the original mean, not at a new position
                # computed from the portion of its baseline that survived clipping.
                points = [pt for ring in parts for pt in ring]
                x = sum(pt[0] for pt in points) / len(points)
                y = sum(pt[1] for pt in points) / len(points)
                if not (bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]):
                    continue
                geometry = [[[round(x, 4), round(y, 4)]]]
            if bounds is not None and (len(geometry) > 128 or any(len(ring) > 100_000 for ring in geometry)):
                raise ValueError("Wycinek ma zbyt złożony obrys. Wybierz mniejszy prostokąt.")
            style = workspace._style(entry)
            clean_style = {
                "stroke": style["stroke"] if SAFE_HEX.fullmatch(style["stroke"]) else "#526276",
                "strokeWidth": min(8, max(0.5, float(style["strokeWidth"]))),
                "fill": style["fill"] if style["hasFill"] and SAFE_HEX.fullmatch(style["fill"]) else None,
                "opacity": min(1., max(0., float(style["opacity"]))),
                "dash": [float(x) for x in style.get("dash", [])[:8]],
            }
            if obj.code == "5216" and obj.is_closed and entry.fid in ownership_fids:
                clean_style.update(fill="#E00000", opacity=1.0)
            registry = None
            if include_inventory and whole and obj.code == "5216":
                key = map_key(obj)
                if key[1] and parcel_counts[key] == 1:
                    record, _ = inventory_match(key, entries, scopes, entry_scopes)
                    if record is not None:
                        values = (record.get("field"), record.get("ls"))
                        if all(type(v) in (int, float) and isfinite(v) and v >= 0
                               for v in values):
                            registry = {"fieldM2": round(float(values[0]), 3),
                                        "lsM2": round(float(values[1]), 3)}
            item = {
                "code": obj.code,
                "closed": bool(obj.is_closed),
                "geometry": geometry,
                "style": clean_style,
                "areaM2": area,
                "fields": fields,
            }
            if registry is not None:
                item["registry"] = registry
            result.append(item)
        if bounds is not None:
            if not result:
                raise ValueError("W prostokącie nie ma obiektów do udostępnienia.")
            if len(result) > MAX_FEATURES or sum(len(ring) for item in result for ring in item["geometry"]) > 400_000:
                raise ValueError("Wycinek jest zbyt duży do publikacji. Wybierz mniejszy prostokąt.")
        else:
            bounds = [round(float(x), 4) for x in workspace._meta["bounds"]]
        name = str(workspace._meta["name"]).rsplit(".", 1)[0][:100]
        payload = {"format": "geostudio-share-v1", "name": name,
                   "bounds": bounds, "features": result,
                   "createdAt": datetime.now(timezone.utc).isoformat(),
                   "options": {"attributes": bool(include_attributes),
                               "inventory": bool(include_inventory)}}
        if ortho_epsg is not None:
            # Only an explicit publishing option, never infer from the coordinates.
            if not (bounds[0] < bounds[2] and bounds[1] < bounds[3]
                    and all(-1e8 <= value <= 1e8 for value in bounds)):
                raise ValueError("Obszar udostępnienia nie nadaje się do wyświetlenia ortofotomapy.")
            payload["orthoEpsg"] = ortho_epsg
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"),
                          allow_nan=False).encode("utf-8")
        if len(data) > MAX_SNAPSHOT_BYTES:
            raise ValueError("Podgląd przekracza limit 50 MB. Ogranicz zakres mapy.")
        return data


def snapshot_digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def match_note_location(workspace, snapshot, anchor):
    """Use a live editor only if its name and published geometry still match."""
    if not isinstance(snapshot, dict) or not isinstance(anchor, dict):
        return None
    with workspace._lock:
        if not workspace._meta.get("loaded") or str(workspace._meta["name"]).rsplit(".", 1)[0][:100] != snapshot.get("name"):
            return None
        local = json.loads(build_snapshot(workspace, include_attributes=False))
        revision = workspace._revision
        token = workspace._document_token
    def geometry_only(features):
        return [(f.get("code"), f.get("closed"), f.get("geometry")) for f in features]
    remote = snapshot.get("features", [])
    if not isinstance(remote, list) or not remote or geometry_only(local["features"]) != geometry_only(remote):
        return None
    if anchor.get("kind") == "pin":
        point = anchor.get("point", [])
        if len(point) != 2 or not all(type(v) in (float, int) and isfinite(v) for v in point):
            return None
        x, y = point
        extent = [x, y, x, y]
    else:
        indices = [f.get("index") for f in anchor.get("items", [])]
        if not indices or len(indices) > 20 or not all(type(i) is int and 0 <= i < len(remote) for i in indices):
            return None
        extent = [float("inf"), float("inf"), -float("inf"), -float("inf")]
        for i in indices:
            for ring in remote[i]["geometry"]:
                for x, y in ring:
                    extent = [min(extent[0], x), min(extent[1], y), max(extent[2], x), max(extent[3], y)]
        if not all(isfinite(v) for v in extent):
            return None
    return {"extent": extent, "revision": revision, "documentToken": token}
