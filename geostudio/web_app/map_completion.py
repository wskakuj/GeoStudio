"""Four read-only checks for completion of a forestry MAP."""
from collections import defaultdict
import re

from .reconciliation import options as recon_options, reconcile

CHECKS = (
    ("letters", "Literowanie wydzieleń"),
    ("missing", "Niewkreślone lasy"),
    ("balance", "Zgodność powierzchni z ewidencją"),
    ("registry", "Brak ewidencji działki"),
)
CHECK_KEYS=tuple(key for key,_ in CHECKS)
DEFAULTS={"mode":"absolute","absoluteM2":100,"percentBp":100}
LIMIT=600


def validate_preferences(value):
    if not isinstance(value,dict) or set(value)!=set(DEFAULTS):
        raise ValueError("Nieprawidłowe ustawienia asystenta.")
    mode,absolute,percent=(value[k] for k in ("mode","absoluteM2","percentBp"))
    if mode not in ("absolute","percent"):
        raise ValueError("Wybierz tolerancję w ha lub %.")
    if type(absolute) is not int or not 0<=absolute<=1000000:
        raise ValueError("Tolerancja musi wynosić od 0 do 100 ha, z dokładnością do 1 m².")
    if type(percent) is not int or not 0<=percent<=10000:
        raise ValueError("Tolerancja procentowa: od 0 do 100%, z dokładnością do 0,01%.")
    return {"mode":mode,"absoluteM2":absolute,"percentBp":percent}


def migrate_preferences(value):
    if not isinstance(value,dict):
        return dict(DEFAULTS)
    migrated={k:value.get(k,default) for k,default in DEFAULTS.items()}
    if migrated["mode"]=="combined":
        migrated["mode"]="absolute"
    return validate_preferences(migrated)


def exceeds_tolerance(settled,expected,cfg):
    delta=abs(settled-expected)
    threshold=cfg["absoluteM2"]*10000 if cfg["mode"]=="absolute" else expected*cfg["percentBp"]
    return delta*10000>threshold,threshold/10000


class Checklist:
    def __init__(self):
        self.groups={key:dict(key=key,title=title,count=0,issues=[],status="ok",note="")
                     for key,title in CHECKS}

    def unavailable(self,key,note,status="unavailable"):
        self.groups[key].update(status=status,note=note)

    def issue(self,key,title,description,ids=(),bounds=None,**extra):
        group=self.groups[key]
        group["count"]+=1
        if group["status"]=="ok":
            group["status"]="issues"
        if len(group["issues"])<LIMIT:
            group["issues"].append(dict(id=key+"-"+str(group["count"]),title=title,
                description=description,ids=list(ids)[:20],bounds=bounds,**extra))

    def result(self):
        for group in self.groups.values():
            group["omitted"]=max(0,group["count"]-len(group["issues"]))
        return list(self.groups.values())


def build_checklist(doc,entries,uid_counts,token,revision,generation,
                    preferences,inventory,settlement_index,settings,cached_reconciliation=None,
                    *,red_fids=(),equalized=()):
    cfg=validate_preferences(preferences)
    out=Checklist()
    lookup={e.fid:e for e in entries}
    red=set(red_fids)
    closed=[e for e in entries if e.obj.code=="5310" and e.obj.is_closed]
    def locate(ids):
        boxes=[lookup[fid].bbox for fid in ids if fid in lookup]
        if not boxes:
            return None
        return [min(b[0] for b in boxes),min(b[1] for b in boxes),
                max(b[2] for b in boxes),max(b[3] for b in boxes)]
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
    registry_checks=("missing","balance","registry")
    if not inventory:
        for key in registry_checks:
            out.unavailable(key,"Wczytaj ewidencję XLS/XLSX w Rozliczaniu lub inspektorze.")
    else:
        try:
            settings=recon_options({**settings,"fallback":False})
            report=cached_reconciliation
            if report is None or report["settings"]!=settings:
                report=reconcile(doc,settlement_index(),inventory,settings,"Excel",equalized=equalized)
            incomplete=0
            for row in report["rows"]:
                ids=row["fids"]
                if not ids:
                    continue
                # Red public/institutional parcels intentionally have no
                # 5310; do not report the excluded forest as a discrepancy.
                if all(fid in red for fid in ids):
                    continue
                bounds=locate(ids)
                title="Działka "+(row["number"] or "(brak A2)")
                scope=row["scope"]
                ls,settled,geo=row["lsM2"],row["settledM2"],row["geoM2"]
                if ls is not None and ls>0 and geo==0 and not row["parts"]:
                    out.issue("missing",title,"Las niewkreślony. Ls w ewidencji: "+f"{ls/10000:.4f}".replace(".",",")+" ha.",ids,bounds,scope=scope)
                if ls is not None and settled is not None:
                    different,limit=exceeds_tolerance(settled,ls,cfg)
                    if different:
                        out.issue("balance",title,
                                  f"Rozliczono {settled/10000:.4f} ha, ewidencja Ls {ls/10000:.4f} ha. Tolerancja {limit/10000:.4f} ha.",
                                  ids,bounds,scope=scope,settledM2=settled,lsM2=ls,deltaM2=settled-ls,limitM2=limit)
                elif ls is not None:
                    incomplete+=1
                if row["source"]!="Excel" or ls is None or len(ids)>1:
                    reasons=("Brak dopasowanej ewidencji działki." if row["source"]!="Excel" else
                             "Brak jednoznacznych danych ewidencyjnych działki.")
                    out.issue("registry",title,reasons,ids,bounds,scope=scope)
            if incomplete:
                out.unavailable("balance",f"{incomplete} działek bez pewnego wyniku rozliczenia. Sprawdź Rozliczanie.","partial")
        except (ValueError,ArithmeticError) as exc:
            for key in registry_checks:
                out.unavailable(key,"Nie ukończono rozliczenia: "+str(exc),"partial")
    return dict(documentToken=token,revision=revision,inventoryGeneration=generation,
                preferences=cfg,groups=out.result())
