"""Native line recoding: no change to coordinates, fields, ID or other records."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app


def source_map():
    return (MapBuilder()
            .object("2364", "LINE", {"A1": "7", "A2": "Droga"},
                    [(1, 2), (3, 5), (10, 4)], closed=False,
                    labels=["w1", "", "w3"])
            .object("5310", "FOREST", {"A1": "1a"})
            .object("5214", "CLOSED", {}, [(20, 20), (30, 20), (30, 30)])
            .object("6900", "NUMBER", {"TX": "70"},
                    [(11, 12), (13, 14)], closed=False)
            .object("1246", "POINT", {}, [(8, 8)], closed=False)
            .build())


def auth(ws):
    status = ws.editing_status()
    return dict(document_token=status["documentToken"], revision=status["revision"])


def export(ws):
    return ws.export_copy(auth(ws)["document_token"])[1]


@pytest.fixture
def ws():
    workspace = PreviewWorkspace()
    workspace.load_map(source_map(), "lines.MAP")
    return workspace


def test_recode_only_header_digits_and_undo_redo(ws):
    original = export(ws)
    before = GeoMap(original)
    assert ws.details("f0")["lineCodeEditable"]
    result = ws.change_line_code("f0", "5214", **auth(ws))
    assert result["changed"] and result["canUndo"]
    assert result["object"]["code"] == "5214"
    assert result["object"]["lineCodeEditable"]
    after = GeoMap(export(ws))
    index = before.by_id["LINE"].start
    assert after.checksum_valid
    assert after.lines[index] == b"*5214" + before.lines[index][5:]
    assert after.lines[1:index] == before.lines[1:index]
    assert after.lines[index+1:] == before.lines[index+1:]
    assert after.by_id["LINE"].fields == before.by_id["LINE"].fields
    assert set(after.by_id) == set(before.by_id)
    assert ws.metadata()["codes"]["5214"] == 2
    assert "2364" not in ws.metadata()["codes"]
    changed = export(ws)
    ws.step_history("undo", **auth(ws))
    assert export(ws) == original
    assert ws.details("f0")["code"] == "2364"
    ws.step_history("redo", **auth(ws))
    assert export(ws) == changed


def test_custom_code_noop_and_stale_request(ws):
    before = auth(ws)
    assert not ws.change_line_code("f0", "2364", **before)["changed"]
    assert not ws.editing_status()["canUndo"]
    ws.change_line_code("f0", "7777", **before)
    assert ws.details("f0")["lineCodeEditable"]
    with pytest.raises(RuntimeError):
        ws.change_line_code("f0", "5214", **before)
    ws.change_line_code("f0", "2364", **auth(ws))
    assert ws.details("f0")["code"] == "2364"


@pytest.mark.parametrize("fid,code", [
    ("f0", "abc"), ("f0", "123"), ("f0", "12345"),
    ("f0", "１２３４"), ("f0", 5214), ("f0", "5310"),
    ("f1", "5214"), ("f3", "5214"), ("f4", "5214"),
    ("f2", "7777"),
])
def test_invalid_recoding_is_atomic(ws, fid, code):
    old = export(ws)
    with pytest.raises(ValueError):
        ws.change_line_code(fid, code, **auth(ws))
    assert export(ws) == old
    assert not ws.editing_status()["canUndo"]


def test_closed_boundary_recode_and_duplicate_uid(ws):
    assert ws.details("f2")["lineCodeEditable"]
    before = ws.details("f2")["points"]
    ws.change_line_code("f2", "2364", **auth(ws))
    assert ws.details("f2")["points"] == before
    assert ws.details("f2")["lineCodeEditable"]
    duplicate = (MapBuilder()
                 .object("2364", "SAME", {}, [(0, 0), (1, 2)], closed=False)
                 .object("5214", "SAME", {}, [(1, 2), (4, 5)], closed=False)
                 .build())
    ws.load_map(duplicate, "duplicate.MAP")
    assert not ws.details("f0")["lineCodeEditable"]
    with pytest.raises(ValueError):
        ws.change_line_code("f0", "6000", **auth(ws))


def test_api_changes_only_selected_line():
    app = create_app()
    with TestClient(app) as client:
        headers = {"X-GeoStudio-Token": app.state.api_token}
        response = client.post("/api/map", content=source_map(),
                               headers={**headers, "X-Map-Name": "lines.MAP"})
        assert response.status_code == 200
        status = response.json()
        body = {"documentToken": status["documentToken"],
                "revision": status["revision"], "code": "5214"}
        response = client.patch("/api/object/f0/code", json=body, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["object"]["code"] == "5214"
        assert client.patch("/api/object/f0/code", json=body, headers=headers).status_code == 409
        body["revision"] = response.json()["revision"]
        assert client.patch("/api/object/f1/code", json=body, headers=headers).status_code == 400
        assert client.get("/api/object/f0", headers=headers).json()["code"] == "5214"


def test_inspector_line_code_controls():
    root = Path(__file__).resolve().parents[1] / "geostudio/web_app/static"
    html = (root / "index.html").read_text(encoding="utf-8")
    js = (root / "map.js").read_text(encoding="utf-8")
    for identifier in ("inspector-line-code-section", "inspector-line-code-form",
                       "inspector-line-code", "inspector-line-code-apply"):
        assert f'id="{identifier}"' in html
        assert f'"{identifier}"' in js
    assert "saveInspectorLineCode" in js
    assert 'encodeURIComponent(detail.id)+"/code"' in js
    assert 'method:"PATCH"' in js
    assert "lineCodeEditable" in js


def test_inspector_line_cards_are_themed_and_show_live_pattern():
    root = Path(__file__).resolve().parents[1] / "geostudio/web_app/static"
    html = (root / "index.html").read_text(encoding="utf-8")
    css = (root / "styles.css").read_text(encoding="utf-8")
    js = (root / "map.js").read_text(encoding="utf-8")
    # Other inspector sections (e.g. polygon fill) reuse the same themed card.
    for section in ("inspector-line-code-section", "inspector-line-style-section"):
        assert f'class="inspector-section inspector-line-card" id="{section}" hidden' in html
    assert 'id="inspector-line-style-sample"' in html
    assert 'id="inspector-line-custom-style"' in html
    assert 'stroke-dasharray",valid.join(" ")' in js
    assert "updateInspectorLinePreview(dash)" in js
    assert ".inspector-line-card[hidden]" in css
    assert "var(--ui-input)" in css and ".inspector-line-code-row" in css
