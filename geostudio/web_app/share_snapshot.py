"""Prepare explicitly selected, read-only browser snapshots from a GeoStudio map.

Never include raw MAP bytes, owner records, source paths, raster files, or
editing tokens. A snapshot is an export for a future independent viewer;
there is deliberately no local public URL or internet-facing editor.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from math import isfinite
from hashlib import sha256
import json
import re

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


def build_snapshot(workspace, *, include_attributes: bool = True,
                   include_inventory: bool = False, include_ownership: bool = False, allowed_codes=None,
                   attribute_encoding: str = "cp1250") -> bytes:
    """Export a defensive allowlist of public map fields.

    Reads from the workspace under its lock: no edit history or original
    MAP, owner names, addresses, inventory, identifiers or editable endpoints.
    """
    if attribute_encoding not in SHARE_ATTRIBUTE_ENCODINGS:
        raise ValueError("Nieobsługiwane kodowanie atrybutów.")
    codes = set(SAFE_CODES if allowed_codes is None else allowed_codes)
    if not codes or not codes.issubset(SAFE_CODES):
        raise ValueError("Nieobsługiwane kody mapy.")
    with workspace._lock:
        if workspace._doc is None or not workspace._meta.get("loaded"):
            raise ValueError("Najpierw otwórz mapę.")
        if len(workspace._entries) > MAX_FEATURES:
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
            geometry = [[[round(float(p.y), 4), round(-float(p.x), 4)]
                         for p in ring] for ring in obj.display_parts if ring]
            if not geometry:
                continue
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
            if include_inventory and obj.code == "5216":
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
                "areaM2": round(float(obj.area_m2), 3) if obj.is_closed else None,
                "fields": (_published_fields(workspace._doc, obj, attribute_encoding)
                           if include_attributes else {}),
            }
            if registry is not None:
                item["registry"] = registry
            result.append(item)
        bounds = [round(float(x), 4) for x in workspace._meta["bounds"]]
        name = str(workspace._meta["name"]).rsplit(".", 1)[0][:100]
        payload = {"format": "geostudio-share-v1", "name": name,
                   "bounds": bounds, "features": result,
                   "createdAt": datetime.now(timezone.utc).isoformat(),
                   "options": {"attributes": bool(include_attributes),
                               "inventory": bool(include_inventory)}}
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
