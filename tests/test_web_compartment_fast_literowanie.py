"""One-click lettering, automatic per-face numbers and named 5214 faces."""
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app


def source():
    return (MapBuilder().object("5214","OUTSIDE",{},[(0,0),(100,0),(100,100),(0,100)])
            .object("5214","DIVIDER",{},[(50,0),(50,100)],closed=False)
            .object("5310","LEFT",{},[(1,1),(8,1),(8,8),(1,8)])
            .object("5310","LEFT2",{"A1":"9x"},[(10,1),(18,1),(18,8),(10,8)])
            .object("5310","RIGHT",{"A1":""},[(70,1),(80,1),(80,8),(70,8)])
            .object("5310","CROSS",{"A1":"5a"},[(49,30),(51,30),(51,40),(49,40)])
            .object("6900","NUM1",{"TX":"70"},[(10,49),(10,51)],closed=False)
            .object("6900","NUM2",{"TX":"71"},[(70,49),(70,51)],closed=False).build())


def auth(ws):
    status=ws.editing_status()
    return dict(document_token=status["documentToken"],revision=status["revision"])


@pytest.fixture
def ws():
    w=PreviewWorkspace()
    w.load_map(source(),"oddzialy.MAP")
    return w


def raw(ws):
    return ws.export_copy(auth(ws)["document_token"])[1]


def test_global_automatically_resolves_each_missing_number(ws):
    report=ws.preview_literation(1.0,**auth(ws))
    assert report["autoCount"]==2
    assert report["fallbackCount"]==0
    rows={r["uid"]:r for r in report["rows"]}
    assert rows["LEFT"]["oddzial"]=="70" and rows["LEFT"]["oddzialSource"]=="5214"
    assert rows["RIGHT"]["oddzial"]=="71" and rows["RIGHT"]["oddzialSource"]=="5214"
    assert rows["LEFT2"]["oddzial"]=="9"
    ws.apply_literation(1.0,preview_key=report["previewKey"],**auth(ws))
    assert ws._doc.by_id["LEFT"].fields["A1"].startswith("70")
    assert ws._doc.by_id["RIGHT"].fields["A1"].startswith("71")
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==source()


def test_single_click_forces_number_only_inside_selected_area(ws):
    original=raw(ws)
    before=GeoMap(original)
    areas=ws.compartment_areas(**auth(ws))["areas"]
    assert [a["defaultNumber"] for a in areas]==["70","71"]
    result=ws.literate_compartment("area-1",None,1.0,**auth(ws))
    assert result["selected"]==2 and result["changedObjects"]==2
    assert result["crossingSkipped"]==1 and result["number"]=="70"
    after=GeoMap(raw(ws))
    assert {after.by_id[u].fields["A1"] for u in ("LEFT","LEFT2")}=={"70a","70b"}
    for uid in ("RIGHT","CROSS","OUTSIDE","DIVIDER","NUM1","NUM2"):
        a,b=before.by_id[uid],after.by_id[uid]
        assert before.lines[a.start:a.end]==after.lines[b.start:b.end]
    assert not ws.literate_compartment("area-1","70",1.0,**auth(ws))["changed"]
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==original


def test_names_persist_in_visual_sidecar_and_undo(ws):
    original=raw(ws)
    assert ws.rename_compartment("area-1","Las północny",**auth(ws))["changed"]
    assert ws.compartment_areas(**auth(ws))["areas"][0]["name"]=="Las północny"
    assert raw(ws)==original
    sidecar=ws.export_visual_sidecar(original)
    restored=PreviewWorkspace()
    restored.load_map(original,"oddzialy.MAP")
    restored.set_visual_sidecar(sidecar)
    assert restored.compartment_areas(**auth(restored))["areas"][0]["name"]=="Las północny"
    ws.step_history("undo",**auth(ws))
    assert ws.compartment_areas(**auth(ws))["areas"][0]["name"]==""
    ws.step_history("redo",**auth(ws))
    assert ws.compartment_areas(**auth(ws))["areas"][0]["name"]=="Las północny"
    ws.rename_compartment("area-1","",**auth(ws))
    assert ws.compartment_areas(**auth(ws))["areas"][0]["name"]==""


def test_direct_api_and_stale_revision():
    app=create_app()
    with TestClient(app) as c:
        headers={"X-GeoStudio-Token":app.state.api_token}
        r=c.post("/api/map",content=source(),headers={**headers,"X-Map-Name":"oddzialy.MAP"})
        assert r.status_code==200,r.text
        status=r.json()
        body={"documentToken":status["documentToken"],"revision":status["revision"],"areaId":"area-1"}
        r=c.post("/api/compartments/literowanie",headers=headers,json=body)
        assert r.status_code==200,r.text
        assert r.json()["changedObjects"]==2
        assert c.post("/api/compartments/literowanie",headers=headers,json=body).status_code==409
        body["revision"]=r.json()["revision"]
        r=c.post("/api/compartments/name",headers=headers,json={**body,"name":"Las 70"})
        assert r.status_code==200,r.text
        assert c.get("/api/compartments",headers=headers,params={
            "documentToken":body["documentToken"],"revision":r.json()["revision"]
        }).json()["areas"][0]["name"]=="Las 70"


def test_ambiguous_or_crossing_missing_number_never_guessed():
    data=(MapBuilder().object("5214","RING",{},[(0,0),(10,0),(10,10),(0,10)])
          .object("5310","EMPTY",{},[(1,1),(2,1),(2,2),(1,2)])
          .object("6900","N1",{"TX":"10"},[(3,3),(4,3)],closed=False)
          .object("6900","N2",{"TX":"11"},[(6,6),(7,6)],closed=False).build())
    w=PreviewWorkspace();w.load_map(data,"ambiguous.MAP")
    assert w.compartment_areas(**auth(w))["areas"][0]["defaultNumber"]==""
    with pytest.raises(ValueError,match="Brak numeru"):
        w.preview_literation(1.0,**auth(w))
    with pytest.raises(ValueError,match="jednoznacznego"):
        w.literate_compartment("area-1",None,1.0,**auth(w))
    assert raw(w)==data


def test_ui_uses_direct_compartment_action_and_one_click_bulk():
    root=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(root/"index.html").read_text("utf-8")
    js=(root/"map.js").read_text("utf-8")
    assert 'id="compartment-literowanie" class="button primary" disabled>Zaliteruj' in html
    assert 'link("compartment-literowanie",literateCompartment)' in js
    assert 'row.addEventListener("dblclick"' in js
    assert "beginCompartmentNameEdit(area)" in js
    assert 'id="compartment-name"' not in html
    assert 'id="compartment-rename"' not in html
    bulk=js[js.index("  async function applyBulkChanges(event)"):js.index("  function invalidateMovePreview()")]
    assert bulk.index('"/api/bulk/preview"')<bulk.index('"/api/bulk/apply"')
    assert "window.confirm" not in bulk
