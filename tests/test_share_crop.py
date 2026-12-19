"""Desktop Share crops the geometry locally, before preview and upload."""
import json

import pytest
from fastapi.testclient import TestClient
from shapely.geometry import Polygon

from conftest import DEFAULT_STYLE, MapBuilder, point_record
from geostudio.web_app import share_client
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app
from geostudio.web_app.share_snapshot import build_snapshot, match_note_location


def crop_map():
    b = MapBuilder().raw(f"*5216 {DEFAULT_STYLE}").field("ID", "P1")
    b.field("A2", "101").field("A3", "143405_2.0009").field("OWNER", "SECRET")
    for ring in (
        [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)],
        [(3, 3), (6, 3), (6, 6), (3, 6), (3, 3)],
    ):
        for i, (x, y) in enumerate(ring):
            b.raw(point_record(x, y, 0 if i == len(ring)-1 else 1))
    b.object("5214", "LINE", points=[(4, -2), (4, 12)], closed=False)
    b.object("6900", "HERE", {"TX": "7"}, [(7, -2), (7, 10)], closed=False)
    b.object("6900", "OUTSIDE_ANCHOR", {"TX": "OUTSIDE"},
             [(7, -18), (7, 6)], closed=False)
    b.object("6900", "POINT", {"TX": "Punkt"}, [(2, 2)], closed=False)
    b.object("5310", "ELSEWHERE", {"A1": "NO-CROP"},
             [(20, 20), (22, 20), (22, 22), (20, 22)])
    return b.build()


def selected(ws, bounds=None):
    return {"bounds": bounds or [1, -8, 8, -1],
            "documentToken": ws._document_token, "revision": ws._revision}


def assert_crop(snapshot):
    assert snapshot["bounds"] == [1, -8, 8, -1]
    features = snapshot["features"]
    assert [f["code"] for f in features] == ["5216", "5214", "6900", "6900"]
    for f in features:
        assert all(1 <= x <= 8 and -8 <= y <= -1 for ring in f["geometry"] for x, y in ring)
    area, line, caption, point = features
    assert area["areaM2"] == 40
    assert len(area["geometry"]) == 2
    assert Polygon(area["geometry"][0], area["geometry"][1:]).area == 40
    assert area["fields"] == {"A2": "101", "A3": "143405_2.0009"}
    assert "registry" not in area
    assert line["geometry"] == [[[1, -4], [8, -4]]]
    assert caption["geometry"] == [[[4, -7]]]
    assert point["geometry"] == [[[2, -2]]]
    assert caption["fields"]["TX"] == "7"


def test_crop_polygon_holes_part_lines_point_caption_and_registry():
    ws = PreviewWorkspace()
    ws.load_map(crop_map(), "fixture.MAP")
    ws._parcel_inventory_entries = {("143405_2.0009", "101"): {"field": 91., "ls": 23.}}
    full = json.loads(build_snapshot(ws, include_inventory=True))
    assert full["features"][0]["registry"]["fieldM2"] == 91
    cropped = json.loads(build_snapshot(ws, include_inventory=True, crop=selected(ws)))
    assert_crop(cropped)
    assert "documentToken" not in cropped
    assert cropped == json.loads(build_snapshot(ws, include_inventory=True,
                                                crop=selected(ws))) | {"createdAt": cropped["createdAt"]}
    # Match the untouched full snapshot; a note on a crop opens in the known
    # published view rather than incorrectly indexing an object in the editor.
    anchor = {"kind": "features", "items": [{"index": 1}]}
    assert match_note_location(ws, full, anchor) is not None
    assert match_note_location(ws, cropped, anchor) is None


@pytest.mark.parametrize("bounds", [
    [1, 0, 0, 1], [1, 0, 1.00001, 1], [0, 0, float("inf"), 1],
    [False, 0, 1, 1], [0, 1, 2], [1e30, 0, 1e31, 1], [-100, 50, -99, 60],
])
def test_bad_empty_or_disjoint_crop_fails_closed(bounds):
    ws = PreviewWorkspace()
    ws.load_map(crop_map(), "fixture.MAP")
    with pytest.raises(ValueError):
        build_snapshot(ws, crop=selected(ws, bounds))


def test_preview_matches_publication_and_rejects_stale_crop(monkeypatch):
    class Gate:
        def allows_http(self, method, path):
            return True

        def share_identity(self):
            return "owner-session"

    uploads = []

    def upload(method, path, identity, data):
        uploads.append((method, path, identity, data))
        return {"id": "a" * 24, "allowNotes": True}

    monkeypatch.setattr(share_client, "call_share", upload)
    ws = PreviewWorkspace()
    ws.load_map(crop_map(), "fixture.MAP")
    app = create_app(ws, access_gate=Gate())
    with TestClient(app) as client:
        headers = {"X-GeoStudio-Token": app.state.api_token}
        options = {"crop": selected(ws), "includeAttributes": True, "allowNotes": True}
        preview = client.post("/api/share/preview", json=options, headers=headers)
        assert preview.status_code == 200, preview.text
        assert_crop(preview.json())
        assert not uploads
        assert client.post("/api/share/publish", json=options, headers=headers).status_code == 200
        method, path, identity, payload = uploads[0]
        assert (method, path, identity) == ("POST", "/api/shares", "owner-session")
        assert payload["allowNotes"]
        assert not set(payload).intersection({"crop", "documentToken", "revision"})
        assert payload["snapshot"] == preview.json() | {"createdAt": payload["snapshot"]["createdAt"]}
        for stale in (dict(options["crop"], documentToken="OTHER"),
                      dict(options["crop"], revision=options["crop"]["revision"]+1),
                      {}, None):
            for route in ("preview", "publish"):
                assert client.post("/api/share/"+route,
                                   json=dict(options, crop=stale), headers=headers).status_code == 400
        assert len(uploads) == 1


def test_thin_clipped_corner_keeps_exact_frame_and_original_map(monkeypatch):
    # Normal-sized, valid source triangle whose intersection is thinner
    # than the usual 0.0001 m serialization grid in the Y direction.
    east, north = 520000, 580000
    source = (MapBuilder()
              .object("5216", "THIN", {"A2": "101", "OWNER": "PRIVATE"},
                      [(north, east), (north - .05, east + 1.001),
                       (north - .1, east)])
              .object("5310", "OUTSIDE", {"A1": "NO-CROP"},
                      [(north, east), (north, east-2), (north-1, east-2),
                       (north-1, east)])
              .build())
    ws = PreviewWorkspace()
    ws.load_map(source, "corner.MAP")
    before = tuple(ws._doc.lines)
    bounds = [east+1.0009, -north-.2, east+2, -north+.1]
    class Gate:
        def allows_http(self, method, path): return True
        def share_identity(self): return "owner-session"

    uploads = []

    def upload(method, path, identity, data):
        uploads.append(data["snapshot"])
        return {"id": "a" * 24}

    monkeypatch.setattr(share_client, "call_share", upload)
    app = create_app(ws, access_gate=Gate())
    with TestClient(app) as client:
        headers = {"X-GeoStudio-Token": app.state.api_token}
        options = {"crop": selected(ws, bounds), "includeInventory": True, "includeAttributes": True}
        preview = client.post("/api/share/preview", json=options, headers=headers)
        assert preview.status_code == 200, preview.text
        assert not uploads
        publish = client.post("/api/share/publish", json=options, headers=headers)
        assert publish.status_code == 200, publish.text
        result = preview.json()
        assert len(uploads) == 1
        assert uploads[0] == result | {"createdAt": uploads[0]["createdAt"]}
    assert result["bounds"] == bounds
    assert len(result["features"]) == 1
    feature = result["features"][0]
    assert feature["fields"] == {"A2": "101"}
    assert "registry" not in feature
    (ring,) = feature["geometry"]
    assert Polygon(ring).is_valid and Polygon(ring).area > 0
    assert len({y for x, y in ring}) >= 3
    assert all(bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3] for x, y in ring)
    assert tuple(ws._doc.lines) == before


def test_invalid_source_stays_blocked_instead_of_silently_disappearing():
    source = MapBuilder().object("5310", "BOW",
                                points=[(0, 0), (1, 2), (1, 0), (0, 2)]).build()
    ws = PreviewWorkspace()
    ws.load_map(source, "invalid.MAP")
    with pytest.raises(ValueError, match="Nie można bezpiecznie przyciąć obiektu"):
        build_snapshot(ws, crop=selected(ws, [1, -2, 3, 1]))
