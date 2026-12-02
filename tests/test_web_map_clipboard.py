"""Copy all native geometry types without writing or relying on live selection."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app


def source():
    return (MapBuilder().object("5310","AREA",{"A1":"70a"},[(1,1),(3,1),(3,3),(1,3)])
            .object("5214","LINE",{"A2":"70"},[(5,1),(8,4)],closed=False)
            .object("1246","POINT",{},[(10,5)],closed=False)
            .object("6900","TEXT",{"TX":"70","A1":"90"},[(11,5),(12,5)],closed=False)
            .build())


def auth(ws):
    status=ws.editing_status()
    return dict(document_token=status["documentToken"],revision=status["revision"])


@pytest.fixture
def ws():
    w=PreviewWorkspace();w.load_map(source(),"test.MAP")
    return w


def raw(ws):
    return ws.export_copy(auth(ws)["document_token"])[1]


def test_copy_all_types_and_repeat_paste_preserves_originals(ws):
    original=raw(ws)
    copied=ws.copy_map_objects(["f0","f1","f2","f3"],**auth(ws))
    assert copied["selected"]==4 and not ws.editing_status()["dirty"]
    assert raw(ws)==original
    key=copied["clipboardKey"]
    # Original center (6.5,3); target (106.5,203) => +100,+200.
    result=ws.paste_map_objects(key,106.5,203,**auth(ws))
    assert len(result["createdIds"])==4
    after=GeoMap(raw(ws));before=GeoMap(original)
    assert after.checksum_valid
    for old,new in zip(before.objects,after.objects[4:]):
        assert old.uid!=new.uid and old.code==new.code
        assert {k:v for k,v in old.fields.items() if k!="ID"}=={k:v for k,v in new.fields.items() if k!="ID"}
        assert [(p.x+100,p.y+200,p.point_type) for p in old.points]==[(p.x,p.y,p.point_type) for p in new.points]
        a=after.by_id[old.uid]
        assert before.lines[old.start:old.end]==after.lines[a.start:a.end]
    result2=ws.paste_map_objects(key,206.5,303,**auth(ws))
    assert not set(result2["createdUids"])&set(result["createdUids"])
    ws.step_history("undo",**auth(ws));assert len(ws._doc.objects)==8
    ws.step_history("undo",**auth(ws));assert raw(ws)==original


def test_snapshot_survives_edits_and_rejects_stale_document(ws):
    key=ws.copy_map_objects(["f1"],**auth(ws))["clipboardKey"]
    previous=auth(ws)
    ws.edit_fields("f1",{"A2":"99"},**auth(ws))
    with pytest.raises(RuntimeError):
        ws.paste_map_objects(key,20,20,**previous)
    result=ws.paste_map_objects(key,20,20,**auth(ws))
    assert ws._doc.by_id[result["createdUids"][0]].fields["A2"]=="70"
    ws.load_map(source(),"other.MAP")
    with pytest.raises(RuntimeError):
        ws.paste_map_objects(key,20,20,**auth(ws))


def test_api_is_scoped_and_validates_revision():
    app=create_app()
    with TestClient(app) as c:
        headers={"X-GeoStudio-Token":app.state.api_token}
        status=c.post("/api/map",content=source(),headers={**headers,"X-Map-Name":"test.MAP"}).json()
        body={"documentToken":status["documentToken"],"revision":status["revision"]}
        url="/api/clipboard/"
        assert c.post(url+"copy",json={**body,"ids":["f1"]}).status_code==403
        copy=c.post(url+"copy",headers=headers,json={**body,"ids":["f1"]})
        assert copy.status_code==200,copy.text
        paste={**body,"clipboardKey":copy.json()["clipboardKey"],"x":50,"y":60}
        r=c.post(url+"paste",headers=headers,json=paste)
        assert r.status_code==200,r.text
        assert c.post(url+"paste",headers=headers,json=paste).status_code==409


def test_shortcuts_leave_native_text_and_dialogs_alone():
    js=(Path(__file__).resolve().parents[1]/"geostudio/web_app/static/map.js").read_text("utf-8")
    assert 'action==="copy"&&state.tool==="select"' in js
    assert 'action==="paste"&&state.tool==="select"' in js
    assert 'selectedObjectIds().length&&!window.getSelection()?.toString()' in js
    assert 'state.mapClipboard?.token===state.edit?.documentToken' in js
    assert 'shortcutModalOpen()||typing||ev.target.isContentEditable' in js
    assert 'clipboardTarget={...world,token:state.edit.documentToken}' in js
