"""Synthetic fixtures only: VAL layout, original FORESTLY, geometry and safe I/O."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import MapBuilder
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app
from geostudio.web_app.val_export import generate_val, generate_folder, HEADER, SEPARATOR


def square(x, y, side=10):
    return [(x,y),(x+side,y),(x+side,y+side),(x,y+side)]


def fixture():
    return (MapBuilder()
            .object("5216", "P1", {"A2": ".24/2"}, square(0,0))
            .object("5216", "P2", {"A2": "25"}, square(20,0))
            .object("5310", "S1", {"A1": "1a"}, square(0,0,5))
            .object("5310", "S2", {"A1": "1b"}, square(5,0,5))
            .object("5220", "NOT-PARCEL", {"A2": "Ls"}, square(0,0))
            .object("5310", "NOT-DIVISION", {"A1": "1X"}, square(0,0))
            .build())


def encode(lines):
    return ("\r\n".join(lines)+"\r\n").encode("cp1250")


def records(data):
    return [l.split() for l in data.decode("cp1250").splitlines() if l.startswith(("^","*"))]


def test_full_reference_layout_includes_empty_parcels_and_residual():
    data, report = generate_val(fixture())
    expected = HEADER + [
        "^" + "1a".rjust(26) + "%13d%8d%13d" % (25,0,0),
        "^" + "1b".rjust(26) + "%13d%8d%13d" % (25,0,0),
        "^" + "X"*26 + "%13d%8d%13d" % (50,0,0),
        SEPARATOR, "*" + "%26s%13d%21d%13d" % ("24/2",100,0,100),
        SEPARATOR, ";", SEPARATOR,
        "^" + "X"*26 + "%13d%8d%13d" % (100,0,0),
        SEPARATOR, "*" + "%26s%13d%21d%13d" % ("25",100,0,100),
        SEPARATOR, ";"]
    assert data == encode(expected)
    assert report["parcels"] == report["writtenParcels"] == 2
    assert report["divisions"] == report["positions"] == 2
    assert report["matchedParcels"] == 1
    assert report["parcelAreaM2"] == 200 and report["remainderM2"] == 150
    assert report["intersectionAreaM2"] == 50
    assert report["negativeRemainders"] == 0


def test_forestly_legacy_exact_layout_and_source_order():
    data, report = generate_val(fixture(),"forestly")
    # Golden rows from FORESTLY's generuj_val for this synthetic geometry.
    expected = HEADER + [
        "^" + "1a".rjust(27) + "%13d%8d%13d" % (25,0,0),
        "^" + "1b".rjust(27) + "%13d%8d%13d" % (25,0,0),
        "^" + "X"*26 + "%13d%8d%13d" % (100,0,0),
        SEPARATOR, "*" + "%26s%13d%21d%13d" % ("24/2",100,0,100),
        SEPARATOR, ";", SEPARATOR, ";"]
    assert data == encode(expected)
    assert report["writtenParcels"] == 1 and report["parcels"] == 2


def test_full_mode_holes_and_disconnected_components():
    b=MapBuilder().object("5216","PARCEL",{"A2":"1"},square(0,0,20))
    b.raw("*5310 255 24 0").field("ID","DIV").field("A1","1a")
    # Shell 100 m², hole 4 m², separate island 25 m².
    for ring in (square(0,0),square(2,2,2),square(12,0,5)):
        for i,(x,y) in enumerate(ring+[ring[0]]):
            b.raw(f"P {0 if i==4 else 1} {x} {y}")
    data, report=generate_val(b.build())
    assert report["intersectionAreaM2"]==121
    assert report["remainderM2"]==279
    assert report["repairedGeometries"]==report["legacyMultipart"]==0
    assert records(data)[0][:3]==["^","1a","121"]


def test_full_signed_difference_and_zero_difference():
    raw=(MapBuilder().object("5216","P",{"A2":"1"},square(0,0))
         .object("5310","S",{"A1":"1a"},square(0,0))
         .build())
    data,r=generate_val(raw)
    assert r["remainderM2"]==0 and b"^XXXXXXXXXXXXXXXXXXXXXXXXXX" not in data
    raw=(MapBuilder().object("5216","P",{"A2":"1"},square(0,0))
         .object("5310","S",{"A1":"1a"},square(0,0))
         .object("5310","T",{"A1":"1b"},square(0,0,5)).build())
    data,r=generate_val(raw)
    assert r["negativeRemainders"]==1 and r["remainderM2"]==-25
    assert any(line.startswith(b"^XXXXXXXXXXXXXXXXXXXXXXXXXX") and line.endswith(b"-0")
               and b"-25" in line for line in data.splitlines())


def test_no_intersections_and_missing_inputs():
    raw=(MapBuilder().object("5216","P",{"A2":"1"},square(0,0))
         .object("5310","S",{"A1":"1a"},square(100,100)).build())
    full,report=generate_val(raw)
    assert report["writtenParcels"]==1 and report["positions"]==0
    legacy,report=generate_val(raw,"forestly")
    assert report["writtenParcels"]==0 and legacy==encode(HEADER+[";"])
    with pytest.raises(ValueError,match="Brak działek"):
        generate_val(MapBuilder().object("5310","S",{"A1":"1a"}).build())
    with pytest.raises(ValueError,match="wariant"):
        generate_val(raw,"bad")


def test_active_revision_preview_download_does_not_change_map():
    w=PreviewWorkspace()
    meta=w.load_map(fixture(),"Próba.MAP")
    app=create_app(w)
    auth={"X-GeoStudio-Token":app.state.api_token}
    with TestClient(app) as c:
        req={"documentToken":meta["documentToken"],"revision":0,"mode":"full"}
        assert c.post("/api/val/preview",json=req).status_code==403
        p=c.post("/api/val/preview",headers=auth,json=req)
        assert p.status_code==200,p.text
        r=p.json()
        assert r["filename"]=="Próba.VAL" and r["positions"]==2
        params={"documentToken":req["documentToken"],"revision":0,"ticket":r["ticket"]}
        d=c.get("/api/val/download",headers=auth,params=params)
        assert d.status_code==200 and d.content==generate_val(fixture())[0]
        assert w.generated_export(r["ticket"])==("Próba.VAL","val",d.content)
        assert w.export_copy(meta["documentToken"])[1]==fixture()
        assert not w.editing_status()["dirty"] and not w.editing_status()["canUndo"]
        w.edit_fields("f2",{"A1":"1c"},document_token=meta["documentToken"],revision=0)
        assert c.get("/api/val/download",headers=auth,params=params).status_code==409
        with pytest.raises(RuntimeError):
            w.generated_export(r["ticket"])
        req["revision"]=1
        p=c.post("/api/val/preview",headers=auth,json=req)
        assert p.status_code==200
        params.update(revision=1,ticket=p.json()["ticket"])
        assert b"1c" in c.get("/api/val/download",headers=auth,params=params).content


def test_folder_batch_skip_existing_and_recursive(tmp_path):
    root=tmp_path
    sub=root/"sub";sub.mkdir()
    (root/"A.MAP").write_bytes(fixture())
    (root/"B.map").write_bytes(fixture())
    (root/"B.VAL").write_bytes(b"preserve")
    (sub/"C.MAP").write_bytes(fixture())
    (root/"bad.MAP").write_bytes(b"not a map")
    first=generate_folder(root,False,"full")
    assert first["found"]==3 and first["saved"]==1
    assert (root/"A.VAL").read_bytes()==generate_val(fixture())[0]
    assert (root/"B.VAL").read_bytes()==b"preserve"
    assert not (sub/"C.VAL").exists() and not (root/"bad.VAL").exists()
    second=generate_folder(root,True,"forestly")
    assert second["found"]==4 and second["saved"]==1
    assert (sub/"C.VAL").read_bytes()==generate_val(fixture(),"forestly")[0]
    assert (root/"A.MAP").read_bytes()==fixture()


def test_native_picker_folder_selection_and_cancel(monkeypatch,tmp_path):
    from geostudio.web_app import native_picker as p
    (tmp_path/"A.MAP").write_bytes(fixture())
    picker=p.NativeMapPicker(PreviewWorkspace())
    monkeypatch.setattr(p,"run_dialog",lambda op,**kw: "" if op=="directory" else None)
    assert picker.generate_val_folder("full",False)=={"cancelled":True}
    monkeypatch.setattr(p,"run_dialog",lambda op,**kw: str(tmp_path) if op=="directory" else None)
    assert picker.generate_val_folder("full",False)["saved"]==1
    assert (tmp_path/"A.VAL").exists()
    with pytest.raises(ValueError):
        picker.generate_val_folder("full","true")


def test_ui_and_native_bridge_wiring():
    static=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(static/"index.html").read_text("utf-8")
    js=(static/"map.js").read_text("utf-8")
    from geostudio.web_app.documents import DocumentNativeBridge
    assert "generate_val_folder" in DocumentNativeBridge._ALLOWED
    for element in ("ribbon-tab-settlement","ribbon-panel-settlement","tool-val-export",
                    "val-dialog","val-mode","val-preview","val-folder","val-save"):
        assert f'id="{element}"' in html
    assert 'id="val-save" class="button primary" disabled' in html
    assert 'link("tool-val-export",openValDialog)' in js
    assert "/api/val/preview" in js and "/api/val/download" in js
    assert "if(valBusy||state.editBusy||!valCurrent())return;" in js
