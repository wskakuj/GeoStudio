"""Numer oddziału 6900: okno przed kliknięciem, zapis i edycja dwuklikiem."""
from __future__ import annotations

from pathlib import Path

JS = Path("geostudio/web_app/static/map.js").read_text(encoding="utf-8")
HTML = Path("geostudio/web_app/static/index.html").read_text(encoding="utf-8")
DATA = Path("geostudio/web_app/data.py").read_text(encoding="utf-8")


def test_server_accepts_font_size_for_numbers():
    # Bez tego zapis elementu 6900 kończył się „Nieprawidłowy element arkusza”
    # i numer nigdy nie pojawiał się na mapie.
    assert 'set(item)-{"runs","angle","fontSize"}' in DATA


def test_tool_opens_the_dialog_before_placing():
    assert "function openNumberDialog(editing){" in JS
    assert 'if(kind==="compartment"){' in JS
    assert "openNumberDialog(null);" in JS


def test_dialog_choice_is_used_when_clicking_the_map():
    assert "pendingNumber={text,size};" in JS
    assert "const chosen=pendingNumber||{text:\"\",size:12};" in JS


def test_double_click_edits_number_and_size():
    assert "openNumberDialog(item);" in JS
    assert 'if(editing){' in JS
    assert "Zmieniono numer na " in JS


def test_dialog_labels_match_the_new_flow():
    assert "Numer oddziału · 6900" in HTML
    assert "Dalej — wskaż miejsce" in HTML

def test_custom_large_number_size_survives_map_and_sidecar_roundtrip():
    import pytest
    from conftest import MapBuilder
    from geostudio.web_app.data import PreviewWorkspace

    ws = PreviewWorkspace()
    ws.load_map(MapBuilder().object().build(), "test.MAP")
    item = dict(id="number", kind="compartment", x=10., y=20.,
                w=240., h=200., text="123a", fontSize=160.5)
    status = ws.editing_status()
    result = ws.set_sheet_items([item], document_token=status["documentToken"],
                                revision=status["revision"])
    assert result["sheetItems"] == [item]
    obj = next(o for o in ws._doc.objects if o.code == "6900")
    assert obj.fields["A1"] == "160.5"
    raw = ws._doc.to_bytes()
    restored = PreviewWorkspace()
    restored.load_map(raw, "test.MAP")
    restored.set_visual_sidecar(ws.export_visual_sidecar(raw))
    assert restored.editing_status()["sheetItems"] == [item]
    for bad in (0, -1, float("nan"), float("inf"), True, "100"):
        with pytest.raises(ValueError):
            ws._validate_sheet_items([dict(item, fontSize=bad)])
    ws._validate_sheet_items([dict(item, fontSize=5000.25)])
    control = HTML.split('id="sheet-number-size"', 1)[1].split(">", 1)[0]
    assert 'max=' not in control and 'step="any"' in control
