"""Synthetic fixtures only: ewidencja, geometry, allocation and local API."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
import json

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app
from geostudio.web_app.settlement import SettlementIndex
from geostudio.web_app.reconciliation import inventory, reconcile, allocate, options
from geostudio.web_app.reconciliation_excel import generate_reconciled, MAIN

SCOPE="123456_2.0001"
HEAD=["Numer działki","Identyfikator dz.","J. rej.","Pow. działki","Klasoużytek","Pow.\nklasouż.","Właściciel"]


def xlsx(rows,headers=HEAD):
    wb=Workbook()
    ws=wb.active
    ws.append(["Ewidencja testowa"])
    ws.append(headers)
    for row in rows:
        ws.append(row)
        # Input inventory contains literal cadastral attributes. In particular
        # an owner starting with '=' must be stored as text, not an Excel
        # formula without a cached value (data_only=True would read None).
        for cell in ws[ws.max_row]:
            if isinstance(cell.value,str):
                cell.data_type="s"
    out=BytesIO()
    wb.save(out)
    wb.close()
    return out.getvalue()


def rectangle(x,y,w,h):
    return [(x,y),(x+w,y),(x+w,y+h),(x,y+h)]


def map_bytes():
    b=MapBuilder()
    for i in range(1,7):
        a6="#POLE=1.0000;#UZ=1;RIV=1.0000;"
        b.object("5216",f"P{i}",{"A2":str(i),"A3":SCOPE,"A6":a6},
                 rectangle((i-1)*100,0,100,100))
    b.object("5310","D1",{"A1":"1a"},rectangle(0,0,30,100))
    b.object("5310","D2",{"A1":"1a"},rectangle(30,0,20,100))
    b.object("5310","D3",{"A1":"1b"},rectangle(50,0,40,100))
    b.object("5310","NEW",{"A1":"2a"},rectangle(200,0,40,100))
    b.object("5310","UNKNOWN",{"A1":"3a"},rectangle(300,0,50,100))
    b.object("5310","TINY",{"A1":"4a"},rectangle(500,0,.2,10))
    return b.build()


def source(include_outside=True):
    rows=[
        ["1",SCOPE+".1",SCOPE+".G10",10000,"Ls-LsIV\nLs-LsVI\nR-RIV","5000\n3500\n1500","=1+1"],
        ["2",SCOPE+".2",SCOPE+".G11",10000,"Ls-LsIV\nR-RIV","1200\n8800","Synthetic"],
        ["3",SCOPE+".3",SCOPE+".G12",10000,"R-RIV",10000,"Synthetic"],
        ["5",SCOPE+".5",SCOPE+".G13",10000,"R-RIV",10000,"Synthetic"],
        ["6",SCOPE+".6",SCOPE+".G14",10000,"R-RIV",10000,"Synthetic"],
    ]
    if include_outside:
        rows.append(["7",SCOPE+".7",SCOPE+".G15",10000,"Ls-LsIV",500,"Synthetic"])
    return xlsx(rows)


def run(raw=None,workbook=None,settings=None):
    doc=GeoMap(raw or map_bytes())
    return reconcile(doc,SettlementIndex(doc),inventory(workbook or source(),"m2"),
                     settings or {},"Excel")


def test_import_multiline_continuation_repeated_rows_and_units():
    raw=xlsx([
        ["1",SCOPE+".1",SCOPE+".G9",10000,"Ls-LsIV",1200,"A"],
        [None,None,None,None,"Ls-LsVI",300,None],
        ["1",SCOPE+".1",SCOPE+".G9",10000,"R-RIV",8500,"B"],
        ["1",SCOPE+".1",SCOPE+".G9",10000,"Ls-LsIV",1200,"B"],
        ["2",SCOPE+".2",SCOPE+".G10",9000,"R-RV",9000,None],
    ])
    e=inventory(raw,"m2")
    assert e[(SCOPE,"1")]["ls"]==1500
    assert e[(SCOPE,"1")]["register"]=="9"
    assert not e[(SCOPE,"1")]["issue"]
    assert e[(SCOPE,"2")]["ls"]==0
    raw=xlsx([["12/3",1.25,0.0501,"10"]],["Numer działki","Pow. działki","pow ls","J. rej."])
    with pytest.raises(ValueError):
        inventory(raw,"ha")
    with pytest.raises(ValueError):
        inventory(b"not an xlsx","m2")
    with pytest.raises(ValueError):
        inventory(raw,"unknown")
    with pytest.raises(ValueError):
        options({"minimum":True})
    with pytest.raises(ValueError):
        options({"force":1})


def test_relevant_union_missing_data_and_geometry():
    report=run()
    rows={r["number"]:r for r in report["rows"]}
    assert set(rows)=={"1","2","3","4","6","7"}
    r=rows["1"]
    assert r["geoM2"]==9000 and r["lsM2"]==8500 and r["settledM2"]==8500
    assert r["status"]=="gain" and r["canExport"]
    assert [(p["a1"],p["settledM2"]) for p in r["parts"]]==[("1a",4722),("1b",3778)]
    assert rows["2"]["status"]=="missing" and rows["2"]["settledM2"]==0
    assert rows["2"]["lsM2"]>0 and rows["2"]["geoM2"]==0
    assert rows["2"]["fids"] and not rows["2"]["parts"]
    assert rows["3"]["status"]=="new" and rows["3"]["settledM2"]==4000
    assert rows["4"]["status"]=="unknown" and rows["4"]["lsM2"] is None
    assert rows["4"]["settledM2"] is None and not rows["4"]["canExport"]
    assert rows["6"]["status"]=="tiny" and rows["6"]["settledM2"]==0
    assert rows["7"]["status"]=="outside" and rows["7"]["geoM2"] is None
    assert report["summary"]["review"]==2
    assert report["summary"]["settledM2"]==12500
    fallback=run(settings={"fallback":True})
    r=next(r for r in fallback["rows"] if r["number"]=="4")
    assert r["source"]=="A6" and r["status"]=="new"
    assert r["lsM2"]==0 and r["settledM2"]==5000 and not r["canExport"]


def test_allocation_small_parts_threshold_and_overlap():
    assert allocate([1,1,1],10)==[4,3,3]
    assert sum(allocate([5000,4000,23],8501))==8501
    raw=(MapBuilder().object("5216","P",{"A2":"1","A3":SCOPE},rectangle(0,0,100,100))
         .object("5310","S1",{"A1":"1a"},rectangle(0,0,30,100))
         .object("5310","S2",{"A1":"1b"},rectangle(30,0,0.2,100)).build())
    wb=xlsx([["1",SCOPE+".1","1",10000,"Ls-LsIV",3000,None]])
    r=run(raw,wb)["rows"][0]
    assert r["settledM2"]==3000
    assert [p["settledM2"] for p in r["parts"]]==[3000,0]
    assert r["parts"][1]["removedM2"]==20
    # Excess over 0.1 ha stays geometric unless proportional mode selected.
    raw=(MapBuilder().object("5216","P",{"A2":"1","A3":SCOPE},rectangle(0,0,100,100))
         .object("5310","S",{"A1":"1a"},rectangle(0,0,60,100)).build())
    assert run(raw,wb)["rows"][0]["settledM2"]==6000
    assert run(raw,wb,{"force":True})["rows"][0]["settledM2"]==3000
    overlap=(MapBuilder().object("5216","P",{"A2":"1","A3":SCOPE},rectangle(0,0,100,100))
         .object("5310","S1",{"A1":"1a"},rectangle(0,0,30,100))
         .object("5310","S2",{"A1":"1b"},rectangle(29,0,30,100)).build())
    r=run(overlap,wb)["rows"][0]
    assert r["status"]=="review" and r["settledM2"] is None
    assert any("Nakładające" in w for w in r["warnings"])


def test_full_ids_and_wrong_scope_not_matched():
    scope2="123456_2.0002"
    raw=(MapBuilder().object("5216","P1",{"A2":"1","A3":SCOPE},rectangle(0,0,100,100))
         .object("5216","P2",{"A2":"1","A3":scope2},rectangle(100,0,100,100))
         .object("5310","S1",{"A1":"1a"},rectangle(0,0,10,100))
         .object("5310","S2",{"A1":"1b"},rectangle(100,0,20,100)).build())
    wb=xlsx([["1",SCOPE+".1","1",10000,"Ls-LsIV",1000,None],
             ["1","123456_2.0003.1","1",10000,"Ls-LsIV",1000,None]])
    rows=run(raw,wb)["rows"]
    assert len(rows)==3
    assert [(r["scope"],r["status"],r["lsM2"]) for r in rows]==[
        (SCOPE,"ok",1000),(scope2,"unknown",None),("123456_2.0003","outside",1000)]


def test_workbook_forestly_layout_and_partial_exclusions():
    raw=generate_reconciled(run())
    wb=load_workbook(BytesIO(raw))
    assert wb.sheetnames==["Tabela_Glowna","Nieotaksowane","Ponizej 0,004 ha","PRZYBYLO","UBYLO","Do_sprawdzenia"]
    main=wb["Tabela_Glowna"]
    assert [c.value for c in main[1]]==MAIN
    assert main["F2"].value==.4722 and main["F3"].value==.3778
    assert main["F2"].number_format=="0.0000"
    assert main["K2"].data_type=="s" and main["K2"].value=="=1+1"
    assert {main.cell(i,3).value for i in range(2,main.max_row+1)}=={"1","3"}
    assert wb["Nieotaksowane"]["B2"].value=="2"
    assert wb["PRZYBYLO"]["B3"].value=="3"
    assert wb["UBYLO"]["B3"].value=="2"
    assert {wb["Do_sprawdzenia"].cell(i,2).value for i in range(3,5)}=={"4","7"}
    assert not any(ws.tables for ws in wb)
    wb.close()
    with ZipFile(BytesIO(raw)) as z:
        assert z.testzip() is None
        assert not any(n.startswith("xl/tables/") for n in z.namelist())


def test_uncached_owner_formula_is_not_executed():
    wb=Workbook()
    ws=wb.active
    ws.append(HEAD)
    ws.append(["1",SCOPE+".1","1",10000,"LsIV",1000,"=1+1"])
    assert ws["G2"].data_type=="f"
    out=BytesIO()
    wb.save(out)
    wb.close()
    entries=inventory(out.getvalue(),"m2")
    assert entries[(SCOPE,"1")]["owner"]==""
    assert entries[(SCOPE,"1")]["ls"]==1000


def test_api_auth_partial_export_and_revision(tmp_path,monkeypatch):
    from geostudio.web_app import native_picker as p
    w=PreviewWorkspace()
    raw=map_bytes()
    meta=w.load_map(raw,"Test.MAP")
    app=create_app(w)
    auth={"X-GeoStudio-Token":app.state.api_token}
    req={"documentToken":meta["documentToken"],"revision":meta["revision"]}
    query={**req,"source":"Excel","unit":"m2","settings":json.dumps({"fallback":True})}
    with TestClient(app) as c:
        url="/api/settlement/reconcile"
        assert c.post(url,params=query,content=source()).status_code==403
        response=c.post(url,headers=auth,params=query,content=source())
        assert response.status_code==200,response.text
        report=response.json()
        assert "owner" not in report["rows"][0]
        params={**req,"reportId":report["reportId"],"partial":False}
        prepare="/api/settlement/reconciled/prepare"
        assert c.post(prepare,headers=auth,json=params).status_code==400
        params["partial"]=True
        ready=c.post(prepare,headers=auth,json=params)
        assert ready.status_code==200,ready.text
        data=ready.json()
        assert data["partial"] and data["filename"].endswith("_Rozliczone_czesciowe.xlsx")
        down=c.get("/api/settlement/excel/download",headers=auth,params={**req,"ticket":data["ticket"]})
        assert down.status_code==200
        dest=tmp_path/data["filename"]
        monkeypatch.setattr(p,"run_dialog",lambda *a,**kw:str(dest))
        picker=p.NativeMapPicker(w,settings=tmp_path/"prefs.json")
        assert not picker.save_generated_export(data["ticket"])["cancelled"]
        assert dest.read_bytes()==down.content
        assert w.export_copy(req["documentToken"])[1]==raw
        assert not w.editing_status()["dirty"]
        w.edit_fields("f6",{"A1":"5a"},document_token=req["documentToken"],revision=req["revision"])
        assert c.post(prepare,headers=auth,json=params).status_code==409
        newer={**req,"revision":w.editing_status()["revision"],"source":"loaded",
               "unit":"m2","settings":json.dumps(report["settings"])}
        refreshed=c.post(url,headers=auth,params=newer)
        assert refreshed.status_code==200,refreshed.text
        latest=refreshed.json()
        assert latest["revision"]==newer["revision"]
        assert latest["settings"]==report["settings"]
        assert latest["reportId"]!=report["reportId"]
        assert latest["inventoryCount"]==report["inventoryCount"]
        assert all("owner" not in row for row in latest["rows"])


def test_ui_revision_filter_and_safe_markup():
    import shutil
    import subprocess
    static=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(static/"index.html").read_text("utf-8")
    js=(static/"map.js").read_text("utf-8")
    for elem in ("tool-reconciliation","reconciliation-dialog","recon-file","recon-rows",
                 "recon-overlay","recon-save","inspector-reconciliation","recon-missing-shortcut",
                 "recon-map-legend","recon-map-legend-filter","recon-map-legend-items",
                 "recon-inventory-card","recon-inventory-title","recon-inventory-pending","recon-file-pick"):
        assert f'id="{elem}"' in html
    assert 'link("tool-reconciliation",openReconciliation)' in js
    assert 'link("recon-missing-shortcut",showReconMissing5310)' in js
    assert "drawReconciliation(features);" in js
    assert "updateReconciliationInspector(detail);" in js
    assert 'value="differences"' not in html
    assert 'link("recon-file-pick"' in js
    assert 'Nie wkreślona' in js
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  // Revision-bound forest reconciliation."),
                      text.indexOf("  // One click prepares and saves"));
const nodes=new Map();
const $=id=>{if(!nodes.has(id))nodes.set(id,{value:"",hidden:false,checked:false});return nodes.get(id);};
const state={edit:{documentToken:"doc",revision:4},
  reconciliation:{documentToken:"doc",revision:4,rows:[
    {number:"1",scope:"S",status:"gain",differenceM2:150,lsM2:1000,settledM2:1000,canExport:true},
    {number:"2",scope:"S",status:"unknown",differenceM2:null,canExport:false},
    {number:"3",scope:"S",status:"tiny",differenceM2:2,canExport:true},
    {number:"4",scope:"S",status:"loss",differenceM2:-120,lsM2:1000,settledM2:880,canExport:true},
    {number:"5",scope:"S",status:"new",differenceM2:600,lsM2:0,settledM2:600,canExport:true},
    {number:"6",scope:"S",status:"missing",differenceM2:-400,canExport:true,lsM2:400,settledM2:0,geoM2:0,fids:["f6"],parts:[]},
    {number:"7",scope:"S",status:"ok",differenceM2:3,lsM2:1000,settledM2:1001,canExport:true},
    {number:"8",scope:"S",status:"outside",differenceM2:null,canExport:false},
    {number:"9",scope:"S",status:"review",differenceM2:200,lsM2:1000,settledM2:1200,canExport:false}]},
  reconByFid:new Map([["f1",{}]]),reconOverlay:true,reconPage:1};
const ui=new Function("$","state","requestDraw",part+";return {reconCurrent,reconFiltered,invalidateReconciliation,reconHa,reconMissingStats};")($,state,()=>{});
$("recon-filter").value="all";
assert.deepEqual(ui.reconFiltered().map(r=>r.number),["1","2","4","5","6","7","8","9"]);
$("recon-filter").value="plus";
assert.deepEqual(ui.reconFiltered().map(r=>r.number),["5","7"]);
$("recon-search").value="5";
assert.deepEqual(ui.reconFiltered().map(r=>r.number),["5"]);
$("recon-search").value="";
$("recon-filter").value="minus";
assert.deepEqual(ui.reconFiltered().map(r=>r.number),["4","6"]);
$("recon-filter").value="ok";
assert.deepEqual(ui.reconFiltered().map(r=>r.number),["1"]);
$("recon-filter").value="new";
assert.deepEqual(ui.reconFiltered().map(r=>r.number),["5"]);
$("recon-filter").value="missing";
assert.deepEqual(ui.reconFiltered().map(r=>r.number),["6"]);
$("recon-filter").value="tiny";
assert.deepEqual(ui.reconFiltered().map(r=>r.number),["3"]);
$("recon-filter").value="review";
assert.deepEqual(ui.reconFiltered().map(r=>r.number),["2","8","9"]);
// Missing 5310 is a geometric check, not an export status or a
// rounded area. Include valid mapped review rows, never unknown,
// outside-map, invalid geometry or tiny positive intersections.
const missing=state.reconciliation.rows[5];
const variants=[
  {...missing,number:"10",status:"review",canExport:false,lsM2:200},
  {...missing,number:"11",status:"loss",geoM2:.01,parts:[{}]},
  {...missing,number:"12",status:"outside",geoM2:null,fids:[]},
  {...missing,number:"13",status:"unknown",lsM2:null},
  {...missing,number:"14",status:"review",geoM2:null},
  {...missing,number:"15",lsM2:0}
];
state.reconciliation.rows.push(...variants);
$("recon-filter").value="missing";
assert.deepEqual(ui.reconFiltered().map(r=>r.number),["6","10"]);
assert.deepEqual(ui.reconMissingStats(state.reconciliation.rows),{count:2,areaM2:600,review:1});
$("recon-search").value="10";
assert.deepEqual(ui.reconFiltered().map(r=>r.number),["10"]);
$("recon-search").value="";
assert.equal(ui.reconHa(12345),"1,2345");
state.edit.revision=5;
assert.equal(ui.reconCurrent(),false);
assert.deepEqual(ui.reconFiltered(),[]);
ui.invalidateReconciliation("Mapa zmieniona.");
assert.equal(state.reconciliation,null);
assert.equal(state.reconByFid.size,0);
assert.equal(state.reconOverlay,false);
assert.equal($("recon-save").disabled,true);
"""
    result=subprocess.run([node,"-e",script,str(static/"map.js")],
                          capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr


def test_legacy_xls_inventory_square_metres():
    import xlwt
    from io import BytesIO
    book=xlwt.Workbook()
    sheet=book.add_sheet("Ewidencja")
    for i,row in enumerate([["Numer działki","Pow. działki","pow ls","J. rej."],["431",980,700,"1"]]):
        for j,value in enumerate(row):
            sheet.write(i,j,value)
    buf=BytesIO()
    book.save(buf)
    rec=inventory(buf.getvalue(),"m2")[("","431")]
    assert rec["field"]==980 and rec["ls"]==700


def test_control_legend_matches_filter_and_visibility():
    import shutil
    import subprocess
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    js=Path(__file__).resolve().parents[1]/"geostudio/web_app/static/map.js"
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  // Revision-bound forest reconciliation."),
                      text.indexOf("  // One click prepares and saves"));
const nodes=new Map();
const element=()=>({value:"",hidden:false,checked:false,style:{},children:[],
 append(...a){this.children.push(...a);},replaceChildren(){this.children=[];}});
const $=id=>{if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
const row=(status,i,extra={})=>({status,number:String(i),scope:"S",canExport:true,
 fids:["f"+i],differenceM2:["gain","new"].includes(status)?100:-100,
 lsM2:status==="new"?0:1000,settledM2:status==="new"?100:status==="gain"?1100:900,...extra});
const rows=[row("gain",1),row("new",2),row("loss",3),row("missing",4,{lsM2:100,settledM2:0,geoM2:0,parts:[]}),
 row("review",5,{canExport:false}),row("outside",6,{canExport:false,fids:[]})];
const state={edit:{documentToken:"doc",revision:1},reconciliation:{documentToken:"doc",revision:1,rows},
 reconOverlay:true,reconByFid:new Map()};
const ui=new Function("$","state","document","requestDraw",
 part+";return {reconLegendItems,renderReconMapLegend,invalidateReconciliation};")(
 $,state,{createElement:element},()=>{});
const panel=$("recon-map-legend"),list=$("recon-map-legend-items");
$("recon-filter").value="plus";ui.renderReconMapLegend();
assert.equal(panel.hidden,false);
assert.equal(list.children.length,1);
assert.equal(list.children[0].children[0].style.backgroundColor,"#249f55");
$("recon-filter").value="minus";ui.renderReconMapLegend();
assert.deepEqual(list.children.map(x=>x.children[0].style.backgroundColor),["#d94848","#d4a20d"]);
$("recon-filter").value="review";ui.renderReconMapLegend();
assert.equal(list.children.length,1);
assert.equal(list.children[0].children[0].style.backgroundColor,"#9c5ed5");
$("recon-filter").value="outside";ui.renderReconMapLegend();
assert.match(list.children[0].textContent,/Brak działek/);
state.reconOverlay=false;ui.renderReconMapLegend();assert.equal(panel.hidden,true);
state.reconOverlay=true;ui.renderReconMapLegend();assert.equal(panel.hidden,false);
state.edit.revision=2;ui.renderReconMapLegend();assert.equal(panel.hidden,true);
state.edit.revision=1;ui.renderReconMapLegend();ui.invalidateReconciliation("Zmieniono mapę.");
assert.equal(panel.hidden,true);
"""
    result=subprocess.run([node,"-e",script,str(js)],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr


def test_reconciliation_inventory_state_and_inspector_delta():
    import shutil
    import subprocess
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    js=Path(__file__).resolve().parents[1]/"geostudio/web_app/static/map.js"
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  // Revision-bound forest reconciliation."),
                      text.indexOf("  // One click prepares and saves"));
const nodes=new Map();
const element=()=>({hidden:false,value:"",textContent:"",dataset:{},files:[],style:{},children:[],
 append(...a){this.children.push(...a);},replaceChildren(){this.children=[];}});
const $=id=>{if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
const row={source:"Excel",fieldM2:980,lsM2:700,geoM2:800,differenceM2:100,
 settledM2:700,status:"gain",warnings:[],canExport:true,fids:["f0"]};
const state={edit:{documentToken:"doc",revision:1},reconciliation:{documentToken:"doc",revision:1},
 reconByFid:new Map([["f0",row]]),inventoryName:"",inventoryCount:0};
const ui=new Function("$","state","document","display",
 part+";return {reconSourceUI,updateReconciliationInspector,reconLegendItems};")(
 $,state,{createElement:element},String);
ui.reconSourceUI();
assert.equal($("recon-inventory-title").textContent,"Nie wczytano ewidencji");
assert.equal($("recon-inventory-pending").hidden,true);
$("recon-file").files=[{name:"Nowy.xls"}];ui.reconSourceUI();
assert.equal($("recon-inventory-card").dataset.loaded,"false");
assert.match($("recon-inventory-pending").textContent,/Nowy.xls/);
state.inventoryName="Marianow.xlsx";state.inventoryCount=1025;
$("recon-file").files=[];ui.reconSourceUI();
assert.equal($("recon-inventory-title").textContent,"Ewidencja wczytana");
assert.match($("recon-inventory-note").textContent,/Marianow.xlsx.*1025/);
assert.equal($("recon-inventory-pending").hidden,true);
$("recon-file").files=[{name:"Nowy.xls"}];ui.reconSourceUI();
assert.match($("recon-inventory-note").textContent,/Marianow.xlsx/);
assert.equal($("recon-inventory-pending").hidden,false);
const select={code:"5216",id:"f0"},list=$("inspector-reconciliation-rows");
ui.updateReconciliationInspector(select);
assert.equal(list.children[0].children[1].textContent,"0,0980 ha");
assert.equal(list.children[3].dataset.sign,"zero");
assert.equal(list.children[3].children[1].textContent,"0,0000 ha");
assert.equal(list.children[5].children[1].textContent,"+0,0100 ha");
row.settledM2=800;ui.updateReconciliationInspector(select);
assert.equal(list.children[3].dataset.sign,"plus");
assert.equal(list.children[3].children[1].textContent,"+0,0100 ha");
row.settledM2=600;ui.updateReconciliationInspector(select);
assert.equal(list.children[3].dataset.sign,"minus");
assert.equal(list.children[3].children[1].textContent,"-0,0100 ha");
row.differenceM2=null;row.status="unknown";row.canExport=false;ui.updateReconciliationInspector(select);
assert.equal(list.children[3].dataset.sign,"unknown");
assert.equal(list.children[3].children[1].textContent,"—");
assert.equal(list.children[3].children[2].textContent,"Brak ewidencji");
assert.deepEqual(ui.reconLegendItems([row]),[{color:"#9c5ed5",label:"Brak ewidencji"}]);
ui.updateReconciliationInspector(null);assert.equal($("inspector-reconciliation").hidden,true);
"""
    result=subprocess.run([node,"-e",script,str(js)],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr



def test_reconciliation_auto_refresh_keeps_filter_and_rejects_stale_results():
    import shutil
    import subprocess
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    js=Path(__file__).resolve().parents[1]/"geostudio/web_app/static/map.js"
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  // Revision-bound forest reconciliation."),
                      text.indexOf("  // One click prepares and saves"));
const nodes=new Map();
const $=id=>{if(!nodes.has(id))nodes.set(id,{value:"",hidden:false,checked:false,textContent:"",disabled:false});return nodes.get(id);};
const missing=(id,number)=>({fids:[id],number,scope:"S",status:"missing",canExport:true,
 lsM2:100,settledM2:0,geoM2:0,parts:[],differenceM2:-100});
const rows=[missing("f1","1"),missing("f2","2")];
const config={documentToken:"doc",settings:{minimum:10,small:40,tolerance:10,excess:1000,force:true}};
const geom=[[[0,0],[10,0],[10,10],[0,0]]],otherGeom=[[[20,0],[30,0],[30,10],[20,0]]];
const feature=(id,geometry,bbox)=>({id,code:"5216",closed:true,geometry,bbox});
const state={edit:{documentToken:"doc",revision:1},reconciliation:{documentToken:"doc",revision:1,rows},
 reconAutoConfig:config,reconAutoTimer:null,reconAutoRunning:null,reconAutoError:null,
 reconByFid:new Map(rows.map(r=>[r.fids[0],r])),reconOverlay:true,reconBusy:false,editBusy:false,
 reconViewportToken:"doc",reconViewportRevision:1,
 reconPainted:[],reconStalePaint:[],features:[feature("f1",geom,[0,0,10,10]),feature("f2",otherGeom,[20,0,30,10])]};
const timers=new Map();let seq=0,renders=0,painted=[];
const pending=[];
const api=(url,options)=>new Promise((resolve,reject)=>pending.push({url,options,resolve,reject}));
const ctx={save(){},restore(){},fill(){},stroke(){}};
const ui=new Function("$","state","api","editRequestBody","setTimeout","clearTimeout","requestDraw","ctx","addPath","boundsFromViewport","isInView","renderSpy",
 part+`;renderReconciliation=()=>renderSpy();updateReconciliationInspector=()=>{};
 return {markReconForRefresh,scheduleReconAuto,runReconAuto,reconCurrent,reconFiltered,invalidateReconciliation,drawReconciliation};`)(
 $,state,api,()=>({...state.edit}),fn=>{timers.set(++seq,fn);return seq;},id=>timers.delete(id),
 ()=>{},ctx,g=>painted.push(g),()=>[-100,-100,100,100],()=>true,()=>renders++);
const takeTimer=()=>{timers.clear();state.reconAutoTimer=null;};
const report=(revision,rows)=>({documentToken:"doc",revision,rows,inventoryName:"Test.xlsx",inventoryCount:2});
(async()=>{
 $("recon-filter").value="missing";$("recon-search").value="";
 ui.markReconForRefresh();state.edit.revision=2;
 assert.equal(ui.reconCurrent(),false);
 assert.equal(state.reconStalePaint.length,2);
 assert.equal($("recon-save").disabled,true);
 assert.equal($("recon-map-legend").hidden,false);
 assert.equal($("recon-map-legend-refresh").hidden,false);
 geom[0][0][0]=999;
 ui.drawReconciliation([feature("f1",[[[999,999]]],[999,999,999,999])]);
 assert.equal(painted.length,2);
 assert.equal(painted[0][0][0][0],0);
 ui.scheduleReconAuto();ui.scheduleReconAuto();
 assert.equal(timers.size,1);
 takeTimer();state.editBusy=true;await ui.runReconAuto();
 assert.equal(pending.length,0);assert.equal(timers.size,1);
 takeTimer();state.editBusy=false;
 const first=ui.runReconAuto();
 assert.equal(state.editBusy,false);
 const q=new URL(pending[0].url,"http://local").searchParams;
 assert.equal(q.get("source"),"loaded");assert.equal(q.get("revision"),"2");
 assert.deepEqual(JSON.parse(q.get("settings")),config.settings);
 assert.equal(pending[0].options.body.byteLength,0);
 ui.markReconForRefresh();state.edit.revision=3;
 pending[0].resolve(report(2,[]));await first;
 assert.equal(state.reconciliation.revision,1);
 assert.equal(state.reconStalePaint.length,2);assert.equal(timers.size,1);
 takeTimer();
 const second=ui.runReconAuto();
 const remaining=missing("f99","2");
 pending[1].resolve(report(3,[remaining]));await second;
 assert.equal(ui.reconCurrent(),true);
 assert.equal(state.reconciliation.revision,3);
 assert.deepEqual(ui.reconFiltered().map(r=>r.number),["2"]);
 assert.equal(state.reconOverlay,true);assert.equal($("recon-overlay").checked,true);
 assert.equal($("recon-filter").value,"missing");assert.equal($("recon-search").value,"");
 assert.equal(state.reconByFid.has("f1"),false);assert.equal(state.reconByFid.get("f99"),remaining);
 assert.equal(state.reconStalePaint.length,2);assert.equal(renders,1);assert.equal(timers.size,0);
 // A report may arrive before the viewport. Never use reused fIDs from
 // the old viewport; hold verified geometry until the new viewport arrives.
 painted=[];ui.drawReconciliation([]);assert.equal(painted.length,2);
 const currentGeometry=[[[40,0],[50,0],[50,10],[40,0]]];
 state.features=[feature("f99",currentGeometry,[40,0,50,10])];
 state.reconViewportRevision=3;
 state.visibleLayers=new Set(); // ordinary 5216 layer is hidden
 painted=[];ui.drawReconciliation([]);
 assert.deepEqual(painted,[currentGeometry]);
 assert.equal(state.reconStalePaint.length,0);
 ui.markReconForRefresh();state.edit.revision=4;
 const third=ui.runReconAuto();pending[2].reject(Error("test"));await third;
 assert.equal(state.reconAutoError,4);assert.equal(timers.size,0);
 assert.equal(state.reconOverlay,true);assert.match($("recon-status").textContent,/Nie udało się/);
 ui.markReconForRefresh();state.edit.revision=5;
 const fourth=ui.runReconAuto();
 ui.invalidateReconciliation("Nowa mapa");state.edit={documentToken:"other",revision:1};
 pending[3].resolve(report(5,[]));await fourth;
 assert.equal(state.reconciliation,null);assert.equal(state.reconAutoConfig,null);
 assert.equal(state.reconOverlay,false);assert.equal(state.reconStalePaint.length,0);
 assert.equal(timers.size,0);assert.equal($("recon-map-legend").hidden,true);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    result=subprocess.run([node,"-e",script,str(js)],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr



def test_sidebar_reconciliation_shared_filter_without_modal():
    import shutil
    import subprocess
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    js=Path(__file__).resolve().parents[1]/"geostudio/web_app/static/map.js"
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  // Revision-bound forest reconciliation."),
                      text.indexOf("  // One click prepares and saves"));
const nodes=new Map();
const element=()=>({hidden:false,value:"",textContent:"",checked:false,disabled:false,
 dataset:{},style:{},children:[],files:[],append(...a){this.children.push(...a);},
 replaceChildren(){this.children=[];},addEventListener(name,fn){this[name]=fn;}});
const $=id=>{if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
const missing={number:"1",scope:"S",status:"missing",canExport:true,
 lsM2:500,geoM2:0,settledM2:0,parts:[],warnings:[],fids:["f1"],bounds:[1,2,3,4]};
const gain={...missing,number:"2",status:"gain",lsM2:100,geoM2:300,settledM2:300,
 parts:[{}],fids:["f2"]};
const outside={...missing,number:"3",status:"outside",canExport:false,settledM2:null,
 fids:[],bounds:null};
const state={inspectorTab:"reconciliation",edit:{documentToken:"d",revision:1},
 reconciliation:{documentToken:"d",revision:1,rows:[missing,gain,outside]},
 inventoryName:"Test.xlsx",inventoryCount:3,reconByFid:new Map(),reconOverlay:true};
const ui=new Function("$","state","document","display","requestDraw",
 part+`;let focused=null;
 selectReconRow=row=>{state.reconSelected=row;};focusReconRow=()=>{focused=state.reconSelected;};
 renderReconciliation=()=>renderReconSidebar();
 return {renderReconSidebar,reconViewChanged,setReconOverlay,focused:()=>focused};`)(
 $,state,{createElement:element},String,()=>{});
$("recon-filter").value="missing";ui.renderReconSidebar();
assert.equal($("recon-side-results").hidden,false);
assert.equal($("recon-side-filter").value,"missing");
assert.match($("recon-side-source").textContent,/Test.xlsx.*3 działek/);
assert.equal($("recon-side-rows").children.length,1);
assert.equal($("recon-side-rows").children[0].children[2].textContent,"Bilans -0,0500 ha");
$("recon-side-rows").children[0].click();assert.equal(ui.focused(),missing);
$("recon-filter").value="plus";ui.reconViewChanged();
assert.equal($("recon-side-rows").children[0].children[0].children[0].textContent,"2");
assert.equal($("recon-side-rows").children[0].children[2].textContent,"Bilans +0,0200 ha");
ui.setReconOverlay(false);assert.equal($("recon-overlay").checked,false);
assert.equal($("recon-side-overlay").checked,false);
$("recon-filter").value="outside";ui.reconViewChanged();
assert.equal($("recon-side-rows").children[0].disabled,true);
state.edit.revision=2;ui.renderReconSidebar();
assert.equal($("recon-side-results").hidden,true);
assert.equal($("recon-side-save").disabled,true);
assert.equal($("recon-side-rows").children.length,0);
"""
    result=subprocess.run([node,"-e",script,str(js)],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr


def test_control_colors_refresh_viewport_and_do_not_mix_filters():
    import shutil
    import subprocess
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    js=Path(__file__).resolve().parents[1]/"geostudio/web_app/static/map.js"
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  // Revision-bound forest reconciliation."),
                      text.indexOf("  // One click prepares and saves"));
const nodes=new Map();
const $=id=>{if(!nodes.has(id))nodes.set(id,{value:"",hidden:false,checked:false,textContent:"",disabled:false});return nodes.get(id);};
const geometry=[[[0,0],[10,0],[10,10],[0,0]]];
const row={number:"1",scope:"S",status:"missing",canExport:true,lsM2:100,
 settledM2:0,geoM2:0,parts:[],fids:["f9"]};
const state={meta:{},edit:{documentToken:"doc",revision:2},reconciliation:{documentToken:"doc",revision:2,rows:[row]},
 reconAutoConfig:{documentToken:"doc"},reconByFid:new Map([["f9",row]]),reconOverlay:false,
 reconViewportToken:"doc",reconViewportRevision:1,reconViewportSync:null,
 localMapReady:true,reconStalePaint:[],features:[],visibleLayers:new Set()};
const pending=[],painted=[],ctx={save(){},restore(){},fill(){},stroke(){}};
const ui=new Function("$","state","refreshViewport","requestDraw","ctx","addPath","boundsFromViewport","isInView",
 part+`;renderReconciliation=()=>{};renderReconMapLegend=()=>{};renderReconSidebar=()=>{};
 return {setReconOverlay,syncReconViewport,reconViewChanged,drawReconciliation};`)(
 $,state,()=>new Promise(resolve=>pending.push(resolve)),()=>{},ctx,g=>painted.push(g),()=>[-100,-100,100,100],()=>true);
(async()=>{
 $("recon-filter").value="missing";
 ui.setReconOverlay(true);
 assert.equal(state.localMapReady,false);assert.equal(pending.length,1);
 ui.syncReconViewport();assert.equal(pending.length,1);
 ui.drawReconciliation([]);assert.equal(painted.length,0);
 state.reconStalePaint=[{geometry,bbox:[0,0,10,10],color:"yellow"}];
 ui.drawReconciliation([]);assert.equal(painted.length,1);
 $("recon-filter").value="plus";ui.reconViewChanged();
 assert.equal(state.reconStalePaint.length,0);
 assert.equal(pending.length,2);
 state.reconViewportRevision=2;
 state.features=[{id:"f9",code:"5216",closed:true,bbox:[0,0,10,10],geometry}];
 pending[0]();pending[1]();await Promise.resolve();await Promise.resolve();
 ui.drawReconciliation([]);assert.equal(painted.length,1);
 $("recon-filter").value="missing";ui.reconViewChanged();
 ui.drawReconciliation([]);assert.equal(painted.length,2);
 assert.equal(painted[1],geometry);
 state.exporting=true;ui.drawReconciliation([]);assert.equal(painted.length,2);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    result=subprocess.run([node,"-e",script,str(js)],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
