"""Assign numeric A1 compartment prefixes to complete 5310 in one 5214 face."""
from __future__ import annotations

from collections import Counter
import re

from .compartment_boundary import area_report
from .literowanie import ODDZIAL_RE, _attr_indices, apply_literation

LETTER_SUFFIX = re.compile(r"[a-z]+", re.ASCII)


def validated_number(value):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{1,128}",value.strip()):
        raise ValueError("Numer oddziału dla literowania musi zawierać od 1 do 128 cyfr.")
    return value.strip()


def assigned_a1(old,number,preserve_letters):
    # Preserve ordinary forestry suffixes, including a bare letter.
    # Other text is intentionally replaced, with preview.
    if not preserve_letters:
        return number
    match=ODDZIAL_RE.match(old)
    suffix=(old[match.end():] if match else old).strip()
    if LETTER_SUFFIX.fullmatch(suffix):
        if len(number)+len(suffix)>512:
            raise ValueError("Nowe A1 przekracza 512 znaków.")
        return number+suffix
    return number


def plan_assignment(doc,area_id,number,preserve_letters):
    number=validated_number(number)
    if type(preserve_letters) is not bool:
        raise ValueError("Nieprawidłowa opcja zachowania liter.")
    if not isinstance(area_id,str) or not re.fullmatch(r"area-[1-9][0-9]{0,2}",area_id):
        raise ValueError("Nieprawidłowy identyfikator obszaru 5214.")
    report=area_report(doc)
    area=next((a for a in report["areas"] if a["id"]==area_id),None)
    if area is None:
        raise ValueError("Nie znaleziono obszaru. Przelicz podział 5214.")
    counts=Counter(o.uid for o in doc.objects if o.uid)
    rows=[]
    missing=0
    replaced=0
    kept=0
    for fid in area["divisionIds"]:
        obj=doc.objects[int(fid[1:])]
        if (obj.code!="5310" or not obj.uid or counts[obj.uid]!=1 or
                doc.by_id.get(obj.uid) is not obj or
                len(_attr_indices(doc,obj,b"ID"))!=1 or
                len(_attr_indices(doc,obj,b"A1"))!=int("A1" in obj.fields)):
            raise ValueError("Niejednoznaczny ID lub A1 wydzielenia "+(obj.uid or fid)+
                             ". Przerwano całą operację.")
        before=obj.fields.get("A1","")
        after=assigned_a1(before,number,preserve_letters)
        if before==after:
            kept+=1
            continue
        missing+=int("A1" not in obj.fields)
        replaced+=int(bool(before.strip()))
        rows.append({"id":fid,"uid":obj.uid,"before":before,"after":after})
    return {"areaId":area_id,"number":number,"preserveLetters":preserve_letters,
            "selected":len(area["divisionIds"]),"changedObjects":len(rows),
            "alreadyEqual":kept,"addedFields":missing,"replacedValues":replaced,
            "crossingSkipped":len(area["crossingIds"]),"canApply":bool(rows),
            "rows":rows}


def apply_assignment(doc,plan):
    # Reuse the native A1 writer and L-descriptor preparation of literowanie.
    return apply_literation(doc,plan)
