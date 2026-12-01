"""Regression: native codes, real intersections, workbook and inspector."""
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app
from geostudio.web_app.settlement import SettlementIndex
from geostudio.web_app.settlement_excel import generate_xlsx


def square(x,y,s=10):
    return [(x,y),(x+s,y),(x+s,y+s),(x,y+s)]


def fixture():
    return (MapBuilder()
        .object("5216","PARCEL-1",{"A2":"101"},square(0,0))
        .object("5216","PARCEL-2",{"A2":"102"},square(10,0))
        .object("5310","SPLIT",{"A1":"1a"},square(5,0))
        .object("5310","SAME",{"A1":"1a"},square(0,0,2))
        .object("5310","NO-A1",{},square(1,3,1))
        .object("5310","OUTSIDE",{"A1":"1c"},square(20,0))
        .object("5220","NOT-5310",{"A1":"1z"},square(0,0))
        .object("5310","TINY",{"A1":"1d"},square(0,8,.5))
        .object("5310","FORMULA",{"A1":"=1+1"},square(3,3,1))
        .build())


def test_parcel_inspector_all_real_intersections_without_aggregation():
    index=SettlementIndex(GeoMap(fixture()))
    r=index.parcel_report("f0")
    assert r["areaM2"]==100
    assert [(x["id"],x["a1"],x["areaM2"]) for x in r["rows"]]==[
        ("f2","1a",50),("f3","1a",4),("f4","",1),("f7","1d",.25),("f8","=1+1",1)]
    assert r["totalIntersectionM2"]==56.25
    assert "Powtórzone A1" in r["rows"][0]["warnings"]
    r=index.parcel_report("f1")
    assert [(x["id"],x["areaM2"]) for x in r["rows"]]==[("f2",50)]


def test_workbook_preserves_objects_filters_units_and_safe_text():
    index=SettlementIndex(GeoMap(fixture()))
    raw,report=generate_xlsx(index,"Próba.MAP")
    assert report["divisions"]==6 and report["parcels"]==2
    assert report["positions"]==6 and report["missingA1"]==1
    wb=load_workbook(BytesIO(raw))
    assert wb.sheetnames==["Wydzielenia","Przecięcia"]
    ws,ds=wb["Wydzielenia"],wb["Przecięcia"]
    assert ws.freeze_panes=="B5" and ds.freeze_panes=="C5"
    assert ws.max_column==5 and ds.max_column==4
    assert ws.max_row==10 and ds.max_row==11
    assert list(c.value for c in ws[4])==[
        "A1 wydzielenia","Pow. wydzielenia [ha]","Suma przecięć [ha]",
        "Różnica [ha]","Liczba działek"]
    assert list(c.value for c in ds[4])==[
        "A1 wydzielenia","Działka A2","Pow. na działce [ha]","Pow. wydzielenia [ha]"]
    assert not ws.tables and not ds.tables
    assert ws.auto_filter.ref=="A4:E10" and ds.auto_filter.ref=="A4:D11"
    assert ws["A5"].value=="1a" and ws["B5"].value==.01 and ws["C5"].value==.01
    assert ws["D5"].value==0 and ws["E5"].value==2
    assert ds["A5"].value==ds["A6"].value=="1a"
    assert [ds[f"B{r}"].value for r in (5,6)]==["101","102"]
    assert [ds[f"C{r}"].value for r in (5,6)]==[.005,.005]
    assert [ds[f"D{r}"].value for r in (5,6)]==[.01,.01]
    outside=next(row for row in ds.iter_rows(min_row=5) if row[0].value=="1c")
    assert outside[1].value=="—" and outside[2].value is None
    tiny=next(row for row in ds.iter_rows(min_row=5) if row[0].value=="1d")
    # Positive geometry is retained as a row even if it rounds to 0.0000 ha.
    assert tiny[2].value==0
    formula=next(row for row in ds.iter_rows(min_row=5) if row[0].value=="=1+1")
    assert formula[0].value=="=1+1" and formula[0].data_type=="s"
    for sheet, cols in [(ws,"BCD"),(ds,"CD")]:
        for col in cols:
            for row in range(5,sheet.max_row+1):
                cell=sheet[f"{col}{row}"]
                assert cell.number_format=="0.0000"
                if cell.value is not None:
                    assert isinstance(cell.value,(int,float))
                    assert cell.value==round(cell.value,4)
    wb.close()


def test_stored_hectares_round_to_four_decimal_places():
    from geostudio.web_app.settlement_excel import _ha
    assert _ha(12345.6789)==1.2346
    assert _ha(12344.9999)==1.2345
    assert _ha(12345)==1.2345
    assert _ha(.5)==.0001 and _ha(-.5)==-.0001
    assert _ha(.25)==0 and _ha(-.25)==0 and _ha(None) is None
    # Verify a fractional square metre round trip, not just a format string.
    data=(MapBuilder().object("5216","P",{"A2":"0001"},square(0,0))
          .object("5310","S",{"A1":"1a"},[(0,0),(1.6,0),(1.6,1),(0,1)]).build())
    raw,report=generate_xlsx(SettlementIndex(GeoMap(data)),"round.MAP")
    wb=load_workbook(BytesIO(raw))
    assert report["intersectionAreaM2"]==pytest.approx(1.6)
    assert wb["Wydzielenia"]["B5"].value==.0002
    assert wb["Wydzielenia"]["C5"].value==.0002
    assert wb["Przecięcia"]["B5"].value=="0001"
    assert wb["Przecięcia"]["C5"].value==.0002
    wb.close()


def test_excel_package_has_simple_valid_filtered_ranges():
    from xml.etree import ElementTree as ET
    from zipfile import ZipFile
    raw,_=generate_xlsx(SettlementIndex(GeoMap(fixture())),"Próba.MAP")
    ns={"m":"http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with ZipFile(BytesIO(raw)) as archive:
        assert archive.testzip() is None
        names=archive.namelist()
        assert not any(n.startswith("xl/tables/") for n in names)
        assert not any(n.startswith("xl/worksheets/sheet3") for n in names)
        for name in names:
            if name.endswith((".xml",".rels")):
                ET.fromstring(archive.read(name))
        for number,ref,merges in [(1,"A4:E10",["A1:E1","A2:E2"]),
                                  (2,"A4:D11",["A1:D1","A2:D2"])]:
            xml=ET.fromstring(archive.read(f"xl/worksheets/sheet{number}.xml"))
            assert xml.find("m:autoFilter",ns).get("ref")==ref
            assert xml.find("m:tableParts",ns) is None
            assert xml.find("m:conditionalFormatting",ns) is None
            # openpyxl stores merge ranges in a set; XML order is immaterial.
            # Compare sorted lists to also reject missing or duplicate ranges.
            assert sorted(c.get("ref") for c in xml.findall("m:mergeCells/m:mergeCell",ns))==sorted(merges)
            assert not xml.findall(".//m:f",ns)


def test_enclave_multipart_and_visible_cutouts():
    b=MapBuilder().object("5216","PARCEL",{"A2":"1"},square(0,0,20))
    b.raw("*5310 255 24 0").field("ID","DIV").field("A1","1a")
    for ring in (square(0,0),square(2,2,2),square(12,0,5)):
        for i,(x,y) in enumerate(ring+[ring[0]]):
            b.raw(f"P {0 if i==4 else 1} {x} {y}")
    assert SettlementIndex(GeoMap(b.build())).parcel_report("f0")["totalIntersectionM2"]==121
    raw=(MapBuilder().object("5216","P",{"A2":"1"},square(0,0,20))
         .object("5310","PARENT",{"A1":"1a"},square(0,0))
         .object("5310","CHILD",{"A1":"1b"},square(2,2,2)).build())
    w=PreviewWorkspace()
    meta=w.load_map(raw,"cut.MAP")
    assert w.details("f0")["parcelSettlement"]["totalIntersectionM2"]==104
    w._raise_to_top(["CHILD"])
    r=w.details("f0")["parcelSettlement"]
    assert [x["areaM2"] for x in r["rows"]]==[96,4]
    report=w.prepare_excel(meta["documentToken"],meta["revision"])
    assert report["intersectionAreaM2"]==100
    assert w.export_copy(meta["documentToken"])[1]==raw


def test_api_revision_cache_and_save_as(tmp_path,monkeypatch):
    from geostudio.web_app import native_picker as p
    w=PreviewWorkspace()
    meta=w.load_map(fixture(),"Próba.MAP")
    app=create_app(w)
    auth={"X-GeoStudio-Token":app.state.api_token}
    req={"documentToken":meta["documentToken"],"revision":meta["revision"]}
    with TestClient(app) as c:
        assert c.post("/api/settlement/excel/prepare",json=req).status_code==403
        detail=c.get("/api/object/f0",headers=auth).json()
        assert detail["parcelSettlement"]["rows"][0]["a1"]=="1a"
        cached=w._settlement_cache[1]
        c.get("/api/object/f1",headers=auth)
        assert w._settlement_cache[1] is cached
        assert "parcelSettlement" not in c.get("/api/object/f2",headers=auth).json()
        r=c.post("/api/settlement/excel/prepare",headers=auth,json=req)
        assert r.status_code==200,r.text
        report=r.json()
        assert report["filename"]=="Próba_rozliczenie.xlsx"
        params={**req,"ticket":report["ticket"]}
        d=c.get("/api/settlement/excel/download",headers=auth,params=params)
        assert d.status_code==200 and d.content[:2]==b"PK"
        picker=p.NativeMapPicker(w,settings=tmp_path/"prefs.json")
        dest=tmp_path/report["filename"]
        monkeypatch.setattr(p,"run_dialog",lambda *a,**kw: "")
        assert picker.save_generated_export(report["ticket"])=={"cancelled":True}
        assert not dest.exists()
        monkeypatch.setattr(p,"run_dialog",lambda *a,**kw:str(dest))
        assert not picker.save_generated_export(report["ticket"])["cancelled"]
        assert dest.read_bytes()==d.content
        assert w.export_copy(req["documentToken"])[1]==fixture()
        assert not w.editing_status()["dirty"]
        report=c.post("/api/settlement/excel/prepare",headers=auth,json=req).json()
        params["ticket"]=report["ticket"]
        w.edit_fields("f2",{"A1":"2a"},document_token=req["documentToken"],revision=req["revision"])
        assert c.get("/api/settlement/excel/download",headers=auth,params=params).status_code==409
        with pytest.raises(RuntimeError):
            w.generated_export(report["ticket"])
        detail=c.get("/api/object/f0",headers=auth).json()
        assert detail["parcelSettlement"]["rows"][0]["a1"]=="2a"
        assert w._settlement_cache[1] is not cached


def test_invalid_geometries_retained_and_reported():
    raw=(MapBuilder().object("5216","P",{},square(0,0))
         .object("5310","VALID",{},square(1,1,2))
         .object("5310","INVALID",{"A1":"1b"},[(0,0),(1,0),(2,0)]).build())
    index=SettlementIndex(GeoMap(raw))
    r=index.parcel_report("f0")
    assert r["invalidDivisions"]==1 and r["rows"][0]["areaM2"]==4
    data,report=generate_xlsx(index,"invalid.MAP")
    assert report["invalidDivisions"]==1
    wb=load_workbook(BytesIO(data))
    ws=wb["Wydzielenia"]
    assert ws["A6"].value=="1b" and ws["B6"].value is None
    assert ws["C6"].value is None and ws["D6"].value is None and ws["E6"].value is None
    assert report["warnedDivisions"]>=1
    wb.close()


def test_settlement_ui_markup_and_safe_rendering():
    static=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(static/"index.html").read_text("utf-8")
    js=(static/"map.js").read_text("utf-8")
    assert 'id="tool-excel-export"' in html
    assert 'link("tool-excel-export",openExcelDialog)' in js
    assert html.index('id="inspector-summary-ha"') < html.index('id="inspector-parcel-settlement"') < html.index('id="inspector-fields"')
    assert "updateParcelSettlement(detail);" in js
    assert 'label.textContent=entry.a1||"(brak A1)"' in js
    assert "/api/settlement/excel/prepare" in js and "/api/settlement/excel/download" in js


def test_inspector_rendering_clears_on_selection_and_warns():
    import shutil
    import subprocess
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    js=Path(__file__).resolve().parents[1]/"geostudio/web_app/static/map.js"
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  const settlementHaFormat="),
                      text.indexOf("  function updateInspector() {"));
function element(){
 return {hidden:false,textContent:"",title:"",children:[],
   append(...items){this.children.push(...items);},
   replaceChildren(){this.children=[];}};
}
const nodes=new Map();
const $=id=>{if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
const render=new Function("$","document","display",part+";return updateParcelSettlement;")(
  $,{createElement:()=>element()},String);
const section=$("inspector-parcel-settlement"),rows=$("inspector-parcel-rows");
render({code:"5216",parcelSettlement:{parcel:"101",count:2,totalIntersectionM2:1.25,
  differenceM2:98.75,rows:[{a1:"1a",areaM2:1,id:"f1",uid:"UID1"},
                          {a1:"",areaM2:.25,id:"f2",warnings:"Brak A1"}]}});
assert.equal(section.hidden,false);
assert.equal($("inspector-parcel-heading").textContent,"Wydzielenia na działce 101 (2)");
assert.equal(rows.children.length,2);
assert.equal(rows.children[0].children[0].textContent,"1a");
assert.equal(rows.children[1].children[0].textContent,"(brak A1)");
assert.equal(rows.children[0].children[1].textContent,"0,0001 ha");
assert.equal(rows.children[1].children[1].textContent,"0,0000 ha");
assert.equal($("inspector-parcel-total").textContent,"Suma: 0,0001 ha");
assert.equal($("inspector-parcel-warning").hidden,false);
render({code:"5216",parcelSettlement:{parcel:"102",count:2,totalIntersectionM2:12445.6789,
  differenceM2:5,rows:[{a1:"2a",areaM2:12345.6789},{a1:"2b",areaM2:100}]}});
assert.equal(rows.children[0].children[1].textContent,"1,2346 ha");
assert.equal(rows.children[1].children[1].textContent,"0,0100 ha");
assert.equal($("inspector-parcel-total").textContent,"Suma: 1,2446 ha");
assert.equal($("inspector-parcel-warning").hidden,true);
render({code:"5216",parcelSettlement:{error:"Niepoprawna geometria"}});
assert.equal(rows.children.length,0);
assert.equal($("inspector-parcel-warning").textContent,"Niepoprawna geometria");
render({code:"5310"});
assert.equal(section.hidden,true);
assert.equal(rows.children.length,0);
render(null);
assert.equal(section.hidden,true);
"""
    result=subprocess.run([node,"-e",script,str(js)],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
