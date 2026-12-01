"""Closed 5214 boundaries produce native, independently editable 6900 labels."""
from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.data import PreviewWorkspace
from shapely.geometry import Point, Polygon


def auth(ws):
    s=ws.editing_status()
    return dict(document_token=s["documentToken"],revision=s["revision"])


def setup(builder=None):
    ws=PreviewWorkspace()
    ws.load_map((builder or MapBuilder().object()).build(),"boundaries.MAP")
    return ws


def line(ws,points,number=None):
    op=dict(action="create_line",code="5214",points=[list(p) for p in points],
            fields={"A2":number} if number is not None else {})
    preview=ws.preview_geometry_operation(op,**auth(ws))
    return ws.apply_geometry_operation(op,preview_key=preview["previewKey"],**auth(ws))


def numbers(ws):
    return [o for o in ws._doc.objects if o.code=="6900"]


def test_closed_boundary_creates_one_native_editable_number_and_undo():
    ws=setup()
    start=ws.export_copy(auth(ws)["document_token"])[1]
    result=line(ws,[(0,0),(100,0),(100,100),(0,100),(0,0)],"70a")
    assert result["compartmentNumberUid"]
    assert len(result["createdIds"])==1
    obj=numbers(ws)[0]
    assert obj.fields["TX"]=="70a" and obj.fields["A1"]=="12"
    item=ws.editing_status()["sheetItems"][0]
    assert item["kind"]=="compartment" and item["text"]=="70a"
    assert result["sheetGroups"][item["id"]]==[obj.uid]
    center=Point(-item["y"]-item["h"]/2,item["x"]+item["w"]/2)
    assert Polygon([(0,0),(100,0),(100,100),(0,100)]).contains(center)
    raw=ws.export_copy(auth(ws)["document_token"])[1]
    assert GeoMap(raw).checksum_valid
    reopened=PreviewWorkspace()
    reopened.load_map(raw,"boundaries.MAP")
    reopened.set_visual_sidecar(ws.export_visual_sidecar(raw))
    assert reopened.editing_status()["sheetItems"]==[item]
    ws.step_history("undo",**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==start
    assert not ws.editing_status()["sheetItems"]
    ws.step_history("redo",**auth(ws))
    assert ws.editing_status()["sheetItems"]==[item]
    updated={**item,"text":"71","fontSize":18}
    ws.set_sheet_items([updated],**auth(ws))
    assert numbers(ws)[0].fields["TX"]=="71" and numbers(ws)[0].fields["A1"]=="18"


def test_multisegment_boundary_waits_for_real_closure_and_infers_a2():
    ws=setup()
    line(ws,[(0,0),(100,0),(100,100)],"12")
    assert not numbers(ws)
    line(ws,[(100,100),(0,100),(0,0.01)])
    assert not numbers(ws)
    result=line(ws,[(0,0.01),(0,0)])
    assert result["compartmentNumberUid"]
    assert [o.fields["TX"] for o in numbers(ws)]==["12"]


def test_a2_can_be_entered_later_and_existing_number_is_not_overwritten():
    ws=setup()
    result=line(ws,[(0,0),(100,0),(100,100),(0,100),(0,0)])
    fid=result["createdIds"][0]
    assert "A2" in ws.details(fid)["editableFields"]
    assert not numbers(ws)
    result=ws.edit_fields(fid,{"A2":"70"},**auth(ws))
    assert result["compartmentNumberUid"]
    uid=numbers(ws)[0].uid
    result=ws.edit_fields(fid,{"A2":"71"},**auth(ws))
    assert not result["compartmentNumberUid"]
    assert [o.uid for o in numbers(ws)]==[uid]
    assert numbers(ws)[0].fields["TX"]=="70"


def test_conflicting_numbers_open_or_named_boundaries_never_guess():
    ws=setup()
    line(ws,[(0,0),(100,0),(100,100)],"12")
    result=line(ws,[(100,100),(0,100),(0,0)],"13")
    assert not result["compartmentNumberUid"]
    assert not numbers(ws)
    ws=setup()
    line(ws,[(0,0),(100,0),(100,100),(0,100),(0,0)],"Marianow")
    assert not numbers(ws)


def test_native_existing_number_in_face_blocks_duplicates():
    ws=setup(MapBuilder().object("6900","OLD",{"A1":"70.0","TX":"3"},
                                   [(50,49),(50,51)],closed=False))
    result=line(ws,[(0,0),(100,0),(100,100),(0,100),(0,0)],"3")
    assert not result["compartmentNumberUid"]
    assert [o.uid for o in numbers(ws)]==["OLD"]
    assert not ws.editing_status()["sheetItems"]
