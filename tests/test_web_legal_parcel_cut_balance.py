"""Native clipping and exact settlement overrides on synthetic MAP / XLSX."""
from io import BytesIO
from pathlib import Path
from collections import Counter
import json

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from shapely.geometry import Polygon
from shapely.ops import unary_union

from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.geometry_6a import geometry_of
from geostudio.web_app.parcel_equalization import equal_amounts
from geostudio.web_app.map_completion import DEFAULTS
from geostudio.web_app.reconciliation_excel import generate_reconciled
from geostudio.web_app.server import create_app
from test_web_reconciliation import SCOPE,xlsx,rectangle


def workbook(rows):
    return xlsx([[str(nr),SCOPE+"."+str(nr),str(nr),area,"LsIV" if ls else "R-RIV",
                  ls if ls else area,owner] for nr,area,ls,owner in rows])


def opened(raw):
    w=PreviewWorkspace()
    meta=w.load_map(raw,"Test.MAP")
    return w,meta["documentToken"],meta["revision"]


def test_native_clip_inside_crossing_hole_and_multipart_undo():
    # The long strip is cut into two islands by parcel 1. Parcel 2
    # produces an enclosed hole. A third division is fully inside.
    b=MapBuilder()
    b.object("5310","DELETE",{"A1":"1d"},rectangle(41,1,1,1))
    b.object("5216","P1",{"A2":"1","A3":SCOPE},rectangle(40,0,20,100))
    b.object("5216","P2",{"A2":"2","A3":SCOPE},rectangle(10,30,10,10))
    b.object("5216","P3",{"A2":"3","A3":SCOPE},rectangle(100,0,100,100))
    b.object("5310","CROSS",{"A1":"1a","A2":"KEEP"},rectangle(0,0,100,20))
    b.object("5310","HOLE",{"A1":"1b"},rectangle(0,25,30,30))
    b.object("5310","TOUCH",{"A1":"1c"},rectangle(60,0,5,20))
    b.object("5310","PRIVATE",{"A1":"2a"},rectangle(110,0,10,10))
    raw=b.build()
    before=GeoMap(raw)
    mask=unary_union([geometry_of(before.by_id[x]) for x in ("P1","P2")])
    w,token,rev=opened(raw)
    wb=workbook([(1,2000,2000,"SKARB PAŃSTWA [OP]"),(2,100,100,"POWIAT [OP]"),
                 (3,10000,100,"Synthetic [OF]")])
    result=w.import_parcel_inventory(token,rev,wb,"m2","Test.xlsx")
    assert result["revision"]==rev+1
    assert result["clip"]["deleted"]==1 and result["clip"]["trimmed"]==2
    assert result["clip"]["parcelFids"]=={"f1":"f0","f2":"f1","f3":"f2"}
    after=GeoMap(w.export_copy(token)[1])
    assert after.checksum_valid and "DELETE" not in after.by_id
    for uid in ("CROSS","HOLE"):
        expected=geometry_of(before.by_id[uid]).difference(mask)
        actual=geometry_of(after.by_id[uid])
        assert actual.symmetric_difference(expected).area<1e-8
        assert actual.intersection(mask).area<1e-8
        assert after.by_id[uid].fields==before.by_id[uid].fields
    assert geometry_of(after.by_id["CROSS"]).geom_type=="MultiPolygon"
    assert len(geometry_of(after.by_id["HOLE"]).interiors)==1
    for uid in ("P1","P2","P3","TOUCH","PRIVATE"):
        a,z=before.by_id[uid],after.by_id[uid]
        if uid in {"P1","P2"}:
            assert after.by_id[uid].style.split()[2]=="224"
            assert before.lines[a.start+1:a.end]==after.lines[z.start+1:z.end]
        else:
            assert before.lines[a.start:a.end]==after.lines[z.start:z.end]
    assert set(result["legalOwnership"]["fids"])=={"f0","f1"}
    assert w.editing_status()["canUndo"] and w.editing_status()["dirty"]
    report=w.map_completion(token,result["revision"],DEFAULTS,{})
    groups={g["key"]:g for g in report["groups"]}
    assert groups["missing"]["count"]==0
    assert all("Działka 1 " not in i["title"] and "Działka 2 " not in i["title"]
               for i in groups["balance"]["issues"])
    # Loading the same registry again is idempotent.
    repeat=w.import_parcel_inventory(token,result["revision"],wb,"m2","Test.xlsx")
    assert not repeat["clip"]["changed"] and repeat["revision"]==result["revision"]
    w.step_history("undo",document_token=token,revision=repeat["revision"])
    assert w.export_copy(token)[1]==raw
    w.step_history("redo",document_token=token,revision=w.editing_status()["revision"])
    assert w.export_copy(token)[1]==after.to_bytes()


def test_reconcile_import_cuts_and_uses_new_fids():
    raw=(MapBuilder().object("5310","D",{"A1":"1a"},rectangle(0,0,20,20))
         .object("5216","P1",{"A2":"1","A3":SCOPE},rectangle(0,0,20,20))
         .object("5216","P2",{"A2":"2","A3":SCOPE},rectangle(30,0,100,100))
         .object("5310","KEEP",{"A1":"2a"},rectangle(30,0,10,10)).build())
    w,token,rev=opened(raw)
    wb=workbook([(1,400,400,"GMINA [OP]"),(2,10000,100,"Synthetic [OF]")])
    report=w.reconcile_inventory(token,rev,wb,"Excel","m2",{},"Test.xlsx")
    assert report["revision"]==rev+1 and report["clip"]["deleted"]==1
    row=next(r for r in report["rows"] if r["number"]=="2")
    assert row["fids"]==["f1"] and row["parts"][0]["ids"]==["f2"]
    assert row["settledM2"]==100
    assert report["legalOwnership"]["fids"]==["f0"]
    assert w.editing_status()["canUndo"]
    w.step_history("undo",document_token=token,revision=report["revision"])
    assert w.export_copy(token)[1]==raw


def test_invalid_affected_division_blocks_whole_import():
    raw=(MapBuilder().object("5216","P",{"A2":"1","A3":SCOPE},rectangle(0,0,20,20))
         .object("5310","VALID",{"A1":"1a"},rectangle(0,0,10,10))
         .object("5310","INVALID",{"A1":"1b"},[(1,1),(9,9),(1,9),(9,1)]).build())
    w,token,rev=opened(raw)
    wb=workbook([(1,400,400,"GMINA [OP]")])
    with pytest.raises(ValueError,match="Nie wczytano ewidencji"):
        w.import_parcel_inventory(token,rev,wb,"m2","Test.xlsx")
    assert w.export_copy(token)[1]==raw and not w.editing_status()["dirty"]
    assert "legalOwnership" not in w.metadata()


@pytest.mark.parametrize("old,target,expected",[
    ([100,300,500],1001,[134,334,533]),
    ([100,300,500],899,[99,300,500]),
    ([1,100,200],1,[0,0,1]),
    ([0,1],0,[0,0]),
    ([100,300],500,[150,350]),
])
def test_equal_amounts(old,target,expected):
    assert equal_amounts(old,target)==expected
    assert sum(expected)==target


def test_equalization_per_object_same_a1_export_and_recalculation():
    raw=(MapBuilder().object("5216","P",{"A2":"1","A3":SCOPE},rectangle(0,0,100,100))
         .object("5216","OTHER",{"A2":"2","A3":SCOPE},rectangle(100,0,100,100))
         .object("5310","A",{"A1":"1a"},rectangle(0,0,10,20))
         .object("5310","B",{"A1":"1a"},rectangle(10,0,10,30))
         .object("5310","C",{"A1":"1b"},rectangle(20,0,10,50))
         .object("5310","D",{"A1":"2a"},rectangle(100,0,10,10)).build())
    w,token,rev=opened(raw)
    wb=workbook([(1,10000,700,"Synthetic [OF]"),(2,10000,100,"Synthetic [OF]")])
    report=w.reconcile_inventory(token,rev,wb,"Excel","m2",{"excess":0},"Test.xlsx")
    original=next(r for r in report["rows"] if r["number"]=="1")
    assert original["settledM2"]==1000 and original["canEqualize"]
    other=next(r for r in report["rows"] if r["number"]=="2")
    app=create_app(w)
    auth={"X-GeoStudio-Token":app.state.api_token}
    body={"documentToken":token,"revision":rev,"reportId":report["reportId"],"fid":"f0"}
    with TestClient(app) as c:
        assert c.post("/api/settlement/equalize",json=body).status_code==403
        response=c.post("/api/settlement/equalize",json=body,headers=auth)
        assert response.status_code==200,response.text
        new=response.json()
        assert c.post("/api/settlement/equalize",json=body,headers=auth).status_code==409
    row=next(r for r in new["rows"] if r["number"]=="1")
    assert row["settledM2"]==700 and not row["canEqualize"]
    assert [p["deltaM2"] for p in row["equalizedParts"]]==[-100,-100,-100]
    assert [p["settledM2"] for p in row["parts"]]==[300,400]
    assert next(r for r in new["rows"] if r["number"]=="2")==other
    assert not w.editing_status()["dirty"] and w.export_copy(token)[1]==raw
    book=load_workbook(BytesIO(generate_reconciled(w._reconciliation[2])))
    assert sum(row[5].value for row in book["Tabela_Glowna"].iter_rows(min_row=2)
               if row[2].value=="1")==pytest.approx(.07)
    book.close()
    recalculated=w.reconcile_inventory(token,rev,b"","loaded","m2",{"excess":0})
    assert next(r for r in recalculated["rows"] if r["number"]=="1")["settledM2"]==700
    checks=w.map_completion(token,rev,DEFAULTS,{"excess":0})
    assert next(g for g in checks["groups"] if g["key"]=="balance")["count"]==0
    # Geometry/attributes revision invalidates the session adjustment.
    w.edit_fields("f2",{"A1":"1c"},document_token=token,revision=rev)
    rev=w.editing_status()["revision"]
    recalc=w.reconcile_inventory(token,rev,b"","loaded","m2",{"excess":0})
    assert next(r for r in recalc["rows"] if r["number"]=="1")["settledM2"]==1000


def test_ui_automatic_cut_and_balance_button_wired():
    static=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(static/"index.html").read_text("utf-8")
    js=(static/"map.js").read_text("utf-8")
    assert 'id="inspector-reconciliation-equalize"' in html
    assert 'link("inspector-reconciliation-equalize",equalizeParcelBalance)' in js
    assert 'acceptInventoryGeometry(report,request)' in js
    assert 'acceptInventoryGeometry(result,request)' in js
    assert '"/api/settlement/equalize"' in js
