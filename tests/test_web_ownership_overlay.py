"""Synthetic ownership fixtures, no customer names or external records."""
from pathlib import Path
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from conftest import MapBuilder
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


def test_share_ownership_colors_independent_of_inventory():
    import json
    from geostudio.web_app.share_snapshot import build_snapshot
    w = PreviewWorkspace()
    meta = w.load_map(setup(), "Test.MAP")
    w.import_parcel_inventory(meta["documentToken"], meta["revision"],
                              source(), "m2", "Test.xlsx")
    plain = json.loads(build_snapshot(w, include_attributes=False))
    colored = json.loads(build_snapshot(w, include_attributes=False,
                                        include_ownership=True))
    assert len(plain["features"]) == len(colored["features"])
    changes = [(a, b) for a, b in zip(plain["features"], colored["features"]) if a != b]
    assert len(changes) == 5
    for a, b in changes:
        assert b["code"] == "5216"
        assert b["style"]["fill"] == "#E00000"
        assert b["style"]["opacity"] == 1
        assert {k:v for k,v in a.items() if k != "style"} == {k:v for k,v in b.items() if k != "style"}
    assert all(not f["fields"] and "registry" not in f for f in colored["features"])
    assert "GMINA" not in json.dumps(colored)
    assert colored["options"]["inventory"] is False


def test_share_api_combines_ownership_and_notes_without_leaking_registry(monkeypatch):
    from fastapi.testclient import TestClient
    from geostudio.web_app import share_client
    from geostudio.web_app.server import create_app

    class Gate:
        def allows_http(self, method, path):
            return True

        def share_identity(self):
            return "test-firebase-id"

    workspace = PreviewWorkspace()
    data = workspace.load_map(setup(), "Fikcyjna.MAP")
    workspace.import_parcel_inventory(data["documentToken"], data["revision"],
                                      source(), "m2", "Test.xlsx")
    captured = []

    def upload(method, path, identity, payload):
        assert (method, path, identity) == ("POST", "/api/shares", "test-firebase-id")
        captured.append(payload)
        return {"id": "x" * 24, "allowNotes": payload["allowNotes"]}

    monkeypatch.setattr(share_client, "call_share", upload)
    app = create_app(workspace=workspace, access_gate=Gate())
    with TestClient(app) as client:
        headers = {"X-GeoStudio-Token": app.state.api_token}
        assert client.post("/api/share/preview", headers=headers,
                           json={"includeOwnership": 1}).status_code == 400
        options = {"includeOwnership": True, "includeAttributes": False,
                   "includeInventory": False, "allowNotes": True}
        preview = client.post("/api/share/preview", headers=headers, json=options)
        assert preview.status_code == 200
        publish = client.post("/api/share/publish", headers=headers, json=options)
        assert publish.status_code == 200
        assert captured[0]["allowNotes"] is True
        snapshot = captured[0]["snapshot"]
        assert snapshot["options"] == {"attributes": False, "inventory": False}
        assert len([f for f in snapshot["features"] if f["style"]["fill"] == "#E00000"]) == 5
        assert all(not f["fields"] and "registry" not in f for f in snapshot["features"])
        assert [f["style"] for f in preview.json()["features"]] == [f["style"] for f in snapshot["features"]]
