"""Read-only forest reconciliation: inventory + active 5216/5310 geometry.

Use integer square metres for allocation, preserving unrounded intersections
for comparison. Missing data is distinct from a known zero.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from math import fsum
import re
import unicodedata
from zipfile import ZipFile

from openpyxl import load_workbook
import xlrd
from shapely.ops import unary_union
from shapely.errors import GEOSException
from .val_export import _parcel

MAX_INVENTORY_BYTES = 16 * 1024 * 1024
MAX_INVENTORY_ROWS = 50000
MAX_REPORT_ROWS = 20000
MAX_UNPACKED = 96 * 1024 * 1024
SCOPE = r"\d{6,7}_\d\.\d{4}(?:\.AR_[^.]+)?"
PARCEL_ID = re.compile(r"^("+SCOPE+r")\.(\d+(?:/\d+)?[a-z]?)$", re.I)
SCOPE_ID = re.compile(r"^"+SCOPE+r"$", re.I)
LS = re.compile(r"^Ls(?:[IVX]+[a-z]?)?(?:-Ls[IVX]+[a-z]?)?$", re.I)


def text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def norm(value):
    s=unicodedata.normalize("NFKD", text(value).lower().replace("ł","l"))
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in s if not unicodedata.combining(c)))


def number(value):
    return _parcel(re.sub(r"^(\d+)\.0$",r"\1",text(value))).lower()


def m2(value):
    return int(Decimal(str(value)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def area(value, unit):
    s=re.sub(r"\s+", "", text(value)).replace(",", ".")
    try:
        d=Decimal(s)
        if not d.is_finite() or not 0<=d<=10000000000:
            raise ValueError("Nieprawidłowa powierzchnia.")
        d*=10000 if unit=="ha" else 1
        if d>10000000000:
            raise ValueError("Za duża powierzchnia.")
        return int(d.quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except InvalidOperation as exc:
        raise ValueError("Brak lub błędna powierzchnia.") from exc


def jr(value):
    s=text(value)
    return s.rsplit(".G",1)[-1] if ".G" in s else re.sub(r"^G(?=\d)","",s)


_OWNER_START = re.compile(r"(?m)^[ \t]*(\d+[ \t]*/[ \t]*\d+)[ \t]*\[([^\]\n]+)\][ \t]*")
MAX_OWNER_CHARS = 32767


def ownership(value, *, address="", share="", category=""):
    """Read cadastral owner blocks, without guessing associations.

    The registry export packs a share, legal role, one or more names and
    a semicolon-separated address into each block. Lines without a new
    share/role belong to the previous block, e.g. spouses or wrapped
    addresses. Keep the unparsed original if there is no reliable boundary.
    """
    raw = text(value)[:MAX_OWNER_CHARS]
    if not raw:
        return []
    matches = list(_OWNER_START.finditer(raw))
    if not matches or raw[:matches[0].start()].strip():
        return [dict(name=raw,address=text(address)[:MAX_OWNER_CHARS],
                     share=text(share)[:100],role=text(category)[:300],
                     raw=raw)]
    people = []
    for i, match in enumerate(matches):
        end = matches[i+1].start() if i+1<len(matches) else len(raw)
        body = raw[match.end():end].strip()
        name, sep, addr = body.partition(";")
        people.append(dict(name=name.strip() or body,
                           address=addr.strip() if sep else "",
                           share=re.sub(r"\s+", "", match.group(1)),
                           role=match.group(2).strip(),raw=raw[match.start():end].strip()))
    return people


def merge_people(dest, source):
    """Deduplicate repeated ownership copies without losing co-owners."""
    seen = {tuple(p.get(k,"") for k in ("name","share","role","address")) for p in dest}
    for person in source:
        key=tuple(person.get(k,"") for k in ("name","share","role","address"))
        if key not in seen:
            dest.append(person)
            seen.add(key)


def use_rows(uses):
    totals = defaultdict(int)
    for code, units in uses:
        totals[code] += units
    return [{"code":k,"areaM2":v} for k,v in totals.items()]


def record(nr, scope, field, ls, register="", owner="", source="Excel", issue=""):
    return dict(number=nr,scope=scope,field=field,ls=ls,register=register,
                owner=owner,source=source,issue=issue,owners=[],holders=[],uses=[])


class _LegacySheet:
    """Expose the same value-only iterator for a binary Excel XLS sheet."""
    def __init__(self, sheet):
        self.sheet=sheet

    def reset_dimensions(self):
        pass

    def iter_rows(self, *, min_row=1, max_row=None, max_col, values_only=True):
        if self.sheet.nrows>MAX_INVENTORY_ROWS+20:
            raise ValueError("Ewidencja przekracza limit 50 000 wierszy.")
        end=min(self.sheet.nrows,max_row) if max_row is not None else self.sheet.nrows
        for row in range(min_row-1,end):
            yield tuple(self.sheet.row_values(row,0,min(max_col,self.sheet.ncols)))


class _LegacyBook:
    def __init__(self, raw):
        self.book=xlrd.open_workbook(file_contents=raw,on_demand=True)
        self.sheetnames=self.book.sheet_names()

    def __iter__(self):
        for i in range(len(self.sheetnames)):
            yield _LegacySheet(self.book.sheet_by_index(i))

    def close(self):
        self.book.release_resources()


def inventory(raw, unit="m2"):
    """Read XLS/XLSX in square metres only, never infer hectares."""
    if unit!="m2":
        raise ValueError("Powierzchnie ewidencji muszą być podane w m².")
    if not 0<len(raw)<=MAX_INVENTORY_BYTES:
        raise ValueError("Wybierz plik XLS lub XLSX do 16 MB.")
    try:
        if raw.startswith(b"PK"):
            with ZipFile(BytesIO(raw)) as z:
                members=z.infolist()
                if (len(members)>4000 or sum(i.file_size for i in members)>MAX_UNPACKED
                        or any(i.flag_bits&1 for i in members)):
                    raise ValueError("Przekroczono limit rozpakowania XLSX.")
            book=load_workbook(BytesIO(raw),read_only=True,data_only=True,keep_links=False)
        else:
            book=_LegacyBook(raw)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Nie można odczytać ewidencji. Wybierz poprawny plik XLS lub XLSX.") from exc
    try:
        aliases={
            "number":{"numerdzialki","nrdzialki","nrdz","dzialka","a2"},
            "id":{"identyfikator","identyfikatordz","identyfikatordzialki","iddzialki"},
            "field":{"powdzialki","powierzchniadzialki","powdz","powdzialkim2","powdzialkiha"},
            "classes":{"klasouzytek","uzytek","klasouzytki"},
            "classarea":{"powklasouz","powklasouzytku","powierzchniaklasouzytku","powklasouzm2","powklasouzha","powuzytku"},
            "ls":{"powls","ls","powierzchnials","powlsha","powlsm2","powierzchnialsha"},
            "register":{"jrej","jednostkarejestrowa","nrrej"},
            "owner":{"wlasciciel","wlasciciele"},
            "address":{"adres","adreswlasciciela","adreswlascicieli","adreszamieszkania"},
            "share":{"udzial","udzialy","wielkosciudzialow","wielkoscudzialu"},
            "holders":{"wladajacy","wladajacych"},
            "role":{"prawowlasnosci","rodzajprawa","tytulprawny"},
            "km":{"km","arkuszmapy"},
        }
        matches=[]
        if len(book.sheetnames)>32:
            raise ValueError("Za wiele arkuszy w ewidencji.")
        for ws in book:
            ws.reset_dimensions()
            for rowno,cells in enumerate(ws.iter_rows(min_row=1,max_row=20,max_col=80,values_only=True),1):
                headers=[norm(c) for c in cells]
                cols={k:next((i for i,h in enumerate(headers) if h in opts),None)
                      for k,opts in aliases.items()}
                if cols["number"] is not None and cols["field"] is not None and (
                    cols["ls"] is not None or cols["classes"] is not None and cols["classarea"] is not None):
                    if any(cols[k] is not None and headers[cols[k]].endswith("ha")
                           for k in ("field","classarea","ls")):
                        raise ValueError("Nagłówek wskazuje hektary. Ewidencja musi zawierać powierzchnie w m².")
                    matches.append((ws,rowno,cols))
                    break
        if len(matches)!=1:
            raise ValueError("Potrzebny jeden arkusz z numerem i powierzchnią działki oraz Ls lub klasoużytkami i ich polami.")
        ws,header,cols=matches[0]
        result={}
        use_blocks={}
        current=None

        def finish(block):
            if block is None:
                return
            rec,uses=block
            key=(rec["scope"],rec["number"])
            explicit=rec["ls"] is not None
            if uses:
                derived=sum(a for k,a in uses if LS.fullmatch(k))
                if explicit and rec["ls"]!=derived:
                    rec["issue"]="Rozbieżne Ls i suma klasoużytków."
                elif not explicit:
                    rec["ls"]=derived
            if rec["field"] is None or rec["ls"] is None:
                rec["issue"]=rec["issue"] or "Niepełne powierzchnie ewidencyjne."
            elif rec["ls"]>rec["field"]:
                rec["issue"]="Ls przekracza powierzchnię działki."
            prev=result.get(key)
            rec["uses"]=use_rows(uses)
            if prev is None:
                result[key]=rec
                use_blocks[key]=list(uses)
                return
            old_uses=use_blocks[key]
            if (prev["field"],prev["register"])!=(rec["field"],rec["register"]):
                prev["issue"]="Sprzeczne rekordy ewidencji (pole lub J. rej.)."
            elif not explicit and old_uses and uses:
                # Row-per-use exports repeat the number. Merge disjoint
                # class blocks, deduplicate identical owner copies,
                # and refuse ambiguous overlapping class blocks.
                old_classes={k.casefold() for k,_ in old_uses}
                new_classes={k.casefold() for k,_ in uses}
                if sorted(old_uses)==sorted(uses) or (
                        len(set(uses))==len(uses) and set(uses).issubset(old_uses)):
                    pass
                elif old_classes.isdisjoint(new_classes):
                    old_uses.extend(uses)
                    prev["uses"]=use_rows(old_uses)
                    prev["ls"]=sum(v for k,v in old_uses if LS.fullmatch(k))
                else:
                    prev["issue"]="Powtórzone, niejednoznaczne klasoużytki."
            elif prev["ls"]!=rec["ls"]:
                prev["issue"]="Sprzeczne powierzchnie Ls."
            elif explicit and uses:
                # A separate Ls total does not imply a complete use list.
                # Preserve actual classifications; refuse inconsistent ones.
                if not old_uses:
                    old_uses.extend(uses)
                    prev["uses"]=use_rows(old_uses)
                elif sorted(old_uses)!=sorted(uses):
                    prev["issue"]="Sprzeczne wykazy klasoużytków."
            if prev["ls"] is not None and prev["field"] is not None and prev["ls"]>prev["field"]:
                prev["issue"]="Ls przekracza powierzchnię działki."
            if rec["issue"]:
                prev["issue"]=rec["issue"]
            merge_people(prev["owners"],rec["owners"])
            merge_people(prev["holders"],rec["holders"])
            if rec["owner"] and rec["owner"]!=prev["owner"]:
                prev["owner"]="\n".join(dict.fromkeys(filter(None,(prev["owner"],rec["owner"]))))[:MAX_OWNER_CHARS]

        for rowno,cells in enumerate(ws.iter_rows(min_row=header+1,
                max_col=max(i for i in cols.values() if i is not None)+1,values_only=True),header+1):
            if rowno-header>MAX_INVENTORY_ROWS:
                raise ValueError("Ewidencja przekracza limit 50 000 wierszy.")
            def val(k):
                i=cols[k]
                return cells[i] if i is not None and i<len(cells) else None
            raw_nr,raw_id=text(val("number")),text(val("id"))
            classes,areas,forest=text(val("classes")),text(val("classarea")),text(val("ls"))
            owner=text(val("owner"))[:MAX_OWNER_CHARS]
            holder=text(val("holders"))[:MAX_OWNER_CHARS]
            if not any((raw_nr,raw_id,classes,areas,forest,owner,holder)):
                continue
            if raw_nr or raw_id:
                finish(current)
                nr=number(raw_nr)
                match=PARCEL_ID.fullmatch(raw_id) if raw_id else None
                if match:
                    scope,id_nr=match.groups()
                    if nr and nr!=number(id_nr):
                        raise ValueError(f"Wiersz {rowno}: numer niezgodny z identyfikatorem działki.")
                    scope,nr=scope.lower(),number(id_nr)
                else:
                    if raw_id or text(val("km")):
                        raise ValueError(f"Wiersz {rowno}: potrzebny poprawny pełny identyfikator działki.")
                    scope=""
                if not nr:
                    raise ValueError(f"Wiersz {rowno}: nierozpoznany numer działki.")
                issue=""
                try:
                    field=area(val("field"),unit)
                except ValueError:
                    field,issue=None,"Brak lub błędna powierzchnia działki."
                try:
                    ls=area(forest,unit) if forest else None
                except ValueError:
                    ls,issue=None,"Błędna powierzchnia Ls."
                register=jr(val("register"))
                if register and not re.fullmatch(r"\d+",register):
                    issue="Niejednoznaczna jednostka rejestrowa."
                current=(record(nr,scope,field,ls,register,
                         owner,issue=issue),[])
            elif current is None:
                raise ValueError(f"Wiersz {rowno}: klasoużytki bez działki.")
            rec,uses=current
            people=ownership(owner,address=val("address"),share=val("share"),category=val("role"))
            merge_people(rec["owners"],people)
            merge_people(rec["holders"],ownership(holder))
            if owner and owner!=rec["owner"]:
                rec["owner"]="\n".join(dict.fromkeys(filter(None,(rec["owner"],owner))))[:MAX_OWNER_CHARS]
            if classes or areas:
                ks,vs=classes.splitlines(),areas.splitlines()
                if len(ks)!=len(vs) or not all(k.strip() for k in ks):
                    rec["issue"]="Niezgodna liczba klasoużytków i powierzchni."
                else:
                    try:
                        uses.extend((k.strip(),area(v,unit)) for k,v in zip(ks,vs))
                    except ValueError:
                        rec["issue"]="Błędna powierzchnia klasoużytku."
            if not raw_nr and not raw_id and forest:
                rec["issue"]="Powtórzona powierzchnia Ls w kontynuacji."
        finish(current)
        if not result:
            raise ValueError("Nie znaleziono działek w ewidencji.")
        return result
    finally:
        book.close()


def map_inventory(obj,nr,scope):
    raw=obj.fields.get("A6","")
    if not raw:
        return None
    try:
        pairs=[part.split("=",1) for part in raw.split(";") if part.strip()]
        values={k.strip():v.strip() for k,v in pairs}
        field=area(values["#POLE"],"ha")
        uses=[(k.strip(),area(v,"ha")) for k,v in pairs if not k.startswith("#")]
        if len(uses)!=int(values["#UZ"]):
            raise ValueError("Niepełny wykaz użytków.")
        ls=sum(v for k,v in uses if LS.fullmatch(k))
        if ls>field:
            raise ValueError("Ls przekracza pole działki.")
        rec=record(nr,scope,field,ls,source="A6")
        rec["uses"]=use_rows(uses)
        return rec
    except (ValueError,KeyError,TypeError):
        return record(nr,scope,None,None,source="A6",issue="Niepełny lub błędny zapis A6.")


def map_key(obj):
    scope=text(obj.fields.get("A3","")).lower()
    return (scope if SCOPE_ID.fullmatch(scope) else "", number(obj.fields.get("A2","")))


def inventory_match(key, entries, map_scopes, source_scopes):
    """Match by full ID; number-only inputs are allowed for one scope.

    Never match a full cadastral ID against a missing or different scope.
    A number-only list is usable only when the opened map is unambiguous.
    """
    if not key[1]:
        return None,key
    rec=entries.get(key)
    if rec is not None:
        return rec,key
    short=("",key[1])
    if len(map_scopes)==1 and len(source_scopes)<=1 and short in entries and (
            not source_scopes or key[0] in source_scopes):
        return entries[short],short
    return None,key


def parcel_inventory(doc, obj, entries):
    """Only this selected parcel's information from the imported Excel registry."""
    key=map_key(obj)
    keys=[map_key(o) for o in doc.objects if o.code=="5216"]
    scopes={k[0] for k in keys}
    source_scopes={k[0] for k in entries if k[0]}
    if not key[1]:
        rec,used=None,key
        note="Brak poprawnego A2. Nie można dopasować właścicieli."
    elif keys.count(key)>1:
        rec,used=None,key
        note="Powtarzający się identyfikator działki. Nie można jednoznacznie dopasować właścicieli."
    else:
        rec,used=inventory_match(key,entries,scopes,source_scopes)
        note=""
    if rec is not None and used!=key:
        note="Dopasowano po numerze działki w jednym obrębie."
    if rec is None:
        return dict(number=key[1],scope=key[0],source=None,fieldM2=None,lsM2=None,
                    register="",owners=[],holders=[],uses=[],note=" ".join(filter(None,(note,"Brak danych ewidencyjnych tej działki."))))
    return dict(number=key[1],scope=key[0],source=rec["source"],fieldM2=rec["field"],
                lsM2=rec["ls"],register=rec["register"],owners=rec["owners"],
                holders=rec["holders"],uses=rec["uses"],
                note=" ".join(filter(None,(note,rec["issue"]))))


def options(values):
    # Keep the existing API key 'excess' for the absolute limit. It now
    # applies in both directions. Percentage is stored in basis points.
    defaults={"minimum":10,"small":40,"tolerance":10,"excess":1000,
              "adjustmentPercentBp":1000}
    if not isinstance(values,dict) or set(values)-set(defaults)-{"fallback","force","adjustmentMode"}:
        raise ValueError("Nieprawidłowe ustawienia rozliczenia.")
    mode=values.get("adjustmentMode","area")
    if mode not in ("area","percent"):
        raise ValueError("Wybierz limit powierzchniowy lub procentowy wyrównania.")
    out={"adjustmentMode":mode}
    for k,d in defaults.items():
        n=values.get(k,d)
        if k=="adjustmentPercentBp":
            if type(n) is not int or not 0<=n<=10000:
                raise ValueError("Limit wyrównania musi wynosić od 0 do 100%, z dokładnością 0,01%.")
        elif type(n) is not int or not 0<=n<=1000000:
            raise ValueError("Progi muszą odpowiadać całym m² (0,0001 ha).")
        out[k]=n
    for k in ("fallback","force"):
        v=values.get(k,False)
        if type(v) is not bool:
            raise ValueError("Nieprawidłowe ustawienia rozliczenia.")
        out[k]=v
    return out


def allocate(weights,total):
    """Largest remainder allocation, stable, exactly preserves target."""
    denom=sum(weights)
    if denom<=0 or total<0:
        raise ValueError("Nie można rozdzielić powierzchni.")
    values=[w*total//denom for w in weights]
    order=sorted(range(len(weights)),key=lambda i:(-(weights[i]*total%denom),i))
    for i in order[:total-sum(values)]:
        values[i]+=1
    return values


def within_adjustment_limits(geo,ls,cfg):
    """Apply only the selected limit, symmetrically for gains and losses."""
    if ls<=0:
        return False
    delta=abs(geo-ls)
    if cfg["adjustmentMode"]=="percent":
        return delta*10000<=ls*cfg["adjustmentPercentBp"]
    return delta<=cfg["excess"]


def automatic_adjustment_blocked(detail,ls,cfg):
    """Do not hide a large discrepancy by dropping small intersections.

    Test the whole rounded geometric area as well as the actual area
    available for allocation after the minimum intersection threshold.
    The explicit force option is unchanged. Zero registered forest is
    handled separately; forcing must never erase genuinely new forest.
    """
    if not detail or not ls or cfg["force"]:
        return False
    measured=m2(fsum(x["geoM2"] for x in detail))
    eligible=sum(x["eligibleM2"] for x in detail
                 if x["eligibleM2"]>0 and x["eligibleM2"]>=cfg["minimum"])
    return not (within_adjustment_limits(measured,ls,cfg) and
                within_adjustment_limits(eligible,ls,cfg))


def proposal(detail,rec,cfg,warnings):
    if warnings or rec is None or rec["field"] is None or rec["ls"] is None:
        return None
    if not detail:
        return 0
    eligible=[x for x in detail if x["eligibleM2"]>0 and x["eligibleM2"]>=cfg["minimum"]]
    for x in detail:
        if x["eligibleM2"]<=0 or x["eligibleM2"]<cfg["minimum"]:
            x["reason"]="Poniżej minimum przecięcia"
            x["settledM2"]=0
    geo=sum(x["eligibleM2"] for x in eligible)
    if not geo:
        warnings.append("Wszystkie przecięcia poniżej minimum — sprawdź.")
        return None
    ls=rec["ls"]
    target=geo if ls==0 or automatic_adjustment_blocked(detail,ls,cfg) else ls
    target=min(target,rec["field"])
    amounts=allocate([x["eligibleM2"] for x in eligible],target)
    kept=[i for i,v in enumerate(amounts) if v>cfg["small"]]
    if not kept and target>0:
        warnings.append("Cała powierzchnia poniżej progu rozliczenia.")
        return None
    removed=sum(v for i,v in enumerate(amounts) if i not in kept)
    if kept:
        amounts[max(kept,key=lambda i:amounts[i])]+=removed
    for i,(x,v) in enumerate(zip(eligible,amounts)):
        x["settledM2"]=v if i in kept else 0
        if i not in kept:
            x["reason"]="Małe wydzielenie — przeniesiono powierzchnię" if v>0 else "Zerowa powierzchnia rozliczona"
            x["removedM2"]=v
    return sum(x["settledM2"] or 0 for x in detail)


def reconcile(doc,index,entries,settings,source,*,equalized=()):
    from .parcel_equalization import equalize_parts
    equalized=set(equalized)
    cfg=options(settings)
    by_parcel=defaultdict(list)
    outside_divisions=0
    outside_area=0.0
    tiny_outside_area=0.0
    overlap_parcels=set()
    for d,pairs in index.division_reports():
        covered=fsum(a for _,a in pairs)
        if len(pairs)>1:
            try:
                union=unary_union([d.shape.intersection(p.shape) for p,_ in pairs])
                if covered-union.area>1.0:
                    overlap_parcels.update(p.fid for p,_ in pairs)
                covered=union.area
            except (GEOSException, ValueError):
                overlap_parcels.update(p.fid for p,_ in pairs)
        if d.area is not None and d.area-covered>.5:
            remainder=d.area-covered
            if m2(remainder)>=max(1,cfg["minimum"]):
                outside_divisions+=1
                outside_area+=remainder
            else:
                tiny_outside_area+=remainder
        for p,a in pairs:
            by_parcel[p.fid].append((d,a))
    groups=defaultdict(list)
    scopes=set()
    for p in index.parcels:
        obj=doc.objects[int(p.fid[1:])]
        scope,nr=map_key(obj)
        scopes.add(scope)
        groups[(scope,nr or "@"+p.fid)].append((p,obj))
    source_scopes={k[0] for k in entries if k[0]}
    taken=set()
    rows=[]
    for key,group in groups.items():
        scope,nr=key
        nr="" if nr.startswith("@") else nr
        rec,used=inventory_match((scope,nr),entries,scopes,source_scopes)
        if rec is not None:
            taken.add(used)
        elif source=="A6" or cfg["fallback"]:
            rec=map_inventory(group[0][1],nr,scope)
        parts=[]
        warnings=[]
        if len(group)>1:
            warnings.append("Powtarzający się identyfikator działki na mapie.")
        if not nr:
            warnings.append("Brak poprawnego A2.")
        geometry_ok=all(p.shape is not None for p,_ in group)
        if not geometry_ok:
            warnings.append("Brak poprawnej geometrii działki.")
        if any(p.fid in overlap_parcels for p,_ in group):
            warnings.append("Nakładanie działek na obszarze wydzielenia (powyżej 1 m²).")
        for p,_ in group:
            parts.extend(by_parcel.get(p.fid,()))
        raw=fsum(a for _,a in parts) if geometry_ok else None
        ls=rec["ls"] if rec else None
        if not parts and not (ls is not None and ls>0) and not (rec and rec["issue"]):
            continue
        if rec and rec["issue"]:
            warnings.append(rec["issue"])
        if geometry_ok and rec and rec["field"] is not None:
            measured=fsum(p.area for p,_ in group)
            if rec["field"]<=0 or measured>20*rec["field"] or rec["field"]>20*measured:
                warnings.append("Duża rozbieżność pola działki — sprawdź jednostkę ewidencji.")
        if not rec:
            warnings.append("Brak działki w wybranej ewidencji.")
        match_note="Dopasowano po numerze działki." if rec and used!=key and rec["source"]=="Excel" else ""
        if geometry_ok and len(group)==1 and len(parts)>1:
            try:
                union=unary_union([group[0][0].shape.intersection(d.shape) for d,_ in parts])
                if raw-union.area>1.0:
                    warnings.append("Nakładające się wydzielenia na działce (powyżej 1 m²).")
            except (GEOSException,ValueError):
                warnings.append("Nie można sprawdzić nakładania wydzieleń.")
        labels=defaultdict(list)
        for d,a in parts:
            label=d.label.strip()
            if not re.fullmatch(r"\d+[a-z][a-z0-9]*",label,re.I):
                warnings.append("Brak poprawnego A1 w wydzieleniu.")
            labels[label].append((d,a))
        detail=[]
        for label,items in labels.items():
            raw_part=fsum(a for _,a in items)
            detail.append(dict(a1=label,geoM2=raw_part,eligibleM2=m2(raw_part),
                               settledM2=None,reason="",ids=[d.fid for d,_ in items],
                               objectAreas=[{"id":d.fid,"areaM2":a} for d,a in items]))
        diff=None if raw is None or ls is None else raw-ls
        if ls is None:
            status="unknown"
        elif not geometry_ok or warnings:
            status="review"
        elif ls>0 and not parts:
            status="missing"
        elif ls==0 and parts:
            status="new"
        elif abs(diff)<=cfg["tolerance"]:
            status="ok"
        elif diff>0:
            status="gain"
        else:
            status="loss"
        if index.invalid_divisions and ls and not parts:
            warnings.append("Nieprawidłowe wydzielenia na mapie — nie można potwierdzić ubytku.")
        if rec and rec["field"] is None:
            warnings.append("Brak powierzchni ewidencyjnej działki.")
        # A microscopic sliver without registered forest is not evidence
        # of newly drawn forest. Keep it inspectable in a separate category.
        tiny=bool(parts and (ls is None or ls==0) and
                  not any(x["eligibleM2"]>=max(1,cfg["minimum"]) for x in detail)
                  and all(w=="Brak działki w wybranej ewidencji." for w in warnings))
        if tiny:
            status="tiny"
            settled=0
            for x in detail:
                x["settledM2"]=0
                x["reason"]="Poniżej minimum przecięcia"
        else:
            settled=proposal(detail,rec,cfg,warnings)
        # A6 can provide an honest area comparison, not a register number.
        can_export=tiny or (settled is not None and not warnings and (settled==0 or bool(rec and rec["register"])))
        if settled and not (rec and rec["register"]):
            warnings.append("Brak J. rej. — uzupełnij ewidencję przed eksportem krzyżówek.")
        eligible=bool(can_export and rec and rec["source"]=="Excel" and len(group)==1 and
                      settled is not None and ls is not None and settled!=ls and
                      any(p["settledM2"] for p in detail))
        adjusted=[]
        if eligible and group[0][0].fid in equalized:
            adjusted=equalize_parts(detail,ls)
            settled=ls
            eligible=False
        blocked=bool(not adjusted and settled is not None and
                     automatic_adjustment_blocked(detail,ls,cfg))
        adjustment_note=""
        if blocked:
            percent=f"{abs(diff)*100/ls:.2f}".replace(".",",")
            if cfg["adjustmentMode"]=="percent":
                limit=f"{cfg['adjustmentPercentBp']/100:.2f}".replace(".",",")+"%"
            else:
                limit=f"{cfg['excess']/10000:.4f}".replace(".",",")+" ha"
            adjustment_note=(f"Nie wyrównano automatycznie. Różnica geometryczna: {percent}% Ls. "
                             f"Przekroczono wybrany limit {limit} "
                             "(także po odrzuceniu przecięć poniżej minimum). "
                             "Rozliczenie pozostaje geometryczne, maksymalnie do pola działki.")
        method=("Wyrównano równą różnicą do Ls" if adjusted else
                "Pominięto drobne przecięcie" if tiny else
                "Wymaga kontroli" if settled is None else
                "Brak wydzieleń" if not parts else
                adjustment_note if blocked else
                "Wymuszone wyrównanie proporcjonalne do Ls" if cfg["force"] and ls and settled==ls else
                "Wyrównano proporcjonalnie do Ls" if ls and settled==ls else
                "Pole geometryczne, z ograniczeniem do pola działki")
        rows.append(dict(number=nr,scope=scope,fids=[p.fid for p,_ in group],
                         bounds=list(group[0][0].shape.bounds) if geometry_ok else None,
                         fieldM2=rec["field"] if rec else None,lsM2=ls,geoM2=raw,
                         differenceM2=diff,settledM2=settled,status=status,
                         source=rec["source"] if rec else "—",register=rec["register"] if rec else "",
                         owner=rec["owner"] if rec else "",warnings=list(dict.fromkeys(warnings)),
                         matchNote=match_note,method=method,canExport=can_export,parts=detail,
                         canEqualize=eligible,equalizedParts=adjusted,
                         adjustmentBlocked=blocked,adjustmentNote=adjustment_note))
    for key,rec in entries.items():
        if key in taken or not (rec["ls"] or rec["issue"]):
            continue
        rows.append(dict(number=rec["number"],scope=rec["scope"],fids=[],bounds=None,
                         fieldM2=rec["field"],lsM2=rec["ls"],geoM2=None,differenceM2=None,
                         settledM2=None,status="outside",source=rec["source"],register=rec["register"],
                         owner=rec["owner"],warnings=["Brak odpowiadającej działki na mapie."]+
                         ([rec["issue"]] if rec["issue"] else []),matchNote="",method="Poza zakresem mapy",canExport=False,parts=[]))
    if len(rows)>MAX_REPORT_ROWS:
        raise ValueError("Zbyt wiele działek w rozliczeniu (maks. 20 000).")
    rows.sort(key=lambda r:(r["scope"],tuple(int(x) if x.isdecimal() else x
              for x in re.split(r"(\d+)",r["number"]))))
    counts=defaultdict(int)
    for r in rows:
        counts[r["status"]]+=1
    ready=[r for r in rows if r["canExport"]]
    return dict(rows=rows,counts=dict(counts),settings=cfg,
                summary=dict(parcels=len(rows),mapParcels=len(index.parcels),
                    inventoryM2=sum(r["lsM2"] or 0 for r in rows if r["fids"]),
                    geoM2=fsum(r["geoM2"] or 0 for r in rows),
                    settledM2=sum(r["settledM2"] or 0 for r in ready),
                    review=len(rows)-len(ready),tiny=counts.get("tiny",0),
                    outsideDivisions=outside_divisions,outsideAreaM2=outside_area,
                    tinyOutsideAreaM2=tiny_outside_area,invalidDivisions=index.invalid_divisions,
                    invalidParcels=index.invalid_parcels,ready=len(ready)))
