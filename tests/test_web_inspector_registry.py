"""Registry inspector: synthetic owners only, local/document-scoped data."""
from io import BytesIO
from pathlib import Path
import json

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.reconciliation import inventory, ownership, parcel_inventory
from geostudio.web_app.server import create_app

SCOPE="123456_2.0001"
HEAD=["Numer działki","Identyfikator dz.","J. rej.","Pow. działki",
      "Klasoużytek","Pow.\nklasouż.","Właściciel","Władający"]


def sheet(rows,headers=HEAD):
    wb=Workbook()
    ws=wb.active
    ws.append(["WYKAZ WŁAŚCICIELI I WŁADAJĄCYCH"])
    ws.append(headers)
    for row in rows:
        ws.append(row)
        for c in ws[ws.max_row]:
            if isinstance(c.value,str):
                c.data_type="s"
    out=BytesIO()
    wb.save(out)
    wb.close()
    return out.getvalue()


def square(x,y,s=100):
    return [(x,y),(x+s,y),(x+s,y+s),(x,y+s)]


def fixture_map(scope=SCOPE):
    return (MapBuilder()
        .object("5216","P1",{"A2":"1","A3":scope,"A6":"#POLE=1.0000;#UZ=2;LsIV=0.2000;RIV=0.8000;"},square(0,0))
        .object("5216","P2",{"A2":"2","A3":scope,"A6":"#POLE=1.0000;#UZ=1;RIV=1.0000;"},square(100,0))
        .object("5216","P3",{"A2":"3","A3":scope},square(200,0))
        .object("5310","D1",{"A1":"1a"},square(0,0,40)).build())


def fixture_registry():
    packed=("1/2 [własność] Osoba testowa A; Ulica testowa 1; 00-000 Miasto\n"
            "1/2 [własność] Osoba testowa B\n"
            "Osoba testowa C; Ulica testowa 2;\n00-000 Miasto")
    rows=[
        ["1",SCOPE+".1",SCOPE+".G10",10000,"Ls-LsIV\nR-RIV","2000\n8000",packed,
         "1/1 [Władanie] Podmiot testowy; Adres testowy"],
        ["1",SCOPE+".1",SCOPE+".G10",10000,"Ls-LsIV\nR-RIV","2000\n8000",packed,None],
        ["2",SCOPE+".2",SCOPE+".G11",10000,"R-RIV",10000,"1/1 [własność] Właściciel działki bez lasu; Adres 2",None],
    ]
    return sheet(rows)


def test_packed_shares_addresses_and_wrapped_names():
    people=ownership("1/4 [własność] A; Adres A\n3/4 [własność] B\nC; Adres B;\nMiejscowość")
    assert len(people)==2
    assert (people[0]["name"],people[0]["share"],people[0]["address"])==("A","1/4","Adres A")
    assert (people[1]["name"],people[1]["share"],people[1]["address"])==("B\nC","3/4","Adres B;\nMiejscowość")
    assert people[1]["role"]=="własność"
    assert ownership("Niepodzielony zapis")[0]["address"]==""
    assert ownership("=1+1")[0]["name"]=="=1+1"
    assert not ownership("")


def test_registry_preserves_all_uses_and_deduplicates_people():
    entries=inventory(fixture_registry(),"m2")
    rec=entries[(SCOPE,"1")]
    assert rec["field"]==10000 and rec["ls"]==2000
    assert rec["uses"]==[{"code":"Ls-LsIV","areaM2":2000},{"code":"R-RIV","areaM2":8000}]
    assert len(rec["owners"])==2 and len(rec["holders"])==1
    assert rec["owners"][1]["name"]=="Osoba testowa B\nOsoba testowa C"
    assert rec["owners"][1]["share"]=="1/2"
    assert rec["owners"][1]["address"]=="Ulica testowa 2;\n00-000 Miasto"
    # Non-forest parcels are retained for the inspector, not only the report.
    assert entries[(SCOPE,"2")]["ls"]==0
    assert entries[(SCOPE,"2")]["uses"]==[{"code":"R-RIV","areaM2":10000}]


def test_separate_owner_columns_and_row_per_use():
    rows=[
        ["1",SCOPE+".1",10000,"LsIV",1000,"A","Adres A","1/2"],
        [None,None,None,"LsVI",500,"B","Adres B","1/2"],
        ["1",SCOPE+".1",10000,"RIV",8500,"A","Adres A","1/2"],
    ]
    headers=["Numer działki","Identyfikator dz.","Pow. działki","Klasoużytek",
             "Pow. klasouż.","Właściciel","Adres","Udział"]
    r=inventory(sheet(rows,headers),"m2")[(SCOPE,"1")]
    assert r["ls"]==1500 and len(r["owners"])==2
    assert r["owners"][1]["share"]=="1/2" and r["owners"][1]["address"]=="Adres B"
    assert sum(u["areaM2"] for u in r["uses"])==10000


def test_a6_fallback_wrong_scope_and_missing_data():
    doc=GeoMap(fixture_map())
    entries=inventory(fixture_registry(),"m2")
    a6=parcel_inventory(doc,doc.objects[0],{})
    assert a6["source"] is None and not a6["owners"]
    assert a6["fieldM2"] is None and a6["lsM2"] is None
    assert not a6["uses"]
    absent=parcel_inventory(doc,doc.objects[2],entries)
    assert absent["source"] is None and absent["fieldM2"] is None
    wrong=GeoMap(fixture_map("123456_2.0002"))
    r=parcel_inventory(wrong,wrong.objects[0],entries)
    assert r["source"] is None and not r["owners"]
    unknown=GeoMap(fixture_map(""))
    assert not parcel_inventory(unknown,unknown.objects[0],entries)["owners"]
    duplicate=GeoMap((MapBuilder()
        .object("5216","P1",{"A2":"1","A3":SCOPE},square(0,0))
        .object("5216","P2",{"A2":"1","A3":SCOPE},square(100,0)).build()))
    r=parcel_inventory(duplicate,duplicate.objects[0],entries)
    assert not r["owners"] and "Powtarzający" in r["note"]


def test_local_api_scoped_selection_import_reuse_clear_and_edit():
    w=PreviewWorkspace()
    raw=fixture_map()
    meta=w.load_map(raw,"Test.MAP")
    app=create_app(w)
    auth={"X-GeoStudio-Token":app.state.api_token}
    req={"documentToken":meta["documentToken"],"revision":meta["revision"]}
    imp="/api/settlement/inventory"
    get=lambda fid:"/api/settlement/inventory/parcel/"+fid
    with TestClient(app) as c:
        assert c.get(get("f0"),params=req).status_code==403
        assert c.post(imp,params=req,content=fixture_registry()).status_code==403
        r=c.get(get("f0"),headers=auth,params=req)
        assert r.status_code==200,r.text
        assert r.json()["source"] is None
        r=c.post(imp,params={**req,"unit":"m2","filename":"Ewidencja.xlsx"},headers=auth,content=fixture_registry())
        assert r.status_code==200,r.text
        assert r.json()["count"]==2
        data=c.get(get("f0"),params=req,headers=auth).json()
        assert data["inventoryName"]=="Ewidencja.xlsx"
        assert data["source"]=="Excel" and len(data["owners"])==2
        assert c.get(get("f1"),params=req,headers=auth).json()["owners"][0]["name"]=="Właściciel działki bez lasu"
        assert not c.get(get("f2"),params=req,headers=auth).json()["owners"]
        assert c.get(get("f3"),params=req,headers=auth).status_code==400
        assert c.post(imp,params=req,headers=auth,content=b"bad").status_code==400
        assert c.get(get("f0"),params=req,headers=auth).json()["source"]=="Excel"
        report=c.post("/api/settlement/reconcile",params={**req,"source":"loaded","settings":"{}"},headers=auth)
        assert report.status_code==200,report.text
        assert all("owner" not in r and "owners" not in r for r in report.json()["rows"])
        assert w.export_copy(req["documentToken"])[1]==raw
        assert not w.editing_status()["dirty"]
        w.edit_fields("f3",{"A1":"2a"},document_token=req["documentToken"],revision=req["revision"])
        assert c.get(get("f0"),params=req,headers=auth).status_code==409
        req["revision"]=w.editing_status()["revision"]
        assert c.get(get("f0"),params=req,headers=auth).json()["source"]=="Excel"
        assert c.delete(imp,params=req,headers=auth).status_code==200
        assert c.get(get("f0"),params=req,headers=auth).json()["source"] is None
        assert c.post("/api/settlement/reconcile",params={**req,"source":"loaded"},headers=auth).status_code==400
        assert c.post(imp,params=req,headers=auth,content=fixture_registry()).status_code==200
        new=w.load_map(raw,"Other.MAP")
        newreq={"documentToken":new["documentToken"],"revision":new["revision"]}
        assert c.get(get("f0"),params=req,headers=auth).status_code==409
        d=c.get(get("f0"),params=newreq,headers=auth).json()
        assert d["source"] is None and d["inventoryCount"]==0 and not d["owners"]


def test_reconciliation_import_populates_inventory_for_all_parcels():
    w=PreviewWorkspace()
    meta=w.load_map(fixture_map(),"Test.MAP")
    req={"document_token":meta["documentToken"],"revision":meta["revision"]}
    report=w.reconcile_inventory(**req,raw=fixture_registry(),source="Excel",unit="m2",settings={},filename="Registry.xlsx")
    assert all("owner" not in row for row in report["rows"])
    assert w.parcel_inventory_details("f1",**req)["inventoryName"]=="Registry.xlsx"
    assert w.parcel_inventory_details("f1",**req)["owners"][0]["share"]=="1/1"


def test_registry_inspector_markup_and_async_stale_response():
    import shutil
    import subprocess
    static=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(static/"index.html").read_text("utf-8")
    js=(static/"map.js").read_text("utf-8")
    for name in ("object","divisions","inventory"):
        assert f'id="inspector-tab-{name}"' in html
        assert f'id="inspector-pane-{name}"' in html
    assert 'id="inspector-inventory-file"' in html
    assert 'id="inspector-inventory-owners"' in html
    assert 'id="inspector-inventory-uses"' in html
    assert 'id="inspector-tab-geometry"' not in html
    assert 'id="inspector-inventory-unit"' not in html
    assert 'Obręb ID' not in js
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  // Inspector tabs share the same selection"),
                      text.indexOf("  function updateInspector() {"));
function node(){
 return {children:[],hidden:false,textContent:"",className:"",
   append(...a){this.children.push(...a);},replaceChildren(){this.children=[];},
   setAttribute(k,v){this[k]=v;}};
}
const nodes=new Map();
const $=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
const state={inspectorTab:"object",inventoryRequest:0,active:"f0",
 edit:{documentToken:"doc",revision:4},detail:{code:"5216",id:"f0"}};
$("inspector-edit").hidden=true;
let complete;
const api=()=>new Promise(resolve=>{complete=resolve;});
const fmt=new Intl.NumberFormat("pl-PL",{minimumFractionDigits:4,maximumFractionDigits:4});
const ui=new Function("$","state","document","display","notifyHost","settlementAreaText","editRequestBody","api",
 part+";return {setInspectorTab,refreshInspectorInventory,renderInspectorInventory,clearInventoryView};")(
 $,state,{createElement:()=>node()},String,()=>{},n=>fmt.format(n/10000)+" ha",
 ()=>({...state.edit}),api);
(async()=>{
 ui.setInspectorTab("inventory",false);
 assert.equal($("inspector-pane-inventory").hidden,false);
 assert.equal($("inspector-tab-inventory")["aria-selected"],"true");
 const data={id:"f0",documentToken:"doc",revision:4,inventoryCount:1,
  inventoryName:"Test.xlsx",number:"1",scope:"S",source:"Excel",fieldM2:12345,lsM2:1000,
  owners:[{name:"<b>Test</b>",address:"Testowy adres",share:"1/2",role:"własność"}],
  holders:[],uses:[{code:"LsIV",areaM2:1000}],note:""};
 ui.renderInspectorInventory(data);
 const summary=$("inspector-inventory-summary");
 assert.ok(summary.children.some(r=>r.children[1].textContent==="1,2345 ha"));
 const owner=$("inspector-inventory-owners").children[0];
 assert.equal(owner.children[0].children[0].textContent,"<b>Test</b>");
 assert.equal(owner.children[0].children[1].textContent,"Udział: 1/2");
 assert.equal($("inspector-inventory-uses").children[0].children[1].textContent,"0,1000 ha");
 const pending=ui.refreshInspectorInventory();
 state.active="f1";state.detail={code:"5216",id:"f1"};
 ui.clearInventoryView();complete(data);await pending;
 assert.equal($("inspector-inventory-content").hidden,true);
 assert.equal($("inspector-inventory-owners").children.length,0);
 state.detail={code:"5310",id:"f2"};
 ui.setInspectorTab("inventory",false);
 assert.equal(state.inspectorTab,"inventory");
 assert.equal($("inspector-tab-inventory").hidden,true);
 assert.equal($("inspector-tab-divisions").hidden,true);
 state.detail=null;ui.setInspectorTab(state.inspectorTab,false);
 state.detail={code:"5216",id:"f1"};ui.setInspectorTab(state.inspectorTab,false);
 assert.equal($("inspector-pane-inventory").hidden,false);
 state.detail=null;ui.setInspectorTab("reconciliation",false);
 assert.equal(state.inspectorTab,"reconciliation");
 assert.equal($("inspector-tab-reconciliation").hidden,false);
 assert.equal($("inspector-pane-reconciliation").hidden,false);
 assert.equal($("inspector-empty").hidden,true);
 assert.equal($("inspector-data").hidden,true);
 state.detail={code:"5310",id:"f2"};ui.setInspectorTab(state.inspectorTab,false);
 assert.equal($("inspector-pane-reconciliation").hidden,false);
 ui.setInspectorTab("object",false);
 assert.equal($("inspector-data").hidden,false);
 assert.equal($("inspector-pane-reconciliation").hidden,true);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    result=subprocess.run([node,"-e",script,str(static/"map.js")],
                          capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
