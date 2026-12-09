"""Remove only isolated boundary strips, including remnants of older cuts."""
import pytest
from shapely.geometry import Polygon, MultiPolygon, box
from shapely.ops import unary_union
from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.geometry_6a import geometry_of
from geostudio.web_app.legal_parcel_cut import _remove_boundary_remnants
from test_web_legal_parcel_cut_balance import workbook, opened
from test_web_reconciliation import SCOPE, rectangle


@pytest.mark.parametrize("offset",[0,600000])
@pytest.mark.parametrize("source",["inventory","reconcile"])
def test_cut_remnants_and_previously_cut_strips_are_removed(offset,source):
    def rect(x,y,w,h):
        return rectangle(x+offset,y+offset,w,h)
    raw=(MapBuilder().object("5216","RED",{"A2":"1","A3":SCOPE},rect(0,0,100,20))
         .object("5216","PRIVATE",{"A2":"2","A3":SCOPE},rect(100,0,100,100))
         # After cut a 50 m² narrow strip above red and a normal 2000 m²
         # polygon below. Only the strip should vanish.
         .object("5310","D",{"A1":"1a","A2":"KEEP"},rect(0,-20,100,40.5))
         .object("5310","MICRO",{"A1":"1b"},rect(99,2,1.002,1))
         # No actual positive-area intersection: prior version left this.
         .object("5310","OLD",{"A1":"1c"},rect(100,5,.4,10))
         # Small normal objects, even one bordering the red parcel.
         .object("5310","KEEP",{"A1":"2a"},rect(100,16,2,2))
         .object("5310","FAR",{"A1":"2b"},rect(103,5,.1,1))
         .build())
    before=GeoMap(raw)
    w,token,rev=opened(raw)
    wb=workbook([(1,2000,2000,"GMINA [OP]"),(2,10000,100,"Synthetic [OF]")])
    result=(w.import_parcel_inventory(token,rev,wb,"m2","Test.xlsx") if source=="inventory"
            else w.reconcile_inventory(token,rev,wb,"Excel","m2",{},"Test.xlsx"))
    clip=result["clip"]
    assert clip["trimmed"]==1 and clip["deleted"]==2
    assert clip["remnantsRemoved"]==3
    assert clip["remnantAreaM2"]==pytest.approx(54.002,abs=1e-7)
    assert result["revision"]==rev+1
    after=GeoMap(w.export_copy(token)[1])
    assert after.checksum_valid
    assert "MICRO" not in after.by_id and "OLD" not in after.by_id
    assert geometry_of(after.by_id["D"]).equals(box(offset,offset-20,offset+100,offset))
    assert after.by_id["D"].fields==before.by_id["D"].fields
    for uid in ("RED","PRIVATE","KEEP","FAR"):
        a,b=before.by_id[uid],after.by_id[uid]
        if uid=="RED":
            assert b.style.split()[2]=="224"
            assert before.lines[a.start+1:a.end]==after.lines[b.start+1:b.end]
        else:
            assert before.lines[a.start:a.end]==after.lines[b.start:b.end]
    repeat=w.import_parcel_inventory(token,result["revision"],wb,"m2","Test.xlsx")
    assert not repeat["clip"]["changed"] and repeat["clip"]["remnantsRemoved"]==0
    w.step_history("undo",document_token=token,revision=repeat["revision"])
    assert w.export_copy(token)[1]==raw
    w.step_history("redo",document_token=token,revision=w.editing_status()["revision"])
    assert w.export_copy(token)[1]==after.to_bytes()


def test_cleanup_whole_components_only_and_near_boundary():
    mask=box(0,0,200,20)
    strip=box(0,20,130,20.6) # 78 m², similar to long field residue
    normal=box(140,20,142,22)
    too_large=box(0,-.6,200,0) # 120 m², even if narrow
    remote=box(150,22,150.5,23)
    compact=box(155,20,156,21)
    # Keep a narrow appendage attached to a genuinely large component.
    attached=unary_union([box(170,20,190,20.5),box(185,20.5,195,40)])
    exact=MultiPolygon([strip,normal,too_large,remote,compact,attached])
    expected=MultiPolygon([normal,too_large,remote,compact,attached])
    result,count,area=_remove_boundary_remnants(exact,mask)
    assert count==1 and area==pytest.approx(78)
    assert result.equals(expected)
    assert list(result.geoms[0].exterior.coords)==list(normal.exterior.coords)


def test_no_red_no_cleanup():
    raw=(MapBuilder().object("5216","P",{"A2":"1","A3":SCOPE},rectangle(0,0,100,20))
         .object("5310","D",{"A1":"1a"},rectangle(0,20,100,.5)).build())
    w,token,rev=opened(raw)
    result=w.import_parcel_inventory(token,rev,workbook([(1,2000,100,"Synthetic [OF]")]),"m2","Test.xlsx")
    assert not result["clip"]["changed"]
    assert w.export_copy(token)[1]==raw
