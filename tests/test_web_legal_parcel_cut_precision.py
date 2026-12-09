"""Regression: a native-grid boolean difference can create sub-mm islands."""
import pytest
from shapely.geometry import Polygon, box
from shapely.ops import unary_union
from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.geometry_6a import geometry_of, rings_from_shape
from geostudio.web_app.legal_parcel_cut import _encode_result
from test_web_legal_parcel_cut_balance import workbook, opened
from test_web_reconciliation import SCOPE


@pytest.mark.parametrize("offset",[0,6000000])
@pytest.mark.parametrize("source",["inventory","reconcile"])
@pytest.mark.parametrize("keep_main",[True,False])
def test_submillimetre_corner_does_not_block_inventory(offset,source,keep_main):
    def coords(points):
        return [(x+offset,y+offset) for x,y in points]
    points=([(-5,0),(10,0),(10,10),(0,10),(0,5),(-5,5)]
            if keep_main else [(0,0),(10,0),(10,10),(0,10)])
    mask_points=[(0,-1),(12,-1),(12,7.999),(9,11),(0,11)]
    b=MapBuilder()
    b.object("5216","RED",{"A2":"1","A3":SCOPE},coords(mask_points))
    b.object("5216","PRIVATE",{"A2":"2","A3":SCOPE},coords([(20,0),(30,0),(30,10),(20,10)]))
    b.object("5310","D",{"A1":"1a","A2":"KEEP"},coords(points))
    b.object("5310","UNTOUCHED",{"A1":"2a"},coords([(20,0),(30,0),(30,10),(20,10)]))
    raw=b.build()
    before=GeoMap(raw)
    mask=geometry_of(before.by_id["RED"])
    expected=geometry_of(before.by_id["D"]).difference(mask)
    # The original strict encoder failed even if 25 m² were left.
    with pytest.raises(ValueError,match="Kontur zanikł po zaokrągleniu"):
        rings_from_shape(expected)
    # The low-level precision fallback is still independently exercised.
    rings,adjusted,lost,added=_encode_result(expected,mask,(offset,offset))
    assert adjusted and 0<lost<.000001 and added==0
    assert (rings is not None)==keep_main
    w,token,rev=opened(raw)
    wb=workbook([(1,100,100,"GMINA [OP]"),(2,100,100,"Synthetic [OF]")])
    if source=="inventory":
        report=w.import_parcel_inventory(token,rev,wb,"m2","Test.xlsx")
    else:
        report=w.reconcile_inventory(token,rev,wb,"Excel","m2",{},"Test.xlsx")
    clip=report["clip"]
    assert report["revision"]==rev+1
    assert clip["remnantsRemoved"]==1
    assert 0<clip["remnantAreaM2"]<.000001
    assert clip["precisionAddedM2"]==0
    assert clip["trimmed"]==int(keep_main)
    assert clip["deleted"]==int(not keep_main)
    after=GeoMap(w.export_copy(token)[1])
    assert after.checksum_valid
    if keep_main:
        actual=geometry_of(after.by_id["D"])
        assert actual.area==pytest.approx(25)
        assert actual.intersection(mask).area==0
        assert actual.symmetric_difference(expected).area<.000001
        assert after.by_id["D"].fields==before.by_id["D"].fields
    else:
        assert "D" not in after.by_id
    for uid in ("RED","PRIVATE","UNTOUCHED"):
        old,new=before.by_id[uid],after.by_id[uid]
        if uid=="RED":
            assert new.style.split()[2]=="224"
            assert before.lines[old.start+1:old.end]==after.lines[new.start+1:new.end]
        else:
            assert before.lines[old.start:old.end]==after.lines[new.start:new.end]
    repeat=w.import_parcel_inventory(token,report["revision"],wb,"m2","Test.xlsx")
    assert not repeat["clip"]["changed"]
    w.step_history("undo",document_token=token,revision=repeat["revision"])
    assert w.export_copy(token)[1]==raw
    w.step_history("redo",document_token=token,revision=w.editing_status()["revision"])
    assert w.export_copy(token)[1]==after.to_bytes()


def test_precision_fallback_never_erases_material_thin_island():
    main=box(0,0,10,10)
    narrow=box(20,0,120,.0003)
    expected=unary_union([main,narrow])
    with pytest.raises(ValueError,match="zbyt dużą powierzchnię"):
        _encode_result(expected,box(-10,-10,-5,-5),(0,0))


def test_exact_representable_cut_does_not_use_fallback():
    expected=box(0,0,10,10)
    rings,adjusted,lost,added=_encode_result(expected,box(10,0,15,10),(0,0))
    assert rings and not adjusted and lost==added==0
