"""Read-only parcel classification for the inventory ownership overlay.

Explicit cadastral person type takes priority over name heuristics.
FORESTLY's Mietek and Krzyzowki classifiers inspired the fallback vocabulary;
unlike the X convention, religious institutions are not exempt here.
No names, addresses or owner records are sent to the map overlay.
"""
from collections import Counter
import re
import unicodedata

from .reconciliation import map_key, inventory_match


def normalized(value):
    text = unicodedata.normalize("NFKD", str(value or "").upper().replace("Ł", "L"))
    return "".join(char for char in text if not unicodedata.combining(char))


# Recognize whole words / legal suffixes, not substrings in personal names.
# A name-only hit indicates an institution for visual review; it is not
# a legal determination of personality (e.g. ZAKLAD may be a sole trader).
_INSTITUTION = re.compile(
    r"\b(?:SKARB\s+PANSTWA|GMINA|POWIAT|WOJEWODZTWO|MIASTO|"
    r"NADLESNICTWO|LASY\s+PANSTWOWE|STAROSTWO|URZAD\s+(?:MIASTA|GMINY|MIEJSKI)|"
    r"SPOLK[AI]|SPOLDZ(?:IELNIA)?|ZAKLAD|AGENCJA|PRZEDSIEBIORSTWO|"
    r"FUNDACJA|STOWARZYSZENIE|PARAFIA|KOSCIOL|DIECEZJA|"
    r"WSPOLNOTA\s+MIESZKANIOWA|WSPOLNOTA\s+GRUNTOWA|"
    r"UCZELNIA|UNIWERSYTET|BANK|POLITECHNIKA|SZPITAL|"
    r"SP|SA|ZOO|SKA|KRS)\b|"
    r"\bSP\.|\bS\.\s*A\.?|\bZ\s*O\.?\s*O\.?(?!\w)|"
    r"\bSPOLKA\s+KOMANDYTOWA\b|\bS\.\s*K\.?(?!\w)"
)
_MARK_OP = re.compile(r"\[\s*OP\s*\]")
_MARK_OF = re.compile(r"\[\s*OF\s*\]")
_ADDRESS = re.compile(r"^(?:UL(?:ICA)?\.?\s|AL(?:EJA)?\.?\s|MIEJSC\.)|\b\d{2}-\d{3}\b")


def owner_kind(person):
    """Return legal / natural / unknown, considering owner names only.

    A block can contain several spouses or co-owners. Address text after
    a semicolon must not trigger a keyword (e.g. ul. Gmina).
    PG alone is not treated as proof of legal personality.
    """
    role = normalized(person.get("role")).strip()
    if role in {"OP", "OSOBA PRAWNA", "OSOBY PRAWNE"}:
        return "legal"
    if role in {"OF", "OSOBA FIZYCZNA", "OSOBY FIZYCZNE"}:
        return "natural"
    value = normalized(person.get("name"))
    kinds = []
    for line in value.splitlines():
        # Raw unstructured exports can put the address in the same cell.
        name = line.split(";", 1)[0].strip()
        name = re.sub(r"^\d+\s*/\s*\d+\s*(?:\[[^\]]+\]\s*)?", "", name)
        if not name or _ADDRESS.search(name):
            continue
        if _MARK_OP.search(name):
            return "legal"
        if _MARK_OF.search(name):
            kinds.append("natural")
        elif _INSTITUTION.search(name):
            return "legal"
        else:
            kinds.append("unknown")
    if kinds and all(kind == "natural" for kind in kinds):
        return "natural"
    return "unknown"


def parcel_owner_kind(record):
    # Holders (władający) are deliberately not owners.
    people = record.get("owners") or []
    if not people and record.get("owner"):
        people = [{"name": record["owner"]}]
    kinds = [owner_kind(person) for person in people]
    if "legal" in kinds:
        return "legal"
    if kinds and all(kind == "natural" for kind in kinds):
        return "natural"
    return "unknown"


def ownership_overlay(doc, entries, map_entries):
    """Match all map parcels, even those without forest/intersections.

    Use the same full-ID and ambiguity rules as the existing inventory
    inspector. Count unknown types and unmapped/ambiguous parcel IDs
    separately so an absent mark is never presented as proof of ownership.
    """
    if not doc or not entries:
        return {"fids": [], "matched": 0, "unknown": 0, "unmatched": 0}
    keys = [map_key(obj) for obj in doc.objects if obj.code == "5216"]
    counts = Counter(keys)
    scopes = {key[0] for key in keys}
    source_scopes = {key[0] for key in entries if key[0]}
    fids, matched, unknown, unmatched = [], 0, 0, 0
    kinds = {}
    for entry in map_entries:
        obj = entry.obj
        if obj.code != "5216" or not obj.is_closed:
            continue
        key = map_key(obj)
        if counts[key] != 1 or not key[1]:
            unmatched += 1
            continue
        record, used = inventory_match(key, entries, scopes, source_scopes)
        if record is None:
            unmatched += 1
            continue
        matched += 1
        if used not in kinds:
            kinds[used] = parcel_owner_kind(record)
        kind = kinds[used]
        if kind == "legal":
            fids.append(entry.fid)
        elif kind == "unknown":
            unknown += 1
    return {"fids": fids, "matched": matched, "unknown": unknown, "unmatched": unmatched}
