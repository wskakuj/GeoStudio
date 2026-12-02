"""Object operations stage 5B: copy, delete, create, history and MAP safety."""
from __future__ import annotations


import pytest
from fastapi.testclient import TestClient

from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.native_picker import NativeMapPicker
from geostudio.web_app.server import create_app


def source():
    return (MapBuilder(ext=(5000, 0, 0, 100, 100))
        .raw(";# unknown record before objects")
        .object("5310", "A", {"A1":"Dom", "A2":"Łąka"},
                [(0,0),(0,10),(10,10),(10,0)])
        .object("5310", "B", {"A1":"Garaż"},
                [(20,0),(20,10),(30,10),(30,0)])
        .object("5230", "R", {"A1":"dr"},
                [(0,20),(0,30),(10,30),(10,20)])
        .build())


@pytest.fixture
def ws():
    w=PreviewWorkspace()
    w.load_map(source(),"MOKRA WIEŚ.MAP")
    return w


def auth(w):
    d=w.editing_status()
    return {"document_token":d["documentToken"],"revision":d["revision"]}


def change(w,operation):
    report=w.preview_object_operation(operation,**auth(w))
    return w.apply_object_operation(
        operation,preview_key=report["previewKey"],**auth(w))


def objlines(doc,uid):
    obj=doc.by_id[uid]
    return doc.lines[obj.start:obj.end]


def test_copy_preserves_native_records_and_unique_ids_and_undo(ws):
    original=source()
    result=change(ws,{"action":"copy","ids":["f0","f1"],"dx":0,"dy":40})
    assert result["changed"] and len(result["createdUids"])==2
    assert len(set(result["createdUids"]))==2
    after=GeoMap(ws.export_copy(auth(ws)["document_token"])[1])
    before=GeoMap(original)
    assert after.checksum_valid
    for uid in ("A","B","R"):
        assert objlines(before,uid)==objlines(after,uid)
    for original_uid,new_uid in zip(("A","B"),result["createdUids"]):
        a=before.by_id[original_uid]
        b=after.by_id[new_uid]
        assert b.code==a.code and b.style==a.style and b.fields["A1"]==a.fields["A1"]
        assert b.points[0].x==a.points[0].x
        assert b.points[0].y==a.points[0].y+40
    ws.step_history("undo",**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==original
    ws.step_history("redo",**auth(ws))
    assert set(result["createdUids"])<=set(
        GeoMap(ws.export_copy(auth(ws)["document_token"])[1]).by_id)


def test_copy_overlaps_as_reversible_overlay_without_changing_original(ws):
    original=ws.export_copy(auth(ws)["document_token"])[1]
    operation={"action":"copy","ids":["f0"],"dx":1,"dy":0}
    report=ws.preview_object_operation(operation,**auth(ws))
    assert report["canApply"]
    result=ws.apply_object_operation(operation,preview_key=report["previewKey"],**auth(ws))
    assert len(result["createdUids"])==1
    after=GeoMap(ws.export_copy(auth(ws)["document_token"])[1])
    assert objlines(after,"A")==objlines(GeoMap(original),"A")
    assert ws.editing_status()["hasReversibleMasks"]


def test_delete_exact_selection_and_restore(ws):
    original=source()
    report=change(ws,{"action":"delete","ids":["f0"]})
    assert report["changed"]
    doc=GeoMap(ws.export_copy(auth(ws)["document_token"])[1])
    before=GeoMap(original)
    assert "A" not in doc.by_id
    for uid in ("B","R"):
        assert objlines(doc,uid)==objlines(before,uid)
    ws.step_history("undo",**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==original
    ws.step_history("redo",**auth(ws))
    assert "A" not in GeoMap(ws.export_copy(auth(ws)["document_token"])[1]).by_id


def test_create_closed_polygon_with_polish_attributes(ws):
    result=change(ws,{"action":"create","code":"5310",
                      "points":[[60,0],[60,10],[70,10],[70,0]],
                      "fields":{"A1":"Żółć","A2":"Gospodarczy"}})
    assert len(result["createdUids"])==1
    raw=ws.export_copy(auth(ws)["document_token"])[1]
    doc=GeoMap(raw)
    assert doc.checksum_valid and doc.declared_lines==len(doc.lines)
    obj=doc.by_id[result["createdUids"][0]]
    assert obj.is_closed and len(obj.points)==5
    assert obj.fields["A1"]=="Żółć"
    assert obj.fields["A2"]=="Gospodarczy"
    ws.step_history("undo",**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==source()


def test_create_same_code_overlap_and_stale_preview_rejected(ws):
    operation={"action":"create","code":"5310",
               "points":[[0,0],[0,8],[8,8],[8,0]],"fields":{}}
    with pytest.raises(ValueError,match="nakłada"):
        ws.preview_object_operation(operation,**auth(ws))
    operation["points"]=[[60,0],[60,10],[70,10],[70,0]]
    plan=ws.preview_object_operation(operation,**auth(ws))
    with pytest.raises(RuntimeError):
        ws.apply_object_operation(
            {**operation,"code":"5230"},preview_key=plan["previewKey"],**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==source()


def test_http_object_preview_apply_auth_and_checksum():
    app=create_app()
    with TestClient(app) as c:
        headers={"X-GeoStudio-Token":app.state.api_token}
        opened=c.post("/api/map",content=source(),headers={
            **headers,"X-Map-Name":"test.MAP"}).json()
        payload={"documentToken":opened["documentToken"],"revision":0,
                 "operation":{"action":"copy","ids":["f0"],"dx":0,"dy":40}}
        assert c.post("/api/objects/preview",json=payload).status_code==403
        preview=c.post("/api/objects/preview",json=payload,headers=headers)
        assert preview.status_code==200,preview.text
        result=c.post("/api/objects/apply",headers=headers,json={
            **payload,"previewKey":preview.json()["previewKey"]})
        assert result.status_code==200,result.text
        assert len(result.json()["createdUids"])==1
        assert c.post("/api/objects/apply",headers=headers,json={
            **payload,"previewKey":preview.json()["previewKey"]}).status_code==409
        saved=c.get("/api/export/map",headers=headers,
                    params={"documentToken":opened["documentToken"]})
        assert GeoMap(saved.content).checksum_valid


def test_native_save_as_writes_to_explicit_path(tmp_path,monkeypatch,ws):
    destination=tmp_path/"MOKRA WIEŚ_GeoStudio2_kopia.MAP"
    def choose(operation, **kwargs):
        assert operation == "save"
        return str(destination)
    monkeypatch.setattr("geostudio.web_app.native_picker.run_dialog", choose)
    picker=NativeMapPicker(ws,settings=tmp_path/"settings.json")
    result=picker.save_map()
    assert not result["cancelled"] and result["path"]==str(destination)
    assert GeoMap(destination.read_bytes()).checksum_valid
    # Native Save As normalizes winding without touching the open original.
    assert ws.export_copy(ws.editing_status()["documentToken"])[1]==source()
    output=GeoMap(destination.read_bytes())
    assert [(p.x,p.y) for p in output.by_id["A"].points]!=[
        (p.x,p.y) for p in GeoMap(source()).by_id["A"].points]
    assert output.by_id["A"].area_m2==GeoMap(source()).by_id["A"].area_m2
    assert output.checksum_valid


def test_ui_has_object_tools_and_actions():
    from pathlib import Path
    folder=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(folder/"index.html").read_text(encoding="utf-8")
    js=(folder/"map.js").read_text(encoding="utf-8")
    for part in ("tool-copy","tool-delete-objects","tool-new-polygon",
                 "copy-dialog","create-dialog","copy-preview","copy-apply",
                 "create-preview","create-apply"):
        assert 'id="'+part+'"' in html
    assert "/api/objects/preview" in js and "/api/objects/apply" in js
    assert "function drawDraftPolygon" in js

def enclave(points=None, *, code="5310", fields=None, merge=True):
    return {"action":"create","code":code,
            "points":points if points is not None else [[2,2],[2,4],[4,4],[4,2]],
            "fields":fields if fields is not None else {"A1":"Enklawa","A2":"Ls"},
            "cutContained":True,"mergeSameA1":merge}


def test_draw_enclave_creates_native_hole_and_keeps_other_records(ws):
    from geostudio.geomap import POINT_RE
    from geostudio.web_app.geometry_6a import geometry_of
    operation=enclave()
    original=ws.export_copy(auth(ws)["document_token"])[1]
    report=ws.preview_object_operation(operation,**auth(ws))
    assert report["cutParent"]=={"uid":"A","areaBeforeM2":100.0,
                                  "areaAfterM2":96.0,"holeAreaM2":4.0}
    assert ws.export_copy(auth(ws)["document_token"])[1]==original
    outcome=ws.apply_object_operation(operation,preview_key=report["previewKey"],**auth(ws))
    assert outcome["cutParent"]==report["cutParent"]
    assert outcome["mergedSameA1"]==0
    uid=outcome["createdUids"][0]
    saved=ws.export_copy(auth(ws)["document_token"])[1]
    doc=GeoMap(saved)
    before=GeoMap(original)
    assert doc.checksum_valid and doc.declared_lines==len(doc.lines)
    assert set(doc.by_id)=={"A","B","R",uid}
    parent,child=doc.by_id["A"],doc.by_id[uid]
    assert parent.fields==before.by_id["A"].fields
    assert parent.style==before.by_id["A"].style
    assert child.fields["A1"]=="Enklawa" and child.fields["A2"]=="Ls"
    assert parent.area_m2==pytest.approx(96)
    assert child.area_m2==pytest.approx(4)
    shape,inside=geometry_of(parent),geometry_of(child)
    assert len(shape.interiors)==1 and shape.intersection(inside).area==0
    assert shape.union(inside).equals(geometry_of(before.by_id["A"]))
    assert any(p.point_type==0 for p in parent.points)
    for name in ("B","R"):
        assert objlines(doc,name)==objlines(before,name)
    def non_p(lines):
        return [line for line in lines if not POINT_RE.match(line.rstrip(b'\r\n'))]
    assert non_p(objlines(doc,"A"))==non_p(objlines(before,"A"))
    assert ws.details("f0")["areaM2"]==pytest.approx(96)
    reopened=PreviewWorkspace()
    reopened.load_map(saved,"reopened.MAP")
    assert reopened.details("f0")["areaM2"]==pytest.approx(96)
    assert reopened.details(outcome["createdIds"][0])["areaM2"]==pytest.approx(4)
    features=reopened.viewport((-100,-100,100,100))["features"]
    outer=next(f for f in features if f["sourceUid"]=="A")
    assert len(outer["geometry"])==2 and outer["visibleAreaM2"]==pytest.approx(96)
    ws.step_history("undo",**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==original
    ws.step_history("redo",**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==saved


def test_several_enclaves_and_enclave_inside_enclave_remain_separate(ws):
    from geostudio.web_app.geometry_6a import geometry_of
    # Even same A1 with merge checked is a new, independent enclave.
    first=change(ws,enclave(fields={"A1":"Dom","A2":"oddzielny"}))
    assert first["mergedSameA1"]==0
    first_uid=first["createdUids"][0]
    second=change(ws,enclave([[6,6],[6,8],[8,8],[8,6]]))
    second_uid=second["createdUids"][0]
    nested=change(ws,enclave([[2.5,2.5],[2.5,3.5],[3.5,3.5],[3.5,2.5]]))
    assert nested["cutParent"]["uid"]==first_uid
    doc=GeoMap(ws.export_copy(auth(ws)["document_token"])[1])
    ids=["A",first_uid,second_uid,nested["createdUids"][0]]
    shapes=[geometry_of(doc.by_id[uid]) for uid in ids]
    assert [s.area for s in shapes]==pytest.approx([92,3,4,1])
    assert len(shapes[0].interiors)==2
    assert len(shapes[1].interiors)==1
    for i,shape in enumerate(shapes):
        for other in shapes[:i]:
            assert shape.intersection(other).area==0
    from shapely.ops import unary_union
    assert unary_union(shapes).equals(geometry_of(GeoMap(source()).by_id["A"]))


@pytest.mark.parametrize("points",[
    [[0,0],[0,10],[10,10],[10,0]],   # duplicate
    [[0,2],[0,4],[4,4],[4,2]],      # touches parent edge
    [[8,8],[8,12],[12,12],[12,8]],  # crosses parent edge
    [[-1,-1],[-1,11],[11,11],[11,-1]], # surrounds existing polygon
])
def test_enclave_flag_does_not_allow_other_overlaps(ws,points):
    original=ws.export_copy(auth(ws)["document_token"])[1]
    with pytest.raises(ValueError,match="nakłada"):
        ws.preview_object_operation(enclave(points),**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==original


def test_different_code_does_not_cut_parent(ws):
    result=change(ws,enclave(code="5216",merge=False))
    assert "cutParent" not in result
    doc=GeoMap(ws.export_copy(auth(ws)["document_token"])[1])
    assert objlines(doc,"A")==objlines(GeoMap(source()),"A")
    assert doc.by_id["A"].area_m2==100


def test_enclave_in_ambiguous_overlapping_parents_is_rejected(ws):
    change(ws,{"action":"copy","ids":["f0"],"dx":1,"dy":1})
    original=ws.export_copy(auth(ws)["document_token"])[1]
    with pytest.raises(ValueError,match="kilku"):
        ws.preview_object_operation(enclave(),**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==original


def test_manual_enclave_cannot_enable_raster_overlap_clipping(ws):
    with pytest.raises(ValueError,match="ręcznie"):
        ws.preview_object_operation({**enclave(),"clipRasterOverlap":True},**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==source()


def test_manual_drawing_sends_cut_flag_but_raster_trace_does_not():
    from pathlib import Path
    script=(Path(__file__).resolve().parents[1]/"geostudio/web_app/static/map.js").read_text("utf-8")
    manual=script[script.index("  function objectOperation("):script.index("  function invalidateObjectPreview(")]
    assert "cutContained:!state.fillDraft" in manual
    assert "cutContained:!fill" in script
    assert "mergeSameA1:!state.fillDraft" in manual
    assert "clipRasterOverlap:true" in script
