"""Read-only, revision-bound checklist of potential MAP completion issues."""
from collections import defaultdict
import re

from .reconciliation import options as recon_options, reconcile
from .topology_audit import inspect_topology, POLYGON_CODES
from .compartment_boundary import area_report

CHECKS = (
    ("geometry", "Poprawność geometrii"),
    ("topology", "Topologia poligonów"),
    ("numbers", "Oddziały i numeracja 6900"),
    ("letters", "Literowanie wydzieleń 5310"),
    ("missing", "Las bez wydzieleń 5310"),
    ("balance", "Zgodność powierzchni z ewidencją"),
    ("registry", "Brakujące lub niejednoznaczne dane"),
)
CHECK_KEYS = tuple(key for key, _ in CHECKS)
DEFAULTS = {"mode": "absolute", "absoluteM2": 100, "percentBp": 100,
            "checks": list(CHECK_KEYS)}
LIMIT = 600


def validate_preferences(value):
    if not isinstance(value, dict) or set(value) != set(DEFAULTS):
        raise ValueError("Nieprawidłowe ustawienia asystenta.")
    mode, absolute, percent, checks = (value[k] for k in ("mode","absoluteM2","percentBp","checks"))
    if mode not in ("absolute", "percent", "combined"):
        raise ValueError("Wybierz rodzaj tolerancji.")
    if type(absolute) is not int or not 0 <= absolute <= 1000000:
        raise ValueError("Tolerancja musi wynosić od 0 do 100 ha, z dokładnością do 1 m².")
    if type(percent) is not int or not 0 <= percent <= 10000:
        raise ValueError("Tolerancja procentowa: od 0 do 100%, z dokładnością do 0,01%.")
    if (not isinstance(checks, list) or not checks or len(checks)>len(CHECK_KEYS)
            or any(not isinstance(key,str) or key not in CHECK_KEYS for key in checks)
            or len(set(checks)) != len(checks)):
        raise ValueError("Wybierz przynajmniej jedną obsługiwaną kontrolę.")
    return {"mode":mode,"absoluteM2":absolute,"percentBp":percent,
            "checks":[key for key in CHECK_KEYS if key in checks]}


def exceeds_tolerance(settled, expected, cfg):
    """Integer arithmetic: exact boundary is accepted, percent uses Ls."""
    delta = abs(settled-expected)
    absolute = cfg["absoluteM2"]*10000
    relative = expected*cfg["percentBp"]
    mode = cfg["mode"]
    threshold = absolute if mode=="absolute" else relative if mode=="percent" else max(absolute,relative)
    return delta*10000 > threshold, threshold/10000


class Checklist:
    def __init__(self, cfg):
        self.groups = {key:dict(key=key,title=title,count=0,issues=[],status="ok",note="")
                       for key,title in CHECKS}
        for key in CHECK_KEYS:
            if key not in cfg["checks"]:
                self.unavailable(key,"Pominięta przez użytkownika.","disabled")

    def enabled(self,key):
        return self.groups[key]["status"]!="disabled"

    def unavailable(self,key,note,status="unavailable"):
        if self.enabled(key):
            self.groups[key].update(status=status,note=note)

    def issue(self,key,title,description,ids=(),bounds=None,**extra):
        if not self.enabled(key):
            return
        group=self.groups[key]
        group["count"]+=1
        if group["status"]=="ok":
            group["status"]="issues"
        if len(group["issues"]) < LIMIT:
            group["issues"].append(dict(id=key+"-"+str(group["count"]),title=title,
                description=description,ids=list(ids)[:20],bounds=bounds,**extra))

    def result(self):
        for group in self.groups.values():
            group["omitted"]=max(0,group["count"]-len(group["issues"]))
        return list(self.groups.values())


def build_checklist(doc, entries, uid_counts, token, revision, generation,
                    preferences, inventory, settlement_index, settings, cached_reconciliation=None):
    """One consistent snapshot; no workbook owner data leaves this function."""
    cfg=validate_preferences(preferences)
    out=Checklist(cfg)
    lookup={e.fid:e for e in entries}
    divisions=[e for e in entries if e.obj.code=="5310"]
    closed=[e for e in divisions if e.obj.is_closed]
    def locate(ids):
        boxes=[lookup[fid].bbox for fid in ids if fid in lookup]
        if not boxes:
            return None
        return [min(b[0] for b in boxes),min(b[1] for b in boxes),
                max(b[2] for b in boxes),max(b[3] for b in boxes)]

    if out.enabled("geometry") or out.enabled("topology"):
        polygons=[e for e in entries if e.obj.code in POLYGON_CODES]
        if not polygons:
            for key in ("geometry","topology"):
                out.unavailable(key,"Brak obiektów o kodach poligonowych.")
        else:
            audit=inspect_topology(polygons,document_token=token,revision=revision,
                                   attributes=True,repeated_a1=False,uid_counts=uid_counts)
            geometry={"open","invalid","missing_id","duplicate_id","repeated_vertex"}
            topology={"overlap","duplicate","gap","node"}
            for key,kinds in (("geometry",geometry),("topology",topology)):
                if not out.enabled(key):
                    continue
                for item in audit["issues"]:
                    if item["kind"] in kinds:
                        out.issue(key,item["title"],item["description"],item["ids"],item["bounds"])
                group=out.groups[key]
                group["count"]=sum(audit["counts"].get(kind,0) for kind in kinds)
                if group["count"]:
                    group["status"]="issues"
                if not audit["analysisComplete"]:
                    out.unavailable(key,"Kontrola częściowa — osiągnięto limity analizy. Użyj szczegółowej kontroli topologii.","partial")
    if out.enabled("numbers"):
        try:
            report=area_report(doc)
            areas=report["areas"]
            diagnostics=report["diagnostics"]
            if not areas:
                if divisions or diagnostics["boundaries"]:
                    out.issue("numbers","Brak zamkniętych oddziałów 5214",
                              "Sprawdź przebieg granic w narzędziu Podział 5214.")
                else:
                    out.unavailable("numbers","Brak granic 5214 i wydzieleń 5310.")
            for key,title in (("danglingSegments","Niedomknięte końce granic"),
                              ("cutSegments","Odcinki poza zamkniętymi obszarami"),
                              ("invalidRings","Nieprawidłowe pierścienie granic")):
                if diagnostics[key]:
                    out.issue("numbers",title,f"Liczba odcinków: {diagnostics[key]}. Sprawdź sieć 5214.")
            contained=set()
            crossing=set()
            numbered=defaultdict(list)
            for area in areas:
                inside=area["divisionIds"]
                contained.update(inside)
                crossing.update(area["crossingIds"])
                numbers=area["numbers"]
                count=area["numberCount"]
                valid=count==1 and len(numbers)==1 and bool(re.fullmatch(r"[0-9]+",numbers[0]))
                if not valid:
                    out.issue("numbers","Oddział bez jednoznacznego numeru 6900",
                              "Wstaw jeden poprawny numer oddziału. Sugerowany: "+(area["defaultNumber"] or "brak"),
                              (),area["bounds"])
                    continue
                nr=numbers[0]
                numbered[nr].append(area)
                wrong=[fid for fid in inside if fid in lookup and
                       (match:=re.match(r"^\s*([0-9]+)",lookup[fid].obj.fields.get("A1","")))
                       and match.group(1)!=nr]
                for fid in wrong:
                    out.issue("numbers","Numer A1 niezgodny z oddziałem "+nr,
                              "Sprawdź przypisanie wydzielenia do oddziału.",[fid],locate([fid]))
            for nr,items in numbered.items():
                if len(items)>1:
                    for area in items:
                        out.issue("numbers","Powtarzający się numer oddziału "+nr,
                                  "Sprawdź, czy obszary mają mieć odrębne numery.",(),area["bounds"])
            for fid in sorted(crossing):
                out.issue("numbers","Wydzielenie przecina granicę oddziału",
                          "Sprawdź, czy podział 5214 i geometria 5310 są zgodne.",[fid],locate([fid]))
            if areas:
                for entry in closed:
                    if entry.fid not in contained and entry.fid not in crossing:
                        out.issue("numbers","Wydzielenie poza zamkniętym oddziałem",
                                  "Sprawdź granice 5214 lub geometrię wydzielenia.",[entry.fid],entry.bbox)
        except (ValueError,ArithmeticError) as exc:
            out.unavailable("numbers","Nie ukończono analizy granic: "+str(exc),"partial")
    if out.enabled("letters"):
        if not closed:
            out.unavailable("letters","Brak zamkniętych wydzieleń 5310.")
        labels=defaultdict(list)
        for entry in closed:
            a1=str(entry.obj.fields.get("A1","") or "").strip()
            if not re.fullmatch(r"\d+[a-z][a-z0-9]*",a1,re.I):
                out.issue("letters","Brak pełnego oznaczenia A1",
                          "Oczekiwany numer oddziału i litera wydzielenia, np. 12a. Obecnie: "+(a1 or "brak"),
                          [entry.fid],entry.bbox)
            else:
                labels[a1.casefold()].append(entry)
        for label,items in labels.items():
            if len(items)>1:
                ids=[e.fid for e in items]
                out.issue("letters","Powtarzające się A1: "+label,
                          f"{len(ids)} obiektów. Może być prawidłowe dla rozłącznych części tego samego wydzielenia — oceń ręcznie.",
                          ids,locate(ids))
    registry_checks=[key for key in ("missing","balance","registry") if out.enabled(key)]
    if registry_checks:
        if not inventory:
            for key in registry_checks:
                out.unavailable(key,"Wczytaj ewidencję XLS/XLSX w Rozliczaniu lub inspektorze.")
        else:
            try:
                settings=recon_options({**settings,"fallback":False})
                report=cached_reconciliation
                if report is None or report["settings"]!=settings:
                    report=reconcile(doc,settlement_index(),inventory,settings,"Excel")
                for row in report["rows"]:
                    ids=row["fids"]
                    bounds=locate(ids)
                    title="Działka "+(row["number"] or "(brak A2)")
                    scope=row["scope"]
                    if scope:
                        title+=" · "+scope
                    ls,settled,geo=row["lsM2"],row["settledM2"],row["geoM2"]
                    if ls is not None and ls>0 and geo==0 and ids and not row["parts"]:
                        out.issue("missing",title,"Brak przecięcia 5310. Ls w ewidencji: "+f"{ls/10000:.4f} ha.",ids,bounds)
                    if ids and ls is not None and settled is not None:
                        different,limit=exceeds_tolerance(settled,ls,cfg)
                        if different:
                            out.issue("balance",title,
                                      f"Rozliczono {settled/10000:.4f} ha, ewidencja Ls {ls/10000:.4f} ha. Tolerancja {limit/10000:.4f} ha.",
                                      ids,bounds,deltaM2=settled-ls,limitM2=limit)
                    if row["status"] in {"unknown","outside","review"} or settled is None or not row["canExport"]:
                        reasons="; ".join(row["warnings"]) or "Brak pewnego wyniku rozliczenia."
                        out.issue("registry",title,reasons,ids,bounds)
                summary=report["summary"]
                if summary["outsideDivisions"]:
                    out.issue("registry","Wydzielenia częściowo poza działkami",
                              f"{summary['outsideDivisions']} obiektów — sprawdź pokrycie działek 5216.")
            except (ValueError,ArithmeticError) as exc:
                for key in registry_checks:
                    out.unavailable(key,"Nie ukończono rozliczenia: "+str(exc),"partial")
    return dict(documentToken=token,revision=revision,inventoryGeneration=generation,
                preferences=cfg,groups=out.result())
