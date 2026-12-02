import pytest
from shapely.geometry import Polygon
from fastapi.testclient import TestClient
from conftest import MapBuilder
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app


def auth(ws):
    s=ws.editing_status()
    return dict(document_token=s["documentToken"],revision=s["revision"])


def workspace(builder):
    ws=PreviewWorkspace()
    ws.load_map(builder.build(),"digitizing.MAP")
    return ws


def line(builder,uid,points,code="5214"):
    return builder.object(code,uid,{},points,closed=False)


def test_boundary_open_and_closed_exact_native_vertices():
    ws=workspace(line(MapBuilder(),"L",[(0,0),(10,0),(10,10),(20,10)]))
    report=ws.digitize_boundary([2,0],[18,10],["f0"],.1,True,**auth(ws))
    assert report["paths"][0]["points"]==[[2,0],[10,0],[10,10],[18,10]]
    assert ws.editing_status()["revision"]==0
    with pytest.raises(ValueError):
        ws.digitize_boundary([2,1],[18,10],["f0"],2,True,**auth(ws))
    ws=workspace(MapBuilder().object("5310","P",{},[(0,0),(10,0),(10,10),(0,10)]))
    paths=ws.digitize_boundary([2,0],[10,8],["f0"],.1,True,**auth(ws))["paths"]
    assert len(paths)==2
    assert paths[0]["points"]==[[2,0],[10,0],[10,8]]
    assert paths[1]["points"]==[[2,0],[0,0],[0,10],[10,10],[10,8]]


def test_fill_uses_exact_intersections_and_preserves_existing_records():
    builder=MapBuilder()
    line(builder,"A",[(0,-5),(0,15)])
    line(builder,"B",[(-5,10),(15,10)],"5216") # open 5216 not a parcel
    line(builder,"C",[(10,-5),(10,15)])
    line(builder,"D",[(-5,0),(15,0)])
    line(builder,"E",[(-5,10),(15,10)])
    ws=workspace(builder)
    before=ws.export_copy(auth(ws)["document_token"])[1]
    result=ws.digitize_empty([5,5],["5310","5214"],**auth(ws))
    assert result["areaM2"]==100
    assert Polygon(result["points"]).equals(Polygon([(0,0),(0,10),(10,10),(10,0)]))
    assert ws.export_copy(auth(ws)["document_token"])[1]==before
    op={"action":"create","code":"5310","points":result["points"],"fields":{},
        "mergeSameA1":False,"cutContained":False}
    preview=ws.preview_object_operation(op,**auth(ws))
    created=ws.apply_object_operation(op,preview_key=preview["previewKey"],**auth(ws))
    assert len(created["createdIds"])==1
    with pytest.raises(ValueError,match="już zajęte"):
        ws.digitize_empty([5,5],["5310","5214"],**auth(ws))
    ws.step_history("undo",**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==before


def test_empty_face_rejects_open_and_holes_and_optional_parcels():
    ws=workspace(line(MapBuilder(),"A",[(0,0),(10,0),(10,10),(0,10),(0,.1)]))
    with pytest.raises(ValueError,match="zamkniętego"):
        ws.digitize_empty([5,5],["5310","5214"],**auth(ws))
    ws=workspace(MapBuilder().object("5216","P",{},[(0,0),(10,0),(10,10),(0,10)]))
    with pytest.raises(ValueError):
        ws.digitize_empty([5,5],["5310","5214"],**auth(ws))
    assert ws.digitize_empty([5,5],["5310","5216"],**auth(ws))["areaM2"]==100
    ws=workspace(MapBuilder().object("5214","OUT",{},[(0,0),(10,0),(10,10),(0,10)])
        .object("5310","ISLAND",{},[(2,2),(4,2),(4,4),(2,4)]))
    with pytest.raises(ValueError,match="otwor"):
        ws.digitize_empty([7,7],["5310","5214"],**auth(ws))


def test_quick_compartment_a1_is_exact_and_never_merges_same_number():
    ws=workspace(MapBuilder().object("5214","OUT",{"A2":"70"},[(0,0),(100,0),(100,100),(0,100)]))
    for x in (10,30):
        op={"action":"create","code":"5310","points":[[x,10],[x+5,10],[x+5,15],[x,15]],
            "fields":{},"autoCompartmentA1":True,"mergeSameA1":False,"cutContained":True}
        preview=ws.preview_object_operation(op,**auth(ws))
        assert preview["assignedA1"]=="70"
        ws.apply_object_operation(op,preview_key=preview["previewKey"],**auth(ws))
    divisions=[o for o in ws._doc.objects if o.code=="5310"]
    assert len(divisions)==2 and all(o.fields["A1"]=="70" for o in divisions)
    bad={**op,"points":[[95,10],[105,10],[105,15],[95,15]]}
    with pytest.raises(ValueError,match="jednoznacznego"):
        ws.preview_object_operation(bad,**auth(ws))
    with pytest.raises(ValueError):
        ws.preview_object_operation({**bad,"mergeSameA1":True},**auth(ws))


def test_digitizing_api_auth_and_revision():
    ws=workspace(MapBuilder().object("5214","OUT",{},[(0,0),(10,0),(10,10),(0,10)]))
    app=create_app(ws)
    with TestClient(app) as c:
        headers={"X-GeoStudio-Token":app.state.api_token}
        q={"documentToken":auth(ws)["document_token"],"revision":0,
           "point":[5,5],"codes":["5310","5214"]}
        assert c.post("/api/digitize/empty",json=q).status_code==403
        assert c.post("/api/digitize/empty",json={**q,"revision":1},headers=headers).status_code==409
        r=c.post("/api/digitize/empty",json=q,headers=headers)
        assert r.status_code==200,r.text
        assert r.json()["areaM2"]==100
        assert ws.editing_status()["revision"]==0
