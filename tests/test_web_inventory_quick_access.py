"""Independent inventory import, persistent picker and whole-division cleanup."""
from pathlib import Path
import pytest

from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app import native_picker as picker
from geostudio.web_app.documents import DocumentNativeBridge
from test_web_legal_parcel_cut_balance import opened, workbook
from test_web_reconciliation import SCOPE, rectangle


def map_bytes():
    b=MapBuilder()
    b.object("5216","P",{"A2":"1","A3":SCOPE},rectangle(0,0,100,100))
    b.object("5310","SMALL",{"A1":"1a"},rectangle(2,2,2,4))
    b.object("5310","EXACT",{"A1":"1b"},rectangle(20,2,2,5))
    # Only a tiny part intersects the parcel, but the whole polygon is large.
    b.object("5310","BIG",{"A1":"1c"},rectangle(99,20,20,2))
    b.object("5220","OTHER",{},rectangle(40,40,2,2))
    return b.build()


def test_whole_division_cleanup_uses_revision_and_existing_delete_history():
    raw=map_bytes()
    w,token,rev=opened(raw)
    result=w.small_division_candidates(token,rev,10)
    assert result["ids"]==["f1"] and result["count"]==1
    assert result["areaM2"]==pytest.approx(8)
    assert not w.small_division_candidates(token,rev,0)["ids"]
    with pytest.raises(ValueError):
        w.small_division_candidates(token,rev,-1)
    operation={"action":"delete","ids":result["ids"]}
    preview=w.preview_object_operation(operation,document_token=token,revision=rev)
    status=w.apply_object_operation(operation,preview_key=preview["previewKey"],document_token=token,revision=rev)
    doc=GeoMap(w.export_copy(token)[1])
    assert "SMALL" not in doc.by_id
    assert all(uid in doc.by_id for uid in ("P","EXACT","BIG","OTHER"))
    assert status["canUndo"]
    with pytest.raises(RuntimeError):
        w.small_division_candidates(token,rev,10)


def test_native_inventory_picker_remembers_successful_folder(tmp_path,monkeypatch):
    folder=tmp_path/"registry";folder.mkdir()
    other=tmp_path/"other";other.mkdir()
    book=folder/"Registry.xlsx"
    book.write_bytes(workbook([(1,10000,100,"Synthetic [OF]")]))
    bad=other/"Bad.xlsx";bad.write_bytes(b"invalid")
    w,token,rev=opened(map_bytes())
    settings=tmp_path/"preferences.json"
    picker.save_appearance_preference(settings,"light","#112233")
    answers=iter([str(book),"",str(bad)])
    calls=[]
    def choose(operation,**kwargs):
        calls.append(kwargs["initialdir"])
        return next(answers)
    monkeypatch.setattr(picker,"run_dialog",choose)
    native=picker.NativeMapPicker(w,settings=settings)
    result=native.open_inventory(token,rev)
    assert result["count"]==1
    assert w.parcel_inventory_details("f0",token,result["revision"])["inventoryName"]=="Registry.xlsx"
    assert picker.read_last_inventory_directory(settings)==str(folder)
    native=picker.NativeMapPicker(w,settings=settings)
    assert native.open_inventory(token,result["revision"])=={"cancelled":True}
    with pytest.raises(ValueError):
        native.open_inventory(token,result["revision"])
    assert calls[1:]==[str(folder),str(folder)]
    assert picker.read_last_inventory_directory(settings)==str(folder)
    assert picker.read_appearance_preference(settings)["theme"]=="light"
    assert "open_inventory" in DocumentNativeBridge._ALLOWED


def test_ui_uses_common_import_and_registry_renderer():
    static=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(static/"index.html").read_text("utf-8")
    js=(static/"map.js").read_text("utf-8")
    assert 'id="parcel-inventory-dialog"' in html
    assert 'id="recon-delete-small"' in html
    assert 'link("recon-file-pick",chooseParcelInventory)' in js
    assert 'link("inspector-inventory-load",chooseParcelInventory)' in js
    assert 'link("popup-inventory-load",chooseParcelInventory)' in js
    assert 'detail.code==="5216")action("Ewidencja"' in js
    assert 'renderInspectorInventory(data,"popup")' in js
    assert 'window.confirm(message)' in js
    assert '/api/settlement/small-divisions?' in js
