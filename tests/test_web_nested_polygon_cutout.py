"""Native hole creation by manual drawing, without changing raster tracing."""
from pathlib import Path

import pytest
from shapely.geometry import Polygon
from conftest import MapBuilder
from geostudio.geomap import GeoMap, POINT_RE
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.geometry_6a import geometry_of


OUTER=[(0,0),(0,100),(100,100),(100,0)]
INNER=[(20,20),(20,40),(40,40),(40,20)]


def ctx(ws):
    status=ws.editing_status()
    return dict(document_token=status["documentToken"],revision=status["revision"])


def exported(ws):
    return ws.export_copy(ctx(ws)["document_token"])[1]


def create(code="5310",points=INNER,**options):
    return {"action":"create","code":code,"points":[list(p) for p in points],
            "fields":{"A1":"a","A2":"Nowy"},**options}


def apply(ws,op):
    plan=ws.preview_object_operation(op,**ctx(ws))
    return ws.apply_object_operation(op,preview_key=plan["previewKey"],**ctx(ws))


def setup_map(code="5310",extra=False):
    builder=(MapBuilder().object(code,"parent",{"A1":"a","A2":"Stary","A4":"10000"},OUTER)
             .object("5230" if code!="5230" else "5310","foreign",{"A1":"obcy"},OUTER)
             .object(code,"neighbor",{},[(100,0),(100,100),(200,100),(200,0)]))
    if extra:
        builder.object(code,"ambiguous",{},[(10,10),(10,60),(60,60),(60,10)])
    raw=builder.build()
    ws=PreviewWorkspace()
    ws.load_map(raw,"test.MAP")
    return ws,raw


def records(doc,uid,*,without_p=False):
    obj=doc.by_id[uid]
    return [line for line in doc.lines[obj.start:obj.end]
            if not without_p or not POINT_RE.match(line.rstrip(b'\r\n'))]


@pytest.mark.parametrize("code",["5310","5216","5220","5230"])
def test_nested_cutout_persists_in_native_map_and_undo(code):
    ws,raw=setup_map(code)
    op=create(code,cutContainedPolygon=True,mergeSameA1=True)
    preview=ws.preview_object_operation(op,**ctx(ws))
    assert preview["nestedCutout"]=={"parentUid":"parent","beforeAreaM2":10000,
                                    "afterAreaM2":9600,"cutAreaM2":400,"metadataWarning":True}
    assert exported(ws)==raw
    result=ws.apply_object_operation(op,preview_key=preview["previewKey"],**ctx(ws))
    assert result["nestedCutout"]==preview["nestedCutout"]
    assert result["mergedSameA1"]==0 and len(result["createdUids"])==1
    uid=result["createdUids"][0]
    saved=exported(ws)
    before,doc=GeoMap(raw),GeoMap(saved)
    parent,child=doc.by_id["parent"],doc.by_id[uid]
    assert doc.checksum_valid and doc.declared_lines==len(doc.lines)
    assert parent.is_closed and len(parent.display_parts)==2
    assert any(p.point_type==0 for p in parent.points)
    assert parent.area_m2==pytest.approx(9600)
    assert child.area_m2==pytest.approx(400)
    assert geometry_of(parent).intersection(geometry_of(child)).area==0
    assert geometry_of(parent).union(geometry_of(child)).equals(Polygon(OUTER))
    assert records(before,"parent",without_p=True)==records(doc,"parent",without_p=True)
    for unchanged in ("foreign","neighbor"):
        assert records(before,unchanged)==records(doc,unchanged)
    assert parent.fields["A1"]==child.fields["A1"]=="a"
    assert parent.fields["A2"]=="Stary" and child.fields["A2"]=="Nowy"
    # No topology companion is needed to reconstruct the hole.
    reopened=PreviewWorkspace()
    reopened.load_map(saved,"reopened.MAP")
    features=reopened.viewport((-1000,-1000,1000,1000))["features"]
    outer=next(f for f in features if f["sourceUid"]=="parent")
    assert len(outer["geometry"])==2 and outer["visibleAreaM2"]==9600
    positive=GeoMap(ws.export_positive_copy(ctx(ws)["document_token"])[1])
    assert geometry_of(positive.by_id["parent"]).equals(geometry_of(parent))
    ws.step_history("undo",**ctx(ws))
    assert exported(ws)==raw
    ws.step_history("redo",**ctx(ws))
    assert exported(ws)==saved


def test_repeated_cutouts_and_nested_inside_child():
    ws,_=setup_map()
    first=apply(ws,create(cutContainedPolygon=True))["createdUids"][0]
    apply(ws,create(points=[(60,60),(60,80),(80,80),(80,60)],cutContainedPolygon=True))
    result=apply(ws,create(points=[(25,25),(25,30),(30,30),(30,25)],cutContainedPolygon=True))
    assert result["nestedCutout"]["parentUid"]==first
    doc=GeoMap(exported(ws))
    assert doc.by_id["parent"].area_m2==pytest.approx(9200)
    assert len(doc.by_id["parent"].display_parts)==3
    assert doc.by_id[first].area_m2==pytest.approx(375)
    assert doc.by_id[result["createdUids"][0]].area_m2==pytest.approx(25)


@pytest.mark.parametrize("points",[OUTER,[(0,20),(0,40),(40,40),(40,20)],
                                   [(80,20),(80,40),(120,40),(120,20)]])
def test_duplicate_boundary_touch_and_crossing_remain_blocked(points):
    ws,raw=setup_map()
    with pytest.raises(ValueError,match="nakłada"):
        ws.preview_object_operation(create(points=points,cutContainedPolygon=True),**ctx(ws))
    assert exported(ws)==raw


def test_ambiguous_containing_polygons_are_not_changed():
    ws,raw=setup_map(extra=True)
    with pytest.raises(ValueError,match="kilku"):
        ws.preview_object_operation(create(cutContainedPolygon=True),**ctx(ws))
    assert exported(ws)==raw


def test_nonmanual_create_still_rejects_containment():
    ws,raw=setup_map()
    with pytest.raises(ValueError,match="nakłada"):
        ws.preview_object_operation(create(),**ctx(ws))
    with pytest.raises(ValueError,match="istniejący 5310"):
        ws.preview_object_operation(create(clipRasterOverlap=True),**ctx(ws))
    with pytest.raises(ValueError,match="ręcznego"):
        ws.preview_object_operation(create(cutContainedPolygon=True,clipRasterOverlap=True),**ctx(ws))
    assert exported(ws)==raw


def test_only_manual_drawing_opts_in():
    js=(Path(__file__).resolve().parents[1]/"geostudio/web_app/static/map.js").read_text("utf-8")
    assert js.count("cutContainedPolygon:true")==1
    start=js.index("function objectOperation(")
    assert "cutContainedPolygon:true" in js[start:js.index("function invalidateObjectPreview",start)]
