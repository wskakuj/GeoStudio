"""Synthetic fixtures only: full GEO-MAP VAL, geometry and safe one-click export."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import MapBuilder
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app
from geostudio.web_app.val_export import generate_val, HEADER, SEPARATOR


def square(x, y, side=10):
    return [(x,y),(x+side,y),(x+side,y+side),(x,y+side)]


def fixture():
    return (MapBuilder()
            .object("5216", "P1", {"A2": ".24/2"}, square(0,0))
            .object("5216", "P2", {"A2": "25"}, square(20,0))
            .object("5310", "S1", {"A1": "1a"}, square(0,0,5))
            .object("5310", "S2", {"A1": "1b"}, square(5,0,5))
            .object("5220", "NOT-PARCEL", {"A2": "Ls"}, square(0,0))
            .object("5310", "NOT-DIVISION", {"A1": "1X"}, square(0,0))
            .build())


def encode(lines):
    return ("\r\n".join(lines)+"\r\n").encode("cp1250")


def records(data):
    return [l.split() for l in data.decode("cp1250").splitlines() if l.startswith(("^","*"))]


def test_full_reference_layout_includes_empty_parcels_and_residual():
    data, report = generate_val(fixture())
    expected = HEADER + [
        "^" + "1a".rjust(26) + "%13d%8d%13d" % (25,0,0),
        "^" + "1b".rjust(26) + "%13d%8d%13d" % (25,0,0),
        "^" + "X"*26 + "%13d%8d%13d" % (50,0,0),
        SEPARATOR, "*" + "%26s%13d%21d%13d" % ("24/2",100,0,100),
        SEPARATOR, ";", SEPARATOR,
        "^" + "X"*26 + "%13d%8d%13d" % (100,0,0),
        SEPARATOR, "*" + "%26s%13d%21d%13d" % ("25",100,0,100),
        SEPARATOR, ";"]
    assert data == encode(expected)
    assert report["parcels"] == report["writtenParcels"] == 2
    assert report["divisions"] == report["positions"] == 2
    assert report["matchedParcels"] == 1
    assert report["parcelAreaM2"] == 200 and report["remainderM2"] == 150
    assert report["intersectionAreaM2"] == 50
    assert report["negativeRemainders"] == 0


def test_full_mode_holes_and_disconnected_components():
    b=MapBuilder().object("5216","PARCEL",{"A2":"1"},square(0,0,20))
    b.raw("*5310 255 24 0").field("ID","DIV").field("A1","1a")
    # Shell 100 m², hole 4 m², separate island 25 m².
    for ring in (square(0,0),square(2,2,2),square(12,0,5)):
        for i,(x,y) in enumerate(ring+[ring[0]]):
            b.raw(f"P {0 if i==4 else 1} {x} {y}")
    data, report=generate_val(b.build())
    assert report["intersectionAreaM2"]==121
    assert report["remainderM2"]==279
    assert report["repairedGeometries"]==report["legacyMultipart"]==0
    assert records(data)[0][:3]==["^","1a","121"]


def test_full_signed_difference_and_zero_difference():
    raw=(MapBuilder().object("5216","P",{"A2":"1"},square(0,0))
         .object("5310","S",{"A1":"1a"},square(0,0))
         .build())
    data,r=generate_val(raw)
    assert r["remainderM2"]==0 and b"^XXXXXXXXXXXXXXXXXXXXXXXXXX" not in data
    raw=(MapBuilder().object("5216","P",{"A2":"1"},square(0,0))
         .object("5310","S",{"A1":"1a"},square(0,0))
         .object("5310","T",{"A1":"1b"},square(0,0,5)).build())
    data,r=generate_val(raw)
    assert r["negativeRemainders"]==1 and r["remainderM2"]==-25
    assert any(line.startswith(b"^XXXXXXXXXXXXXXXXXXXXXXXXXX") and line.endswith(b"-0")
               and b"-25" in line for line in data.splitlines())


def test_no_intersections_and_missing_inputs():
    raw=(MapBuilder().object("5216","P",{"A2":"1"},square(0,0))
         .object("5310","S",{"A1":"1a"},square(100,100)).build())
    full,report=generate_val(raw)
    assert report["writtenParcels"]==1 and report["positions"]==0
    with pytest.raises(ValueError,match="Brak działek"):
        generate_val(MapBuilder().object("5310","S",{"A1":"1a"}).build())
    assert b"^XXXXXXXXXXXXXXXXXXXXXXXXXX" in full


def test_active_revision_preview_download_does_not_change_map():
    w=PreviewWorkspace()
    meta=w.load_map(fixture(),"Próba.MAP")
    app=create_app(w)
    auth={"X-GeoStudio-Token":app.state.api_token}
    with TestClient(app) as c:
        req={"documentToken":meta["documentToken"],"revision":0}
        assert c.post("/api/val/preview",headers=auth,
                      json={**req,"mode":"forestly"}).status_code==400
        assert c.post("/api/val/preview",json=req).status_code==403
        p=c.post("/api/val/preview",headers=auth,json=req)
        assert p.status_code==200,p.text
        r=p.json()
        assert r["filename"]=="Próba.VAL" and r["positions"]==2
        params={"documentToken":req["documentToken"],"revision":0,"ticket":r["ticket"]}
        d=c.get("/api/val/download",headers=auth,params=params)
        assert d.status_code==200 and d.content==generate_val(fixture())[0]
        assert w.generated_export(r["ticket"])==("Próba.VAL","val",d.content)
        assert w.export_copy(meta["documentToken"])[1]==fixture()
        assert not w.editing_status()["dirty"] and not w.editing_status()["canUndo"]
        w.edit_fields("f2",{"A1":"1c"},document_token=meta["documentToken"],revision=0)
        assert c.get("/api/val/download",headers=auth,params=params).status_code==409
        with pytest.raises(RuntimeError):
            w.generated_export(r["ticket"])
        req["revision"]=1
        p=c.post("/api/val/preview",headers=auth,json=req)
        assert p.status_code==200
        params.update(revision=1,ticket=p.json()["ticket"])
        assert b"1c" in c.get("/api/val/download",headers=auth,params=params).content


def test_native_save_val_cancel_then_save(tmp_path, monkeypatch):
    from geostudio.web_app import native_picker as p
    w=PreviewWorkspace()
    meta=w.load_map(fixture(),"Próba.MAP")
    picker=p.NativeMapPicker(w,settings=tmp_path/"prefs.json")
    report=w.preview_val(meta["documentToken"],meta["revision"])
    dest=tmp_path/"Próba.VAL"
    calls=[]
    def choose(operation,**options):
        calls.append((operation,options))
        return "" if len(calls)==1 else str(dest)
    monkeypatch.setattr(p,"run_dialog",choose)
    assert picker.save_generated_export(report["ticket"])=={"cancelled":True}
    assert not dest.exists()
    saved=picker.save_generated_export(report["ticket"])
    assert not saved["cancelled"]
    assert dest.read_bytes()==generate_val(fixture())[0]
    assert all(op=="save" and kw["initialfile"]=="Próba.VAL" and kw["confirmoverwrite"]
               for op,kw in calls)
    assert w.export_copy(meta["documentToken"])[1]==fixture()
    assert not w.editing_status()["dirty"]
    with pytest.raises(LookupError):
        w.generated_export(report["ticket"])


def test_ui_and_native_bridge_wiring():
    static=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(static/"index.html").read_text("utf-8")
    js=(static/"map.js").read_text("utf-8")
    from geostudio.web_app.documents import DocumentNativeBridge
    assert "generate_val_folder" not in DocumentNativeBridge._ALLOWED
    for element in ("ribbon-tab-settlement","ribbon-panel-settlement","tool-val-export",
                    "val-dialog","val-save"):
        assert f'id="{element}"' in html
    for removed in ("val-mode","val-preview","val-folder","val-recursive"):
        assert f'id="{removed}"' not in html and f'$("{removed}")' not in js
    assert "generate_val_folder" not in js
    assert "Eksport VAL CP1250, bez modyfikowania mapy." not in html
    assert "Eksport VAL, bez modyfikowania mapy." in html
    assert 'id="val-save" class="button primary" disabled' in html
    assert 'link("tool-val-export",openValDialog)' in js
    assert "/api/val/preview" in js and "/api/val/download" in js
    assert "if(valBusy||state.editBusy||!state.meta||!state.edit)return;" in js


def test_save_val_single_click_flow_and_warning_cancel():
    import shutil
    import subprocess
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    js=Path(__file__).resolve().parents[1]/"geostudio/web_app/static/map.js"
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  // One click prepares and saves"),
                      text.indexOf("  function invalidateBulkPreview() {"));
const nodes=new Map();
const $=id=>{
  if(!nodes.has(id))nodes.set(id,{open:false,disabled:false,textContent:"",
    showModal(){this.open=true;}});
  return nodes.get(id);
};
const state={meta:{name:"Test.MAP"},edit:{documentToken:"doc",revision:4},editBusy:false};
const calls=[];
let response={documentToken:"doc",revision:4,filename:"Test.VAL",ticket:"test",
    parcels:2,divisions:1,writtenParcels:2,matchedParcels:1,positions:1,
    parcelAreaM2:200,intersectionAreaM2:25,remainderM2:175};
let confirmResult=false,saveResult={cancelled:false};
const window={confirm(message){calls.push(["confirm",message]);return confirmResult;}};
const nativeAPI=()=>({async save_generated_export(ticket){
  assert.equal(state.editBusy,true);
  calls.push(["save",ticket]);return saveResult;
}});
const api=async(path,options)=>{
  assert.equal(state.editBusy,true);
  assert.equal($("val-save").disabled,true);
  calls.push(["prepare",path,JSON.parse(options.body)]);
  return response;
};
const ui=new Function("$","state","document","window","nativeAPI","api",
  "editRequestBody","display","inform","updateEditState","notifyHost",
  part+";return {openValDialog,openExcelDialog,saveVal};")(
  $,state,{querySelector(){return null;}},window,nativeAPI,api,
  ()=>({...state.edit}),String,()=>{},()=>{},()=>{});
const event={preventDefault(){}};
(async()=>{
  ui.openValDialog();
  assert.equal($("val-save").disabled,false);
  await ui.saveVal(event);
  assert.deepEqual(calls,[
    ["prepare","/api/val/preview",{documentToken:"doc",revision:4}],
    ["save","test"]]);
  assert.match($("val-summary").textContent,/Zapisano Test.VAL/);
  assert.equal(state.editBusy,false);
  assert.equal($("val-save").disabled,false);
  calls.length=0;
  response={...response,negativeRemainders:1};
  await ui.saveVal(event);
  assert.deepEqual(calls.map(c=>c[0]),["prepare","confirm"]);
  assert.match(calls[1][1],/Ujemna różnica/);
  assert.match($("val-summary").textContent,/Anulowano zapis/);
  assert.equal($("val-save").disabled,false);
  calls.length=0;confirmResult=true;saveResult={cancelled:true};
  await ui.saveVal(event);
  assert.deepEqual(calls.map(c=>c[0]),["prepare","confirm","save"]);
  assert.match($("val-summary").textContent,/Anulowano zapis/);
  calls.length=0;response={...response,revision:3};
  await ui.saveVal(event);
  assert.deepEqual(calls.map(c=>c[0]),["prepare"]);
  assert.match($("val-summary").textContent,/Mapa zmieniła się/);
  assert.equal(state.editBusy,false);
  calls.length=0;saveResult={cancelled:false};
  $("val-dialog").open=false;
  ui.openExcelDialog();
  assert.equal($("val-title").textContent,"Generowanie Excel");
  assert.equal($("val-save").textContent,"Zapisz Excel");
  response={documentToken:"doc",revision:4,filename:"Test_rozliczenie.xlsx",ticket:"excel",
    parcels:2,divisions:1,positions:2,divisionAreaM2:75,intersectionAreaM2:75,
    remainderM2:0,negativeRemainders:0};
  await ui.saveVal(event);
  assert.deepEqual(calls,[
    ["prepare","/api/settlement/excel/prepare",{documentToken:"doc",revision:4}],
    ["save","excel"]]);
  assert.match($("val-summary").textContent,/Zapisano Test_rozliczenie.xlsx/);
  assert.equal(state.editBusy,false);
  assert.equal($("val-save").disabled,false);
  $("val-dialog").open=false;
  ui.openValDialog();
  assert.equal($("val-save").textContent,"Zapisz VAL");
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    result=subprocess.run([node,"-e",script,str(js)],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
