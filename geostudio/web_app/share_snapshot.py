"""Prepare explicitly selected, read-only browser snapshots from a GeoStudio map.

Never include raw MAP bytes, owner records, source paths, raster files, or
editing tokens. A snapshot is an export for a future independent viewer;
there is deliberately no local public URL or internet-facing editor.
"""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import re

MAX_FEATURES = 100_000
MAX_SNAPSHOT_BYTES = 50 * 1024 * 1024
SAFE_CODES = frozenset({"5216", "5214", "5220", "5230", "5310", "6900"})
SAFE_FIELDS = frozenset({"A1", "A2", "A3", "A4", "A5", "A6", "TX"})
SAFE_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def build_snapshot(workspace, *, include_attributes: bool = True,
                   allowed_codes=None) -> bytes:
    """Export a defensive allowlist of public map fields.

    Reads from the workspace under its lock: no edit history or original
    MAP, owner names, addresses, inventory, identifiers or editable endpoints.
    """
    codes = set(SAFE_CODES if allowed_codes is None else allowed_codes)
    if not codes or not codes.issubset(SAFE_CODES):
        raise ValueError("Nieobsługiwane kody mapy.")
    with workspace._lock:
        if workspace._doc is None or not workspace._meta.get("loaded"):
            raise ValueError("Najpierw otwórz mapę.")
        if len(workspace._entries) > MAX_FEATURES:
            raise ValueError("Mapa jest zbyt duża do publikacji (limit 100 000 obiektów).")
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
            result.append({
                "code": obj.code,
                "closed": bool(obj.is_closed),
                "geometry": geometry,
                "style": clean_style,
                "areaM2": round(float(obj.area_m2), 3) if obj.is_closed else None,
                "fields": {
                    key: str(value)[:160]
                    for key, value in obj.fields.items()
                    if include_attributes and key in SAFE_FIELDS and value
                },
            })
        bounds = [round(float(x), 4) for x in workspace._meta["bounds"]]
        name = str(workspace._meta["name"]).rsplit(".", 1)[0][:100]
        payload = {"format": "geostudio-share-v1", "name": name,
                   "bounds": bounds, "features": result,
                   "createdAt": datetime.now(timezone.utc).isoformat(),
                   "options": {"attributes": bool(include_attributes)}}
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"),
                          allow_nan=False).encode("utf-8")
        if len(data) > MAX_SNAPSHOT_BYTES:
            raise ValueError("Podgląd przekracza limit 50 MB. Ogranicz zakres mapy.")
        return data


def snapshot_digest(data: bytes) -> str:
    return sha256(data).hexdigest()
