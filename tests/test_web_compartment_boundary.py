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
    assert obj.fields["TX"]=="70a" and obj.fields["A1"]=="90"
    item=ws.editing_status()["sheetItems"][0]
    assert item["kind"]=="compartment" and item["text"]=="70a"
    assert item["fontSize"]==90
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


def test_dividing_line_creates_two_separate_areas_without_cutting_source():
    builder=(MapBuilder().object("5214","OUTSIDE",{"A2":"MARIANOW"},
              [(0,0),(100,0),(100,100),(0,100)])
        .object("5310","LEFT",{"A1":"1a"},[(10,10),(20,10),(20,20),(10,20)])
        .object("5310","RIGHT",{"A1":"2a"},[(70,10),(80,10),(80,20),(70,20)])
        .object("5310","CROSS",{"A1":"c"},[(45,30),(55,30),(55,40),(45,40)]))
    ws=setup(builder)
    initial=ws.export_copy(auth(ws)["document_token"])[1]
    initial_report=ws.compartment_areas(**auth(ws))
    assert len(initial_report["areas"])==1
    line(ws,[(50,0),(50,100)])
    changed=ws.export_copy(auth(ws)["document_token"])[1]
    report=ws.compartment_areas(**auth(ws))
    assert len(report["areas"])==2
    assert sorted(row["areaM2"] for row in report["areas"])==[5000,5000]
    assert [row["divisionIds"] for row in report["areas"]]==[["f1"],["f2"]]
    assert all(row["crossingIds"]==["f3"] for row in report["areas"])
    assert report["areas"][0]["bounds"]==[0,-50,100,0]
    assert report["areas"][1]["bounds"]==[0,-100,100,-50]
    before,after=GeoMap(initial),GeoMap(changed)
    for uid in ("OUTSIDE","LEFT","RIGHT","CROSS"):
        a,b=before.by_id[uid],after.by_id[uid]
        assert before.lines[a.start:a.end]==after.lines[b.start:b.end]
    assert not numbers(ws)


def test_t_junctions_partition_near_coincident_endpoints_but_do_not_bridge_real_gap():
    builder=MapBuilder().object("5214","OUTSIDE",{"A2":"Marianow"},
                         [(0,0),(100,0),(100,100),(0,100)])
    ws=setup(builder)
    # Representative millimetre discrepancy from a rounded imported MAP.
    line(ws,[(50,.003),(50,100)])
    report=ws.compartment_areas(**auth(ws))
    assert len(report["areas"])==2
    assert report["toleranceM"]==.005
    line(ws,[(50,50),(100,50)])
    report=ws.compartment_areas(**auth(ws))
    assert len(report["areas"])==3
    assert sorted(round(row["areaM2"]) for row in report["areas"])==[2500,2500,5000]
    assert ws._doc.objects[1].points[0].y==.003
    ws=setup(builder)
    line(ws,[(50,.01),(50,100)])
    assert len(ws.compartment_areas(**auth(ws))["areas"])==1


def test_select_each_area_for_editable_number_even_when_a2_is_ambiguous():
    import pytest
    ws=setup(MapBuilder().object("5214","OUTSIDE",{"A2":"Marianow"},
                         [(0,0),(100,0),(100,100),(0,100)]))
    result=line(ws,[(50,0),(50,100)],"70")
    assert result["compartmentNumberUid"] is None
    report=ws.compartment_areas(**auth(ws))
    assert len(report["areas"])==2
    assert all(row["suggestions"]==["70"] for row in report["areas"])
    old=auth(ws)
    first,second=[row["id"] for row in report["areas"]]
    ws.add_compartment_number(first,"70",**auth(ws))
    with pytest.raises(RuntimeError):
        ws.add_compartment_number(second,"71",**old)
    with pytest.raises(ValueError,match="już numer"):
        ws.add_compartment_number(first,"72",**auth(ws))
    ws.add_compartment_number(second,"71",**auth(ws))
    assert [row["numbers"] for row in ws.compartment_areas(**auth(ws))["areas"]]==[["70"],["71"]]
    assert len(ws.editing_status()["sheetItems"])==2
    assert {obj.fields["TX"] for obj in numbers(ws)}=={"70","71"}
    ws.step_history("undo",**auth(ws))
    assert [row["numbers"] for row in ws.compartment_areas(**auth(ws))["areas"]]==[["70"],[]]


def test_area_api_validates_revision_and_does_not_modify_source_on_read():
    from fastapi.testclient import TestClient
    from geostudio.web_app.server import create_app
    ws=setup(MapBuilder().object("5214","OUTSIDE",{},
                         [(0,0),(100,0),(100,100),(0,100)]))
    before=ws.export_copy(auth(ws)["document_token"])[1]
    app=create_app(ws)
    headers={"X-GeoStudio-Token":app.state.api_token}
    q={"documentToken":auth(ws)["document_token"],"revision":auth(ws)["revision"]}
    with TestClient(app) as c:
        assert c.get("/api/compartments",params=q).status_code==403
        response=c.get("/api/compartments",params=q,headers=headers)
        assert response.status_code==200,response.text
        assert response.json()["areas"][0]["areaM2"]==10000
        assert ws.export_copy(auth(ws)["document_token"])[1]==before
        bad={**q,"areaId":"area-999","text":"70"}
        assert c.post("/api/compartments/number",headers=headers,json=bad).status_code==400
        valid={**q,"areaId":"area-1","text":"70"}
        assert c.post("/api/compartments/number",headers=headers,json=valid).status_code==200
        assert c.get("/api/compartments",params=q,headers=headers).status_code==409


def test_moved_line_closes_partition_and_report_updates():
    ws=setup(MapBuilder().object("5214","OUTSIDE",{},
                     [(0,0),(100,0),(100,100),(0,100)]))
    result=line(ws,[(50,1),(50,100)])
    fid=result["createdIds"][0]
    old=ws.compartment_areas(**auth(ws))
    assert len(old["areas"])==1
    assert old["diagnostics"]["danglingSegments"]>0
    moved=ws.move_vertex(fid,0,50,0,shared=False,**auth(ws))
    assert moved["sourceCode"]=="5214"
    report=ws.compartment_areas(**auth(ws))
    assert len(report["areas"])==2
    assert report["diagnostics"]["boundaries"]==2
    assert report["diagnostics"]["danglingSegments"]==0
    assert sum(a["areaM2"] for a in report["areas"])==10000
    ws.step_history("undo",**auth(ws))
    assert len(ws.compartment_areas(**auth(ws))["areas"])==1


def test_tiny_rounding_sliver_belongs_to_single_area_not_crossing():
    ws=setup(MapBuilder().object("5214","OUTSIDE",{},
                      [(0,0),(100,0),(100,100),(0,100)])
        .object("5214","DIVIDER",{},[(50,0),(50,100)],closed=False)
        .object("5310","ALMOST",{"A1":"a"},[(40,20),(50.003,20),(50.003,40),(40,40)])
        .object("5310","CROSS",{"A1":"b"},[(49,60),(51,60),(51,80),(49,80)]))
    report=ws.compartment_areas(**auth(ws))
    assert len(report["areas"])==2
    assert report["areas"][0]["divisionIds"]==["f2"]
    assert report["areas"][1]["divisionIds"]==[]
    assert all(row["crossingIds"]==["f3"] for row in report["areas"])


def _assignment_workspace():
    return setup(MapBuilder().object("5214","OUTSIDE",{},
                     [(0,0),(100,0),(100,100),(0,100)])
        .object("5214","DIVIDER",{},[(50,0),(50,100)],closed=False)
        .object("5310","OLD",{"A1":"2fx","A2":"keep","A6":"9a"},[(1,1),(8,1),(8,8),(1,8)])
        .object("5310","EMPTY",{"A1":""},[(10,1),(18,1),(18,8),(10,8)])
        .object("5310","MISSING",{"A2":"x"},[(20,1),(28,1),(28,8),(20,8)])
        .object("5310","ALREADY",{"A1":"70g"},[(30,1),(38,1),(38,8),(30,8)])
        .object("5310","RIGHT",{"A1":"71"},[(70,1),(80,1),(80,8),(70,8)])
        .object("5310","CROSS",{"A1":"5a"},[(49,30),(51,30),(51,40),(49,40)])
        .object("6900","NUM",{"TX":"70","A1":"12"},[(10,49),(10,51)],closed=False))


def test_assign_a1_only_inside_area_preserves_letters_and_native_other_records():
    ws=_assignment_workspace()
    before=ws.export_copy(auth(ws)["document_token"])[1]
    report=ws.compartment_areas(**auth(ws))
    assert report["areas"][0]["a1Numbers"]=={"2":1,"70":1}
    assert report["areas"][0]["a1Missing"]==2
    assert report["areas"][0]["numbers"]==["70"]
    preview=ws.preview_compartment_a1("area-1","70",True,**auth(ws))
    assert (preview["selected"],preview["changedObjects"],preview["alreadyEqual"],
            preview["addedFields"],preview["crossingSkipped"])==(4,3,1,1,1)
    assert preview["samples"]==[{"before":"2fx","after":"70fx"},
                                {"before":"","after":"70"},{"before":"","after":"70"}]
    assert ws.export_copy(auth(ws)["document_token"])[1]==before
    result=ws.apply_compartment_a1(preview["previewKey"],**auth(ws))
    assert result["changedObjects"]==3
    after=ws.export_copy(auth(ws)["document_token"])[1]
    a,b=GeoMap(before),GeoMap(after)
    assert b.checksum_valid
    assert {uid:b.by_id[uid].fields["A1"] for uid in ("OLD","EMPTY","MISSING","ALREADY")}=={
        "OLD":"70fx","EMPTY":"70","MISSING":"70","ALREADY":"70g"}
    for uid in ("OUTSIDE","DIVIDER","ALREADY","RIGHT","CROSS","NUM"):
        x,y=a.by_id[uid],b.by_id[uid]
        assert a.lines[x.start:x.end]==b.lines[y.start:y.end]
    for uid in ("OLD","EMPTY","MISSING"):
        x,y=a.by_id[uid],b.by_id[uid]
        assert [(p.x,p.y,p.point_type) for p in x.points]==[(p.x,p.y,p.point_type) for p in y.points]
        assert {k:v for k,v in x.fields.items() if k!="A1"}=={k:v for k,v in y.fields.items() if k!="A1"}
    assert ws.compartment_areas(**auth(ws))["areas"][0]["a1Numbers"]=={"70":4}
    ws.step_history("undo",**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==before
    ws.step_history("redo",**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==after


def test_assign_bare_numbers_then_literate_and_reject_stale_preview():
    import pytest
    ws=_assignment_workspace()
    original=auth(ws)
    preview=ws.preview_compartment_a1("area-1","70",False,**original)
    assert preview["changedObjects"]==4
    next_preview=ws.preview_compartment_a1("area-2","71",True,**original)
    with pytest.raises(RuntimeError):
        ws.apply_compartment_a1(preview["previewKey"],**original)
    assert not next_preview["canApply"]
    preview=ws.preview_compartment_a1("area-1","70",False,**original)
    ws.apply_compartment_a1(preview["previewKey"],**original)
    with pytest.raises(RuntimeError):
        ws.apply_compartment_a1(preview["previewKey"],**original)
    for uid in ("OLD","EMPTY","MISSING","ALREADY"):
        assert ws._doc.by_id[uid].fields["A1"]=="70"
    lit=ws.preview_literation(1.0,**auth(ws))
    assert {r["oddzial"] for r in lit["rows"] if r["uid"] in ("OLD","EMPTY","MISSING","ALREADY")}=={"70"}
    assert len({r["after"] for r in lit["rows"] if r["uid"] in ("OLD","EMPTY","MISSING","ALREADY")})==4


def test_assignment_validates_number_and_ambiguous_native_records():
    import pytest
    ws=_assignment_workspace()
    before=ws.export_copy(auth(ws)["document_token"])[1]
    for value in ("70a","",None,70,"7 0","1"*129):
        with pytest.raises(ValueError):
            ws.preview_compartment_a1("area-1",value,True,**auth(ws))
    with pytest.raises(ValueError):
        ws.preview_compartment_a1("area-1","70","yes",**auth(ws))
    with pytest.raises(ValueError):
        ws.preview_compartment_a1("area-999","70",True,**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==before


def test_assignment_api_requires_token_preview_and_current_revision():
    from fastapi.testclient import TestClient
    from geostudio.web_app.server import create_app
    ws=_assignment_workspace()
    app=create_app(ws)
    headers={"X-GeoStudio-Token":app.state.api_token}
    q={"documentToken":auth(ws)["document_token"],"revision":auth(ws)["revision"]}
    with TestClient(app) as c:
        body={**q,"areaId":"area-1","number":"70","preserveLetters":True}
        url="/api/compartments/a1/"
        assert c.post(url+"preview",json=body).status_code==403
        assert c.post(url+"apply",headers=headers,json={**q,"previewKey":"fake"}).status_code==409
        p=c.post(url+"preview",headers=headers,json=body)
        assert p.status_code==200,p.text
        apply={**q,"previewKey":p.json()["previewKey"]}
        r=c.post(url+"apply",headers=headers,json=apply)
        assert r.status_code==200,r.text
        assert r.json()["changedObjects"]==3
        assert c.post(url+"apply",headers=headers,json=apply).status_code==409
