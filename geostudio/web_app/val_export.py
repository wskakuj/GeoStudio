"""VAL settlement from the active native GEO-MAP records.

FORESTLY app/core/generowanie_val.py (d8280a4): attribute recognition,
source order, rounded Shapely intersections, CP1250/CRLF and legacy layout.
Full mode follows GEO-MAP VAL's all-parcel layout and remainder rows.
"""
from __future__ import annotations

import re
from math import isfinite

from shapely.geometry import Polygon
from shapely.strtree import STRtree

MAX_OBJECTS = 50000
MAX_CANDIDATES = 2000000
MAX_VAL_BYTES = 32 * 1024 * 1024
SEPARATOR = ";" + "-" * 64
HEADER = [
    "Rozliczenie użytków w działkach z obliczeniem wartości",
    "Jednostka pola -> metry kwadratowe",
    "Bez uwzgledniania wpływu odwzorowania",
    ";----------------Oznaczenie --------Pole ---Cena -----Wartość",
    SEPARATOR,
]


def _objects(raw):
    obj = None
    for i, line in enumerate(raw.decode("cp1250", errors="replace").replace(
            "\r\n", "\n").split("\n"), 1):
        if line.startswith("*"):
            if obj is not None:
                yield obj
            obj = {"a1": "", "a2": "", "points": [], "line": i, "bad": False}
        elif obj is not None:
            if line.startswith("P "):
                values = line.split()
                try:
                    kind, x, y = int(values[1]), float(values[2]), float(values[3])
                    if not (isfinite(x) and isfinite(y)):
                        raise ValueError("Non-finite point")
                    obj["points"].append((kind, x, y))
                except (IndexError, ValueError):
                    obj["bad"] = True
            elif line.startswith(":A1["):
                obj["a1"] = line[4:-1].strip()
            elif line.startswith(":A2["):
                obj["a2"] = line[4:-1].strip()
    if obj is not None:
        yield obj


def _parcel(value):
    while value.startswith("."):
        value = value[1:].strip()
    return value if re.fullmatch(r"\d+(?:/\d+)?[a-z]?", value, re.I) else ""


def _division(value):
    return value if "X" not in value and re.match(r"^\d+[a-z]", value) else ""


def _shape(obj, full):
    pts = [(x, y) for _, x, y in obj["points"]]
    if len(pts) < 3 or obj["bad"]:
        return None, False, False
    fallback = False
    if full:
        rings, current = [], []
        for kind, x, y in obj["points"]:
            current.append((x, y))
            if kind == 0:
                rings.append(current)
                current = []
        if current:
            # GMW sometimes adds a final global closing point after an
            # already closed last contour. It is not a new ring edge.
            if (rings and len(current) >= 5 and current[-2] == current[0]
                    and current[-1] == rings[0][0] and current[-1] != current[0]):
                current.pop()
            rings.append(current)
        if len(rings) > 1:
            if all(len(r) >= 4 and r[0] == r[-1] for r in rings):
                poly = None
                for ring in rings:
                    item = Polygon(ring)
                    if not item.is_valid or item.area <= 0:
                        break
                    poly = item if poly is None else poly.symmetric_difference(item)
                else:
                    if (poly is not None and poly.is_valid and not poly.is_empty
                            and poly.geom_type in {"Polygon", "MultiPolygon"}):
                        return poly, False, False
            # Some old GMW records use P0 to suppress connector strokes, not
            # to terminate closed rings. Match FORESTLY's interpretation,
            # report the fallback, and never silently lose this information.
            fallback = True
    poly = Polygon(pts)
    repaired = not poly.is_valid
    if repaired:
        poly = poly.buffer(0)
    return (poly if not poly.is_empty and poly.area > 0 else None), repaired, fallback


def generate_val(raw: bytes, mode: str = "full"):
    """Return (CP1250 VAL bytes, bounded JSON-compatible summary); no disk writes."""
    if mode not in ("full", "forestly"):
        raise ValueError("Nieznany wariant rozliczenia VAL.")
    full = mode == "full"
    parcels, divisions = [], []
    repaired = fallback = skipped = candidates = 0
    issues = []
    for obj in _objects(raw):
        nr, label = _parcel(obj["a2"]), _division(obj["a1"])
        if not (nr or label):
            continue
        if any(len(s) > 25 or any(c.isspace() for c in s) for s in (nr, label)):
            raise ValueError(f"Zbyt długie lub niejednoznaczne oznaczenie VAL (wiersz {obj['line']}).")
        if obj["bad"]:
            raise ValueError(f"Niepoprawny rekord P (wiersz obiektu {obj['line']}).")
        geom, rep, old = _shape(obj, full)
        if geom is None:
            skipped += 1
            if len(issues) < 12:
                issues.append({"line": obj["line"], "parcel": nr, "division": label})
            continue
        repaired += int(rep)
        fallback += int(old)
        if nr:
            parcels.append((nr, geom))
        if label:
            divisions.append((label, geom))
        if len(parcels) + len(divisions) > MAX_OBJECTS:
            raise ValueError("Za wiele działek i wydzieleń do rozliczenia VAL.")
    if not parcels or not divisions:
        raise ValueError(f"Brak działek (A2) lub wydzieleń (A1): {len(parcels)} / {len(divisions)}.")
    tree = STRtree([g for _, g in divisions])
    lines = list(HEADER)
    written = matched = positions = negatives = total = covered = remainder = 0
    samples = []
    for nr, parcel in parcels:
        parts = []
        indexes = sorted(tree.query(parcel))
        candidates += len(indexes)
        if candidates > MAX_CANDIDATES:
            raise ValueError("Za wiele przecięć do bezpiecznego rozliczenia VAL.")
        for idx in indexes:
            label, division = divisions[int(idx)]
            try:
                if not parcel.intersects(division):
                    continue
                area = int(round(parcel.intersection(division).area))
            except Exception as exc:
                raise ValueError(f"Nie można obliczyć przecięcia {nr} / {label}.") from exc
            if area > 0:
                parts.append((label, area))
        if parts:
            matched += 1
        elif not full:
            continue
        area = int(round(parcel.area))
        subtotal = sum(n for _, n in parts)
        rest = area - subtotal
        written += 1
        positions += len(parts)
        negatives += rest < 0
        total += area
        covered += subtotal
        remainder += rest
        if len(samples) < 20:
            samples.append({"parcel": nr, "area": area, "intersection": subtotal,
                            "remainder": rest, "positions": len(parts)})
        for label, n in parts:
            lines.append("^" + label.rjust(26 if full else 27) + "%13d%8d%13d" % (n, 0, 0))
        if not full or rest != 0:
            # The reference GEO-MAP VAL has a signed residual, even when
            # overlap leads to negative coverage, and a negative zero value.
            xarea = rest if full else area
            lines.append("^" + "X" * 26 + "%13d%8d%13s" %
                         (xarea, 0, "-0" if full and xarea < 0 else "0"))
        lines.extend([SEPARATOR, "*" + "%26s%13d%21d%13d" % (nr, area, 0, area),
                      SEPARATOR, ";", SEPARATOR])
        if len(lines) * 80 > MAX_VAL_BYTES:
            raise ValueError("Wynik VAL przekracza limit 32 MB.")
    if full:
        # The last group ends with ';', without another separator.
        lines.pop()
    else:
        lines.append(";")
    content = ("\r\n".join(lines) + "\r\n").encode("cp1250", errors="strict")
    if len(content) > MAX_VAL_BYTES:
        raise ValueError("Wynik VAL przekracza limit 32 MB.")
    return content, {
        "mode": mode, "parcels": len(parcels), "divisions": len(divisions),
        "writtenParcels": written, "matchedParcels": matched, "positions": positions,
        "negativeRemainders": negatives, "parcelAreaM2": total,
        "intersectionAreaM2": covered, "remainderM2": remainder,
        "repairedGeometries": repaired, "legacyMultipart": fallback,
        "skippedGeometries": skipped, "skippedExamples": issues,
        "samples": samples,
    }


def generate_folder(folder, recursive: bool, mode: str):
    """Native picker only: write VAL beside each selected MAP, never overwrite.

    No paths from HTTP or JavaScript; symlinks are not followed. Each file
    is independent, a failed calculation does not create its VAL.
    """
    import os
    from pathlib import Path
    from time import monotonic

    if type(recursive) is not bool or mode not in ("full", "forestly"):
        raise ValueError("Nieprawidłowe ustawienia generowania VAL.")
    root = Path(folder).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Wybierz folder z mapami.")
    paths = []
    for directory, dirs, names in os.walk(root, followlinks=False):
        base = Path(directory)
        dirs[:] = sorted(d for d in dirs if recursive and not (base / d).is_symlink()
                         and not getattr(base / d, "is_junction", lambda: False)())
        for name in sorted(names):
            p = base / name
            if (p.suffix.lower() == ".map" and not p.is_symlink() and p.is_file()
                    and p.resolve().is_relative_to(root)):
                paths.append(p)
                if len(paths) > 100:
                    raise ValueError("Maksymalnie 100 map na jedno generowanie. Wybierz mniejszy folder.")
    paths.sort(key=lambda p: str(p.relative_to(root)).casefold())
    results = []
    deadline = monotonic() + 120
    for path in paths:
        name = str(path.relative_to(root))
        target = path.with_suffix(".VAL")
        if monotonic() > deadline:
            results.append({"name": name, "status": "skipped",
                            "message": "Limit czasu partii. Ponów dla pozostałych map."})
            continue
        try:
            if any(p.name.casefold() == target.name.casefold() for p in path.parent.iterdir()):
                results.append({"name": name, "status": "skipped",
                                "message": "Plik VAL już istnieje; nie nadpisano."})
                continue
            with path.open("rb") as stream:
                raw = stream.read(128 * 1024 * 1024 + 1)
            if len(raw) > 128 * 1024 * 1024:
                raise ValueError("Mapa przekracza limit 128 MB.")
            data, report = generate_val(raw, mode)
            if report["skippedGeometries"]:
                raise ValueError("Pominięto geometrię. Otwórz mapę i sprawdź podgląd VAL.")
            # Exclusive create protects any existing VAL (including a race).
            # A failed write removes only the incomplete file we created.
            created = False
            try:
                with target.open("xb") as stream:
                    created = True
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
            except Exception:
                if created:
                    target.unlink(missing_ok=True)
                raise
            results.append({"name": name, "status": "saved",
                            "positions": report["positions"],
                            "writtenParcels": report["writtenParcels"],
                            "negativeRemainders": report["negativeRemainders"],
                            "repairedGeometries": report["repairedGeometries"],
                            "legacyMultipart": report["legacyMultipart"]})
        except Exception as exc:
            results.append({"name": name, "status": "error", "message": str(exc)[:500]})
    return {"cancelled": False, "found": len(paths), "results": results,
            "saved": sum(r["status"] == "saved" for r in results)}
