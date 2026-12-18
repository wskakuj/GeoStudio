"""Privacy, read-only export and local Share API regressions."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import MapBuilder
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app
from geostudio.web_app.share_snapshot import build_snapshot
from geostudio.web_app.share_client import ShareError, share_base_url


def map_bytes():
    return (MapBuilder()
            .object("5216", "PARCEL-SENSITIVE", {
                "A2": "101", "A3": "143405_2.0009",
                "OWNER": "Właściciel: prywatny", "ADDRESS": "ul. Prywatna 10"},
                points=[(0, 0), (10, 0), (10, 10), (0, 10)])
            .object("5310", "FOREST-SENSITIVE", {
                "A1": "70a", "A2": "LsVI", "SECRET": "Nie udostępniaj"},
                points=[(0, 0), (4, 0), (4, 4), (0, 4)])
            .build())


def workspace():
    ws = PreviewWorkspace()
    ws.load_map(map_bytes(), "private.MAP")
    return ws


def test_share_snapshot_excludes_owner_records_and_editing_tokens():
    ws = workspace()
    raw = build_snapshot(ws, include_attributes=False)
    doc = json.loads(raw)
    assert doc["format"] == "geostudio-share-v1"
    assert doc["options"] == {"attributes": False, "inventory": False}
    assert doc["name"] == "private"
    assert len(doc["features"]) == 2
    assert all(feature["fields"] == {} for feature in doc["features"])
    assert all("registry" not in feature for feature in doc["features"])
    assert all("geometry" in feature and "style" in feature for feature in doc["features"])
    for secret in (b"Wlasciciel", b"Prywatna", b"PARCEL-SENSITIVE",
                   b"FOREST-SENSITIVE", b"documentToken", b":ID["):
        assert secret not in raw


def test_share_snapshot_can_opt_in_numeric_inventory_only():
    ws = workspace()
    ws._parcel_inventory_entries = {
        ("143405_2.0009", "101"): {
            "field": 100.0, "ls": 23.0,
            "owners": [{"name": "Właściciel Testowy", "address": "ul. Prywatna"}],
            "holders": [{"name": "Posiadacz Testowy"}],
            "register": "sekret"
        }
    }
    raw = build_snapshot(ws, include_attributes=True, include_inventory=True)
    data = json.loads(raw)
    parcels = [feature for feature in data["features"] if feature["code"] == "5216"]
    assert parcels[0]["registry"] == {"fieldM2": 100.0, "lsM2": 23.0}
    assert parcels[0]["fields"]["A2"] == "101"
    assert parcels[0]["fields"]["A3"] == "143405_2.0009"
    for secret in ("Właściciel Testowy", "Posiadacz Testowy", "ul. Prywatna",
                   "sekret", "PARCEL-SENSITIVE", "FOREST-SENSITIVE", "SECRET"):
        assert secret not in raw.decode("utf-8")
    assert all("registry" not in f for f in data["features"] if f["code"] != "5216")


def test_share_snapshot_rejects_bad_filter_or_empty_map():
    ws = PreviewWorkspace()
    with pytest.raises(ValueError):
        build_snapshot(ws)
    ws.load_map(map_bytes(), "private.MAP")
    with pytest.raises(ValueError):
        build_snapshot(ws, allowed_codes={"TRICK"})
    with pytest.raises(ValueError):
        build_snapshot(ws, allowed_codes=set())


def test_share_local_preview_readonly_and_publish_requires_online_login():
    app = create_app()
    with TestClient(app) as client:
        headers = {"X-GeoStudio-Token": app.state.api_token}
        uploaded = client.post("/api/map", content=map_bytes(),
                               headers={**headers, "X-Map-Name": "private.MAP"})
        assert uploaded.status_code == 200
        options = {"includeAttributes": False, "includeInventory": False, "days": 30}
        preview = client.post("/api/share/preview", json=options, headers=headers)
        assert preview.status_code == 200, preview.text
        assert preview.json()["features"][0]["fields"] == {}
        assert preview.headers["content-disposition"].startswith("attachment;")
        assert client.get("/api/share").status_code == 403
        assert client.post("/api/share/publish", json=options, headers=headers).status_code == 403
        assert client.delete("/api/share/" + "a" * 24, headers=headers).status_code == 403
        assert client.post("/api/share/preview", content=b"{", headers=headers).status_code == 400
        assert client.post("/api/share/preview", json={"notAllowed": True}, headers=headers).status_code == 400
        assert client.get("/api/share/config", headers=headers).status_code == 200
        assert client.get("/api/share/config").status_code == 403


def test_share_remote_origin_must_be_https_workers_dev(monkeypatch):
    from geostudio.web_app import firebase_settings
    monkeypatch.setattr(firebase_settings, "SHARE_URL", "", raising=False)
    monkeypatch.setenv("GEOSTUDIO_SHARE_URL", "https://geostudio-share.example.workers.dev")
    assert share_base_url() == "https://geostudio-share.example.workers.dev"
    for bad in ("http://geostudio-share.example.workers.dev",
                "https://evil.example.com", "https://workers.dev",
                "https://geostudio-share.example.workers.dev.evil.invalid",
                "https://geostudio-share.example.workers.dev/path",
                "https://username@geostudio-share.example.workers.dev"):
        monkeypatch.setenv("GEOSTUDIO_SHARE_URL", bad)
        with pytest.raises(ShareError):
            share_base_url()


def test_share_ui_and_worker_are_separate_from_local_editor():
    root = Path(__file__).resolve().parents[1]
    html = (root / "geostudio/web_app/static/tabs.html").read_text(encoding="utf-8")
    script = (root / "geostudio/web_app/static/tabs.js").read_text(encoding="utf-8")
    worker = (root / "share/cloudflare/worker.mjs").read_text(encoding="utf-8")
    viewer = (root / "geostudio/web_app/static/share/viewer.html").read_text(encoding="utf-8")
    for identifier in ("share-open", "share-dialog", "share-source", "share-list",
                       "share-space", "share-publish", "share-inventory", "share-refresh"):
        assert 'id="' + identifier + '"' in html
        assert '"'+identifier+'"' in script
    assert "/api/share/publish" in script and "/api/share/" in script
    assert "localhost" not in worker.lower()  # worker must not proxy desktop endpoints
    assert 'format' in worker and "validateSnapshot" in worker
    assert "Mapa tylko do odczytu" in viewer and "/api/map" not in viewer


def test_s5_local_routes_proxy_notes_only_with_online_identity(monkeypatch):
    from geostudio.web_app import share_client

    class Gate:
        def allows_http(self, method, path):
            return True

        def share_identity(self):
            return "mock-firebase-identity"

    calls = []

    def remote(method, path, identity, payload=None):
        calls.append((method, path, identity, payload))
        return {"notes": []} if method == "GET" else {"id": "a" * 24, "allowNotes": True}

    monkeypatch.setattr(share_client, "call_share", remote)
    app = create_app(access_gate=Gate())
    path = "/api/share/" + "a" * 24 + "/notes"
    with TestClient(app) as client:
        headers = {"X-GeoStudio-Token": app.state.api_token}
        assert client.get(path).status_code == 403
        assert client.get("/api/share/bad/notes", headers=headers).status_code == 400
        assert client.get(path, headers=headers).json() == {"notes": []}
        assert calls == [("GET", "/api/shares/" + "a" * 24 + "/notes",
                          "mock-firebase-identity", None)]
        map_hdr = {**headers, "X-Map-Name": "private.MAP"}
        assert client.post("/api/map", content=map_bytes(), headers=map_hdr).status_code == 200
        assert client.post("/api/share/publish", json={"allowNotes": "yes"},
                           headers=headers).status_code == 400
        preview = client.post("/api/share/preview", json={"allowNotes": True}, headers=headers)
        assert preview.status_code == 200 and "allowNotes" not in preview.json()["options"]
        response = client.post("/api/share/publish", json={"allowNotes": True}, headers=headers)
        assert response.status_code == 200
        assert calls[-1][3]["allowNotes"] is True
        assert "allowNotes" not in calls[-1][3]["snapshot"]["options"]


def test_s8_focus_live_editor_only_on_exact_geometry_and_name():
    from geostudio.web_app.share_snapshot import match_note_location
    ws = workspace()
    snapshot = json.loads(build_snapshot(ws, include_attributes=False))
    pin = {"kind": "pin", "point": [2, -2]}
    assert match_note_location(ws, snapshot, pin)["extent"] == [2, -2, 2, -2]
    items = {"kind": "features", "items": [{"index": 0}, {"index": 1}]}
    extent = match_note_location(ws, snapshot, items)["extent"]
    assert extent[0] < extent[2] and extent[1] < extent[3]
    assert match_note_location(ws, {**snapshot, "name": "similar"}, pin) is None
    snapshot["features"][0]["geometry"][0][0][0] += 1
    assert match_note_location(ws, snapshot, pin) is None


def test_s6_s7_s8_local_proxy_scopes_and_does_not_send_tab_ids(monkeypatch):
    from geostudio.web_app import share_client

    class Gate:
        def allows_http(self, method, path):
            return True

        def share_identity(self):
            return "owner-session"

    calls = []

    def remote(method, path, identity, payload=None):
        calls.append((method, path, identity, payload))
        return {"ok": True}

    monkeypatch.setattr(share_client, "call_share", remote)
    app = create_app(access_gate=Gate())
    path = "/api/share/" + "a" * 24 + "/notes/d34db33f-1111-2222-3333-444444444444"
    worker_path = path.replace("/api/share/", "/api/shares/")
    with TestClient(app) as client:
        auth = {"X-GeoStudio-Token": app.state.api_token}
        assert client.get(path).status_code == 403
        assert client.get("/api/share/notifications", headers=auth).status_code == 200
        assert client.get(path, headers=auth).status_code == 200
        assert client.post(path, headers=auth, json={"text": "Test"}).status_code == 200
        assert client.post(path+"/seen", headers=auth, json={"guestSeq": 0}).status_code == 200
        assert client.get(path+"/locate?documents=local-tab-id", headers=auth).status_code == 200
        assert [x[:2] for x in calls] == [
            ("GET", "/api/shares/notifications"), ("GET", worker_path),
            ("POST", worker_path), ("POST", worker_path+"/seen"), ("GET", worker_path+"/locate"),
        ]
        assert all(x[2] == "owner-session" for x in calls)
        assert not any("local-tab-id" in str(x) for x in calls)


def test_s9_s11_local_protection_action_and_archive_are_owner_only(monkeypatch):
    from geostudio.web_app import share_client

    class Gate:
        def allows_http(self, method, path):
            return True

        def share_identity(self):
            return "owner-session"

    authorized = []

    def proxy(method, path, identity, payload=None):
        authorized.append((method, path, identity, payload))
        return {"ok": True}

    monkeypatch.setattr(share_client, "call_share", proxy)
    app = create_app(access_gate=Gate())
    local = "/api/share/" + "a" * 24
    remote = local.replace("/api/share/", "/api/shares/")
    with TestClient(app) as client:
        auth = {"X-GeoStudio-Token": app.state.api_token}
        assert client.get(local+"/archive").status_code == 403
        assert client.get(local+"/archive?after=1", headers=auth).status_code == 400
        assert client.get(local+"/archive", headers=auth).status_code == 200
        assert client.get(local+"/archive?after=100&until=99", headers=auth).status_code == 200
        assert client.patch(local, headers=auth, json={"action": "rotate-code"}).status_code == 200
        assert client.patch(local, headers=auth, json={"action": "rename", "name": "Fikcyjna"}).status_code == 200
        assert client.patch(local, headers=auth, json={"action": "rename", "name": 0}).status_code == 400
        assert authorized == [
            ("GET", remote+"/archive", "owner-session", None),
            ("GET", remote+"/archive?after=100&until=99", "owner-session", None),
            ("PATCH", remote, "owner-session", {"action": "rotate-code"}),
            ("PATCH", remote, "owner-session", {"action": "rename", "name": "Fikcyjna"}),
        ]


def test_review_and_inbox_proxy_scoped_to_owner(monkeypatch):
    from geostudio.web_app import share_client

    class Gate:
        def allows_http(self, method, path):
            return True

        def share_identity(self):
            return "owner-session"

    authorized = []

    def proxy(method, path, identity, payload=None):
        authorized.append((method, path, identity, payload))
        return {"ok": True}

    monkeypatch.setattr(share_client, "call_share", proxy)
    app = create_app(access_gate=Gate())
    note = "d34db33f-1111-2222-3333-444444444444"
    local = "/api/share/" + "a" * 24 + "/notes/" + note + "/review"
    with TestClient(app) as client:
        auth = {"X-GeoStudio-Token": app.state.api_token}
        assert client.get("/api/share/inbox").status_code == 403
        assert client.get("/api/share/inbox?filter=wrong", headers=auth).status_code == 400
        assert client.get("/api/share/inbox?filter=all&cursor=1%3A"+note, headers=auth).status_code == 200
        assert client.post(local, headers=auth, json={"reviewed": 1}).status_code == 400
        assert client.post(local, headers=auth, json={"reviewed": True}).status_code == 200
        assert authorized == [
            ("GET", "/api/shares/inbox?filter=all&cursor=1%3A"+note, "owner-session", None),
            ("POST", local.replace("/api/share/","/api/shares/"), "owner-session", {"reviewed": True}),
        ]


def test_native_note_overlay_strokes_exact_geometry_and_keeps_enclaves():
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("Node not installed")
    path = Path(__file__).resolve().parents[1] / "geostudio/web_app/static/map.js"
    script = r"""
const fs=require("fs"),assert=require("node:assert/strict");
const calls=[];
const ctx=new Proxy({}, {get(target,key){return target[key]||((...args)=>calls.push([key,...args]));}});
const state={edit:{documentToken:"origin",revision:2},shareNoteHighlight:{token:"origin",revision:2,
 marker:{features:[{closed:true,geometry:[[[0,0],[10,0],[10,10]],[[2,2],[4,2],[4,4]]]}]}}};
const worldToScreen=(x,y)=>({x,y});
const source=fs.readFileSync(process.argv[1],"utf8");
eval(source.slice(source.indexOf("  function drawSharedNoteHighlight()"),source.indexOf("  function draw() {"))+
 "\ndrawSharedNoteHighlight();");
assert.equal(calls.filter(c=>c[0]==="closePath").length,2);
assert.deepEqual(calls.filter(c=>c[0]==="fill"),[["fill","evenodd"]]);
assert.equal(calls.filter(c=>c[0]==="stroke").length,2);
state.edit.revision=3;calls.length=0;
eval(source.slice(source.indexOf("  function drawSharedNoteHighlight()"),source.indexOf("  function draw() {"))+
 "\ndrawSharedNoteHighlight();");
assert.deepEqual(calls,[]);
"""
    subprocess.run([node, "-e", script, str(path)], check=True, timeout=15)


def test_share_can_decode_legacy_labels_without_modifying_map_or_title():
    # A3 (hex) means Ó in classic Mazovia, Ł in Windows-1250.
    raw = (MapBuilder().object("5310", "synthetic", {"A1": "12a", "TX": "REPLACE",
                             "SECRET": "Dane prywatne"},
                             points=[(0, 0), (10, 0), (10, 10), (0, 10)]).build()
           .replace(b"REPLACE", b"P\xa3\x9cNOC?"))
    original = PreviewWorkspace()
    original.load_map(raw, "PÓŁNOC.MAP")
    before = b"".join(original._doc.lines)
    windows = json.loads(build_snapshot(original))
    legacy = json.loads(build_snapshot(original, attribute_encoding="mazovia"))
    assert windows["features"][0]["fields"]["TX"].startswith("PŁ")
    assert legacy["name"] == "PÓŁNOC"
    assert legacy["features"][0]["fields"] == {"A1": "12a", "TX": "PÓŁNOC?"}
    assert legacy["features"][0]["geometry"] == windows["features"][0]["geometry"]
    assert b"".join(original._doc.lines) == before
    assert json.loads(build_snapshot(original, include_attributes=False,
                                     attribute_encoding="mazovia"))["features"][0]["fields"] == {}
    with pytest.raises(ValueError, match="kodowanie"):
        build_snapshot(original, attribute_encoding="utf-8")


def test_share_preview_preserves_polish_filename_from_browser():
    from urllib.parse import quote

    with TestClient(create_app()) as client:
        headers = {"X-GeoStudio-Token": client.app.state.api_token}
        assert client.post("/api/map", content=map_bytes(),
                           headers={**headers, "X-Map-Name": quote("PÓŁNOC – Żółć.MAP")}).status_code == 200
        assert client.post("/api/share/preview", json={"attributeEncoding":"mazovia"},
                           headers=headers).json()["name"] == "PÓŁNOC – Żółć"
        assert client.post("/api/share/preview", json={"attributeEncoding":[]},
                           headers=headers).status_code == 400
