"""Synthetic regressions for long thin cut strips and an unambiguous self-touch.

No customer inventory, coordinates, names, or original MAP records are used.
"""
import pytest
from shapely.geometry import Polygon, box
from shapely.ops import unary_union
from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.geometry_6a import geometry_of, rings_from_shape
from geostudio.web_app.legal_parcel_cut import _encode_result, _source_geometry
from test_web_legal_parcel_cut_balance import workbook, opened
from test_web_reconciliation import SCOPE


@pytest.mark.parametrize("offset",[0,600000])
@pytest.mark.parametrize("source",["inventory","reconcile"])
def test_long_submillimetre_strip_no_longer_blocks_import(offset,source):
    def xy(points):
        return [(x+offset,y+offset) for x,y in points]
    raw=(MapBuilder().object("5216","RED",{"A2":"1","A3":SCOPE},
              xy([(-400,-1),(400,-1),(400,9.999),(-400,10.001)]))
         .object("5310","D",{"A1":"1a"},xy([(0,0),(100,0),(100,10),(0,10)]))
         .object("5310","KEEP",{"A1":"1b"},xy([(500,0),(510,0),(510,10),(500,10)]))
         .build())
    before=GeoMap(raw)
    expected=geometry_of(before.by_id["D"]).difference(geometry_of(before.by_id["RED"]))
    assert .002<expected.area<.05
    with pytest.raises(ValueError,match="Kontur zanikł po zaokrągleniu"):
        rings_from_shape(expected)
    rings,adjusted,lost,added=_encode_result(expected,geometry_of(before.by_id["RED"]),
                                               (offset,offset))
    assert rings is None and adjusted and lost==pytest.approx(expected.area,abs=1e-8)
    assert added==0
    w,token,rev=opened(raw)
    wb=workbook([(1,8800,8800,"GMINA [OP]")])
    result=(w.import_parcel_inventory(token,rev,wb,"m2","Test.xlsx") if source=="inventory"
            else w.reconcile_inventory(token,rev,wb,"Excel","m2",{},"Test.xlsx"))
    assert result["clip"]["deleted"]==1
    assert result["clip"]["remnantsRemoved"]==1
    assert result["clip"]["remnantAreaM2"]==pytest.approx(expected.area,abs=1e-8)
    after=GeoMap(w.export_copy(token)[1])
    assert after.checksum_valid and "D" not in after.by_id
    for uid in ("RED","KEEP"):
        a,b=before.by_id[uid],after.by_id[uid]
        if uid=="RED":
            assert b.style.split()[2]=="224"
            assert before.lines[a.start+1:a.end]==after.lines[b.start+1:b.end]
        else:
            assert before.lines[a.start:a.end]==after.lines[b.start:b.end]
    repeat=w.import_parcel_inventory(token,result["revision"],wb,"m2","Test.xlsx")
    assert not repeat["clip"]["changed"]
    w.step_history("undo",document_token=token,revision=repeat["revision"])
    assert w.export_copy(token)[1]==raw


def test_unambiguous_ring_self_touch_preserves_area_and_outside_geometry():
    # Two positive-area lobes with a shared boundary segment produce
    # GEOS Ring Self-intersection. A bare spike is instead classified
    # as Self-intersection, deliberately rejected by _source_geometry.
    points=[(0,0),(20,0),(20,10),(10,10),(10,15),(5,15),(5,10),(10,10),(0,10)]
    raw=(MapBuilder().object("5216","RED",{"A2":"1","A3":SCOPE},
                            [(0,0),(8,0),(8,10),(0,10)])
         .object("5310","D",{"A1":"1a","A2":"KEEP"},points).build())
    before=GeoMap(raw)
    shape,repaired=_source_geometry(before.by_id["D"])
    assert repaired and shape.area==pytest.approx(225)
    w,token,rev=opened(raw)
    wb=workbook([(1,80,80,"GMINA [OP]")])
    result=w.import_parcel_inventory(token,rev,wb,"m2","Test.xlsx")
    assert result["clip"]["trimmed"]==1 and result["clip"]["sourceRepaired"]==1
    after=GeoMap(w.export_copy(token)[1])
    expected=shape.difference(geometry_of(before.by_id["RED"]))
    assert geometry_of(after.by_id["D"]).equals(expected)
    assert after.by_id["D"].fields==before.by_id["D"].fields
    w.step_history("undo",document_token=token,revision=result["revision"])
    assert w.export_copy(token)[1]==raw


def test_bare_spike_remains_rejected():
    raw=(MapBuilder().object("5310","D",{"A1":"1a"},
         [(0,0),(20,0),(20,10),(10,10),(10,12),(10,10),(0,10)]).build())
    with pytest.raises(ValueError):
        _source_geometry(GeoMap(raw).by_id["D"])


def test_long_thin_island_away_from_cut_still_rejected():
    expected=unary_union([box(0,0,10,10),box(20,0,120,.0003)])
    with pytest.raises(ValueError,match="zbyt dużą powierzchnię"):
        _encode_result(expected,box(-10,-10,-5,-5),(0,0))


def test_grid_residue_not_recut():
    from geostudio.web_app.legal_parcel_cut import _technical_overlap
    mask=box(0,0,100,10)
    shape=box(0,9.9997,100,20)
    assert _technical_overlap(shape,mask,shape.difference(mask))
    actual=box(0,9.99,100,20)
    assert not _technical_overlap(actual,mask,actual.difference(mask))
