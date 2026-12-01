"""FORESTLY-layout workbook plus explicit unresolved records."""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from .settlement_excel import _text, _write_row, _ha, DARK

MAIN=["Kolumna_A","J. rej.","nr_dz","litery","pow geo","ROZLICZONE",
      "Kolumna_G","nr_dz_ewid","pow ls","pow dz","właściciel"]
MISSING=["J. rej.","nr_dz","pow ls","pow dz","właściciel"]
SMALL=["J. rej.","nr działki","litera","pow geo","ROZLICZONE (było)","pow ls","właściciel"]


def generate_reconciled(report):
    book=Workbook()
    book.remove(book.active)
    def sheet(name,headers,area_cols,data,title=None):
        ws=book.create_sheet(name)
        h=2 if title else 1
        if title:
            _text(ws.cell(1,1),title)
            ws.cell(1,1).font=Font(bold=True,size=14,color=DARK)
            ws.row_dimensions[1].height=24
        for c,label in enumerate(headers,1):
            cell=ws.cell(h,c)
            _text(cell,label)
            cell.fill=PatternFill("solid",fgColor=DARK)
            cell.font=Font(bold=True,color="FFFFFF")
            cell.alignment=Alignment(wrap_text=True,vertical="center")
            ws.column_dimensions[get_column_letter(c)].width=55 if label in {"właściciel","Uwagi"} else max(15,min(28,len(label)+5))
        ws.row_dimensions[h].height=30
        for i,values in enumerate(data,h+1):
            _write_row(ws,i,values,area_cols)
        if ws.max_row>h:
            ws.auto_filter.ref=f"A{h}:{get_column_letter(len(headers))}{ws.max_row}"
        ws.freeze_panes=f"A{h+1}"
        ws.sheet_view.showGridLines=False
        return ws
    main,missing,small,gain,loss,review=[],[],[],[],[],[]
    for r in report["rows"]:
        nr,reg,owner=r["number"],r["register"],r["owner"]
        ls,field,geo,settled=(_ha(r[k]) for k in ("lsM2","fieldM2","geoM2","settledM2"))
        if not r["canExport"]:
            review.append([r["scope"],nr,reg,r["source"],ls,geo,settled,
                           "; ".join(r["warnings"]) or "Wymaga kontroli"])
            continue
        if r["status"]=="missing":
            missing.append([reg,nr,ls,field,owner])
        for p in r["parts"]:
            if p["reason"] and p["settledM2"]==0:
                small.append([reg,nr,p["a1"],_ha(p["geoM2"]),
                              _ha(p.get("removedM2",0)),ls,owner])
            elif p["settledM2"] is not None:
                main.append(["",reg,nr,p["a1"],_ha(p["geoM2"]),_ha(p["settledM2"]),
                             "",nr,ls,field,owner])
        if r["lsM2"] is not None and r["settledM2"] is not None:
            delta=r["settledM2"]-r["lsM2"]
            if delta:
                line=[reg,nr,settled,ls,_ha(delta),field,owner]
                (gain if delta>0 else loss).append(line)
    ws=sheet("Tabela_Glowna",MAIN,{5,6,9,10},main)
    for i,row in enumerate(main,2):
        ws.cell(i,6).font=Font(bold=True)
    sheet("Nieotaksowane",MISSING,{3,4},missing)
    sheet("Ponizej 0,004 ha",SMALL,{4,5,6},small,title="MAŁE PRZECIĘCIA I WYDZIELENIA — DO KONTROLI")
    cols=["J. rej.","nr działki","aktualna pow ls","ls ewidenca"]
    sheet("PRZYBYLO",cols+["ile przybyło","pow dz","właściciel"],{3,4,5,6},gain,title="PRZYBYŁO")
    sheet("UBYLO",cols+["ile ubyło","pow dz","właściciel"],{3,4,5,6},loss,title="UBYŁO")
    summary=report["summary"]
    if summary["outsideDivisions"]:
        review.append(["","","","MAP",None,_ha(summary["outsideAreaM2"]),None,
                       f'{summary["outsideDivisions"]} wydzieleń poza działkami — sprawdź zakres mapy.'])
    if summary["invalidDivisions"] or summary["invalidParcels"]:
        review.append(["","","","MAP",None,None,None,
                       f'Nieprawidłowa geometria: {summary["invalidParcels"]} działek, {summary["invalidDivisions"]} wydzieleń.'])
    if review:
        sheet("Do_sprawdzenia",["Obręb ID","nr działki","J. rej.","Źródło","Ls [ha]",
              "Mapa [ha]","Propozycja [ha]","Uwagi"],{5,6,7},review,
              title="NIE WCHODZĄ DO KRZYŻÓWEK — wymagają sprawdzenia")
    out=BytesIO()
    book.save(out)
    book.close()
    return out.getvalue()
