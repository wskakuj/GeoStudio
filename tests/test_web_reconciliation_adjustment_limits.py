"""Symmetric absolute/relative adjustment limits and real-world regression.

All geometries and inventory records are synthetic; no customer data.
"""
from io import BytesIO
from pathlib import Path
import pytest
from openpyxl import load_workbook
from conftest import MapBuilder
from geostudio.web_app.reconciliation import options, within_adjustment_limits
from geostudio.web_app.reconciliation_excel import generate_reconciled
from geostudio.web_app.map_completion import DEFAULTS
from test_web_legal_parcel_cut_balance import opened
from test_web_reconciliation import SCOPE, rectangle, xlsx, run


def fixture(geo,ls,field=40000):
    raw=(MapBuilder().object("5216","P",{"A2":"1","A3":SCOPE},
                             rectangle(0,0,100,field/100))
         .object("5310","D",{"A1":"4k"},rectangle(0,0,100,geo/100))
         .build())
    wb=xlsx([["1",SCOPE+".1","1",field,"Ls-LsIV\nR-RIV",
              str(ls)+"\n"+str(field-ls),"Synthetic [OF]"]])
    return raw,wb


@pytest.mark.parametrize("geo,ls,settled,blocked",[
    (1251,2715,1251,True), # > absolute AND relative limit, loss
    (900,1000,1000,False), # inclusive 10% loss
    (899,1000,899,True),   # relative limit only
    (1100,1000,1000,False),
    (1101,1000,1101,True),
    (19000,20000,20000,False), # inclusive 1000 m²
    (18999,20000,18999,True),  # absolute limit only
    (21000,20000,20000,False),
    (21001,20000,21001,True),
    (1000,1000,1000,False),
])
def test_symmetric_limits(geo,ls,settled,blocked):
    raw,wb=fixture(geo,ls)
    row=run(raw,wb)["rows"][0]
    assert row["settledM2"]==settled
    assert row["adjustmentBlocked"] is blocked
    assert row["canExport"]
    assert bool(row["adjustmentNote"]) is blocked
    assert row["canEqualize"] is blocked


def test_4k_loss_stays_in_excel_and_completion_until_explicit_override():
    raw,wb=fixture(1251,2715,3715)
    w,token,rev=opened(raw)
    report=w.reconcile_inventory(token,rev,wb,"Excel","m2",{},"Test.xlsx")
    row=report["rows"][0]
    assert row["lsM2"]==2715 and row["settledM2"]==1251
    assert row["differenceM2"]==pytest.approx(-1464)
    assert "53,92%" in row["adjustmentNote"]
    assert row["canEqualize"]
    book=load_workbook(BytesIO(generate_reconciled(w._reconciliation[2])))
    assert book["Tabela_Glowna"]["F2"].value==pytest.approx(.1251)
    assert book["UBYLO"]["E3"].value==pytest.approx(-.1464)
    book.close()
    checks=w.map_completion(token,rev,DEFAULTS,{})
    balance=next(g for g in checks["groups"] if g["key"]=="balance")
    assert balance["count"]==1 and balance["issues"][0]["deltaM2"]==-1464
    adjusted=w.equalize_parcel_balance(token,rev,report["reportId"],"f0")["rows"][0]
    assert adjusted["settledM2"]==2715 and not adjusted["adjustmentBlocked"]
    assert adjusted["equalizedParts"][0]["deltaM2"]==1464
    assert w.export_copy(token)[1]==raw and not w.editing_status()["dirty"]


def test_explicit_force_and_custom_limits():
    raw,wb=fixture(1251,2715,3715)
    assert run(raw,wb,{"force":True})["rows"][0]["settledM2"]==2715
    assert run(raw,wb,{"excess":2000,"adjustmentPercentBp":6000})["rows"][0]["settledM2"]==2715
    raw,wb=fixture(1150,1000)
    assert run(raw,wb,{"adjustmentPercentBp":2000})["rows"][0]["settledM2"]==1000
    assert run(raw,wb,{"adjustmentPercentBp":0})["rows"][0]["settledM2"]==1150
    raw,wb=fixture(1000,0)
    assert run(raw,wb,{"force":True})["rows"][0]["settledM2"]==1000


def test_raw_and_eligible_geometry_both_constrain_adjustment():
    # 1000 m² eligible and 20 separate 9 m² groups below minimum.
    # Do not let discarding tiny intersections hide a 180 m² excess.
    b=MapBuilder().object("5216","P",{"A2":"1","A3":SCOPE},rectangle(0,0,100,100))
    b.object("5310","MAIN",{"A1":"1a"},rectangle(0,0,100,10))
    for i in range(20):
        b.object("5310","T"+str(i),{"A1":"1b"+str(i)},rectangle(i*4,20,3,3))
    wb=xlsx([["1",SCOPE+".1","1",10000,"LsIV",1000,"Synthetic [OF]"]])
    row=run(b.build(),wb)["rows"][0]
    assert row["geoM2"]==pytest.approx(1180)
    assert row["settledM2"]==1000 and row["adjustmentBlocked"]
    assert "18,00%" in row["adjustmentNote"]


@pytest.mark.parametrize("bad",[True,-1,10001,1.5,"1000"])
def test_validate_percentage(bad):
    with pytest.raises(ValueError):
        options({"adjustmentPercentBp":bad})


def test_options_round_trip_and_exact_integer_threshold():
    cfg=options({})
    assert cfg["adjustmentPercentBp"]==1000
    assert options(cfg)==cfg
    assert within_adjustment_limits(90,100,cfg)
    assert not within_adjustment_limits(89,100,cfg)
    assert not within_adjustment_limits(1,0,cfg)


def test_ui_percentage_is_sent_and_limit_note_visible():
    root=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(root/"index.html").read_text("utf-8")
    js=(root/"map.js").read_text("utf-8")
    assert 'id="recon-adjustment-percent"' in html
    assert 'cfg.adjustmentPercentBp=Math.round(v*100)' in js
    assert 'r.adjustmentNote,...(r.warnings||[])' in js
    assert js.count('"recon-adjustment-percent"')>=3
