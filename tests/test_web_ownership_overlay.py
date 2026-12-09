"""Synthetic ownership fixtures, no customer names or external records."""
from pathlib import Path
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from conftest import MapBuilder
from geostudio.geomap import GeoMap, native_fill_header
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.ownership_overlay import owner_kind, parcel_owner_kind
from geostudio.web_app.server import create_app
from test_web_reconciliation import SCOPE, xlsx, rectangle


@pytest.mark.parametrize("name", [
    "1/1 [własność] Instytucja Testowa [OP]; ul. Testowa 1",
    "SKARB PAŃSTWA", "GMINA TESTOWA", "POWIAT TESTOWY",
    "WOJEWÓDZTWO TESTOWE", "NADLEŚNICTWO", "LASY PAŃSTWOWE",
    "TEST SP. Z O.O.", "TEST sp z oo", "TEST S.A.", "TEST SA",
    "SPÓŁKA TESTOWA", "SPÓŁDZIELNIA", "ZAKŁAD", "AGENCJA",
    "PRZEDSIĘBIORSTWO", "FUNDACJA", "STOWARZYSZENIE",
    "PARAFIA", "KOŚCIÓŁ", "MIASTO", "STAROSTWO POWIATOWE",
    "1/2 [własność] Jan Testowy [OF]\n1/2 [własność] Fundacja [OP]",
])
def test_explicit_and_institution_names(name):
    assert owner_kind({"name": name}) == "legal"


@pytest.mark.parametrize("name, expected", [
    ("Jan Testowy [OF]", "natural"),
    ("Jan Testowy [OF]; GMINA TESTOWA", "natural"),
    ("Jan Testowy; ul. Gmina 1", "unknown"),
    ("Jan Testowy\nul. Gmina 1", "unknown"),
    ("Jan Testowy, FIRMA [OF]", "natural"),
    ("Testowy Zakładowy", "unknown"),
    ("Testowy SPÓŁKOWSKI", "unknown"),
    ("PODMIOT TESTOWY [PG]", "unknown"),
    ("", "unknown"),
])
def test_avoid_private_names_addresses_and_unproven_types(name, expected):
    assert owner_kind({"name": name}) == expected


def test_roles_and_holders():
    assert owner_kind({"name": "Test", "role": "OP"}) == "legal"
    assert owner_kind({"name": "Fundacja Testowa", "role": "OF"}) == "natural"
    assert parcel_owner_kind({"owners": [{"name": "Jan Testowy [OF]"}],
                              "holders": [{"name": "GMINA [OP]"}]}) == "natural"


def setup():
    b=MapBuilder()
    for i in range(1,8):
        b.object("5216", f"P{i}", {"A2":str(i),"A3":SCOPE},
                 rectangle((i-1)*100,0,100,100))
    b.object("5216","OTHER",{"A2":"1","A3":"123456_2.0002"},rectangle(800,0,100,100))
    b.object("5310","S1",{"A1":"1a"},rectangle(0,0,10,10))
    return b.build()


def source():
    names=["GMINA [OP]","Testowy [OF]","POWIAT", "PARAFIA [OP]",
           "Jan Testowy [OF]\nFUNDACJA [OP]", "", "TEST SP. Z O.O."]
    # No Ls and no forest intersections for most parcels. These must still
    # be colored independently from the reconciliation report.
    return xlsx([[str(i), SCOPE+"."+str(i), str(i), 10000, "R-RIV",10000,name]
                 for i,name in enumerate(names,1)])


def test_overlay_import_clear_reload_and_cut_history():
    raw=setup()
    w=PreviewWorkspace()
    meta=w.load_map(raw,"Test.MAP")
    args={k:meta[k] for k in ("documentToken","revision")}
    app=create_app(w)
    auth={"X-GeoStudio-Token":app.state.api_token}
    with TestClient(app) as c:
        response=c.post("/api/settlement/inventory",headers=auth,
                        params={**args,"unit":"m2","filename":"Test.xlsx"},content=source())
        assert response.status_code==200,response.text
        overlay=response.json()["legalOwnership"]
        assert overlay["loaded"]
        viewport=w.viewport((-100,-1000,1000,100))
        ids={f["sourceUid"]:f["id"] for f in viewport["features"]}
        expected={ids[x] for x in ("P1","P3","P4","P5","P7")}
        assert set(overlay["fids"])==expected
        assert overlay["matched"]==7 and overlay["unmatched"]==1 and overlay["unknown"]==1
        assert viewport["legalOwnership"]==overlay
        assert c.get("/api/map",headers=auth).json()["legalOwnership"]==overlay
        assert "GMINA" not in str(overlay) and "Testowy" not in str(overlay)
        assert response.json()["clip"]["deleted"]==1
        assert response.json()["clip"]["fillChanged"]==5
        saved=GeoMap(w.export_copy(args["documentToken"])[1])
        assert saved.checksum_valid
        for uid in ("P1","P3","P4","P5","P7"):
            assert saved.by_id[uid].style.split()[2]=="224"
        assert "S1" not in ids
        assert w.editing_status()["dirty"]
        rev=response.json()["revision"]
        w.step_history("undo",document_token=args["documentToken"],revision=rev)
        assert w.export_copy(args["documentToken"])[1]==raw
        rev=w.editing_status()["revision"]
        w.step_history("redo",document_token=args["documentToken"],revision=rev)
        rev=w.editing_status()["revision"]
        # A2 edits invalidate the cached ID match; old fIDs are not reused.
        w.edit_fields(ids["P1"],{"A2":"999"},document_token=args["documentToken"],revision=rev)
        rev=w.editing_status()["revision"]
        newer=w.metadata()["legalOwnership"]
        assert newer["revision"]==rev
        assert set(newer["fids"])==expected-{ids["P1"]}
        response=c.delete("/api/settlement/inventory",headers=auth,
                          params={**args,"revision":rev})
        assert response.status_code==200,response.text
        assert not response.json()["legalOwnership"]["loaded"]
        assert response.json()["legalOwnership"]["generation"]>overlay["generation"]
        assert "legalOwnership" not in w.metadata()
        assert "legalOwnership" not in w.load_map(raw,"Different.MAP")


def test_reconciliation_also_installs_overlay():
    w=PreviewWorkspace()
    meta=w.load_map(setup(),"Test.MAP")
    report=w.reconcile_inventory(meta["documentToken"],meta["revision"],
                                 source(),"Excel","m2",{},"Test.xlsx")
    assert len(report["legalOwnership"]["fids"])==5
    assert w.metadata()["legalOwnership"]==report["legalOwnership"]


def test_ambiguous_duplicate_parcel_and_number_only_multiple_scopes():
    raw=(MapBuilder().object("5216","A",{"A2":"1","A3":SCOPE})
         .object("5216","B",{"A2":"1","A3":SCOPE},rectangle(5,5,1,1))
         .object("5216","C",{"A2":"2","A3":"123456_2.0002"},rectangle(8,8,1,1)).build())
    wb=xlsx([["1",SCOPE+".1","1",100,"R-RIV",100,"GMINA [OP]"],
             ["2",None,"2",100,"R-RIV",100,"POWIAT"]])
    w=PreviewWorkspace()
    meta=w.load_map(raw,"Test.MAP")
    overlay=w.import_parcel_inventory(meta["documentToken"],meta["revision"],wb,"m2","Test.xlsx")["legalOwnership"]
    assert overlay["fids"]==[] and overlay["unmatched"]==3


def test_opaque_overlay_controls_and_revision_guards():
    static=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    js=(static/"map.js").read_text("utf-8")
    html=(static/"index.html").read_text("utf-8")
    assert 'id="legal-owner-toggle"' in html
    assert "drawReconciliation(features);\n    drawLegalOwnership(features);" in js
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is unavailable")
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  // Ownership is a separate"),text.indexOf("  function drawReconciliation(features)"));
const nodes=new Map(),$=id=>{if(!nodes.has(id))nodes.set(id,{});return nodes.get(id)};
const state={edit:{documentToken:"doc",revision:1},legalOwnership:null,legalOwnerVisible:true,legalOwnerFids:new Set(),
 features:[{id:"f1",code:"5216",closed:true,bbox:[0,0,1,1],geometry:["f1"]},{id:"f2",code:"5310",closed:true,bbox:[0,0,1,1],geometry:["f2"]}]};
const fills=[],paths=[];
const ctx={save(){},restore(){},setLineDash(){},fill(rule){fills.push([this.globalAlpha,this.fillStyle,rule])},stroke(){}};
const ui=new Function("$","state","display","requestDraw","reconViewportCurrent","boundsFromViewport","isInView","ctx","addPath",part+";return {installLegalOwnership,drawLegalOwnership};")(
 $,state,String,()=>{},()=>true,()=>[0,0,1,1],()=>true,ctx,p=>paths.push(p));
const overlay={documentToken:"doc",revision:1,generation:1,loaded:true,fids:["f1","f2"],unknown:0,unmatched:0};
ui.installLegalOwnership(overlay);ui.drawLegalOwnership([]);
assert.deepEqual(fills,[[1,"#e00000","evenodd"]]);assert.deepEqual(paths,[["f1"]]);
state.features[0].style={nativeFill:"#123456"};ui.drawLegalOwnership([]);assert.equal(fills.length,1);
state.features[0].style={nativeFill:null};ui.drawLegalOwnership([]);assert.equal(fills.length,1);
state.features[0].style={nativeFill:"#E00000"};
state.legalOwnerVisible=false;ui.drawLegalOwnership([]);assert.equal(fills.length,1);
ui.installLegalOwnership(overlay);assert.equal(state.legalOwnerVisible,false);
ui.installLegalOwnership({...overlay,generation:2,loaded:false,fids:[]});
ui.installLegalOwnership(overlay);assert.equal(state.legalOwnership.generation,2);
assert.equal(state.legalOwnerFids.size,0);
ui.installLegalOwnership({...overlay,generation:3});assert.equal(state.legalOwnerVisible,true);
state.edit.revision=2;ui.drawLegalOwnership([]);assert.equal(fills.length,1);
state.edit.revision=1;state.exporting=true;ui.drawLegalOwnership([]);assert.equal(fills.length,1);
"""
    result=subprocess.run([node,"-e",script,str(static/"map.js")],
                          capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr


def test_native_fill_only_import_and_manual_override_roundtrip():
    raw=(MapBuilder().object("5216","P",{"A2":"1","A3":SCOPE},rectangle(0,0,10,10),
                             style="255  15   0  77")
         .object("5216","PRIVATE",{"A2":"2","A3":SCOPE},rectangle(20,0,10,10),
                 style="255 15 65280")
         .object("5214","LINE",{},[(0,0),(1,1)],closed=False).build())
    wb=xlsx([["1",SCOPE+".1","1",100,"R-RIV",100,"GMINA [OP]"],
             ["2",SCOPE+".2","2",100,"R-RIV",100,"Synthetic [OF]"]])
    w=PreviewWorkspace()
    meta=w.load_map(raw,"Test.MAP")
    token,rev=meta["documentToken"],meta["revision"]
    result=w.import_parcel_inventory(token,rev,wb,"m2","Test.xlsx")
    assert result["revision"]==rev+1 and result["clip"]["fillChanged"]==1
    assert not result["clip"]["changed"]  # no geometry cut
    red=w.export_copy(token)[1]
    expected=GeoMap(raw)
    expected.lines[expected.by_id["P"].start]=b"*5216 255  15   224  77\r\n" if expected.lines[expected.by_id["P"].start].endswith(b"\r\n") else b"*5216 255  15   224  77\n"
    assert red==expected.to_bytes()
    assert w.details("f0")["style"]["nativeFill"]=="#E00000"
    rev=result["revision"]
    repeat=w.import_parcel_inventory(token,rev,wb,"m2","Test.xlsx")
    assert repeat["revision"]==rev and repeat["clip"]["fillChanged"]==0
    app=create_app(w)
    auth={"X-GeoStudio-Token":app.state.api_token}
    with TestClient(app) as c:
        body={"documentToken":token,"revision":rev,"color":"#123456"}
        assert c.patch("/api/object/f0/fill",json=body).status_code==403
        assert c.patch("/api/object/f2/fill",json=body,headers=auth).status_code==400
        assert c.patch("/api/object/f0/fill",json={**body,"color":"#000000"},headers=auth).status_code==400
        response=c.patch("/api/object/f0/fill",json=body,headers=auth)
        assert response.status_code==200,response.text
        assert response.json()["object"]["style"]["nativeFill"]=="#123456"
        assert c.patch("/api/object/f0/fill",json=body,headers=auth).status_code==409
    manual=w.export_copy(token)[1]
    changed=GeoMap(manual)
    assert changed.checksum_valid
    assert changed.by_id["P"].style.split()[2]==str(0x563412)
    assert changed.by_id["PRIVATE"].style.split()[2]=="65280"
    rev=w.editing_status()["revision"]
    w.step_history("undo",document_token=token,revision=rev)
    assert w.export_copy(token)[1]==red
    w.step_history("redo",document_token=token,revision=w.editing_status()["revision"])
    assert w.export_copy(token)[1]==manual
    w.clear_parcel_inventory(token,w.editing_status()["revision"])
    assert w.export_copy(token)[1]==manual
    reopened=PreviewWorkspace()
    reopened.load_map(manual,"Saved.MAP")
    assert reopened.details("f0")["style"]["nativeFill"]=="#123456"
    assert reopened.details("f0")["fillEditable"]
    assert not reopened.details("f2")["fillEditable"]


def test_native_fill_header_preserves_other_words_and_eol():
    assert native_fill_header(b"*5216 255  15   0  77\r\n",224)==b"*5216 255  15   224  77\r\n"
    assert native_fill_header(b"*5216 255 15 224\n",0)==b"*5216 255 15 0\n"
    assert native_fill_header(b"*5216 255 15 224",224)==b"*5216 255 15 224"
    with pytest.raises(ValueError):
        native_fill_header(b"*5216 invalid",224)
