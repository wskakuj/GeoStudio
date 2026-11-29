"""Geometry comparison: partial references, new IDs, holes and no edits."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app import map_compare
from geostudio.web_app.server import create_app


def square(x0, y0, x1, y1):
    return [(x0,y0),(x0,y1),(x1,y1),(x1,y0)]


def source(*records):
    builder = MapBuilder()
    for uid, a1, points in records:
        builder = builder.object("5310", uid, {"A1": a1}, points)
    return builder.build()


def snap(content, **kwargs):
    return map_compare.snapshot(GeoMap(content).objects, name="map.MAP", **kwargs)


def test_partial_reference_different_ids_and_missing_a1():
    manual = source(("manual", "4", square(0,0,10,10)))
    auto = source(("auto", "", square(0,0,10,10)),
                  ("other", "", square(30,0,40,10)))
    report = map_compare.compare(snap(manual), snap(auto))
    assert report["matched"] == 1
    assert report["coverage"] == pytest.approx(1)
    assert report["meanIoU"] == pytest.approx(1)
    assert report["a1"] == {"missing": 1}
    assert report["candidateOutsideReference"] == 1
    assert report["rows"][0]["candidateId"] == "auto"
    assert report["rows"][0]["boundaryDistance"] == 0
    assert report["rows"][0]["preview"]["candidates"]


def test_shift_has_expected_area_coverage_and_iou():
    ref = source(("r","2",square(0,0,10,10)))
    auto = source(("c","3",square(1,0,11,10)))
    result = map_compare.compare(snap(ref), snap(auto))
    assert result["coverage"] == pytest.approx(.9)
    assert result["uncoveredArea"] == pytest.approx(10)
    assert result["meanIoU"] == pytest.approx(90/110)
    assert result["a1"]["different"] == 1
    assert result["rows"][0]["boundaryDistance"] == pytest.approx(1)
    assert result["rows"][0]["areaDelta"] == 0


def test_split_merge_and_duplicate_never_look_like_unique_match():
    ref = source(("r","1",square(0,0,10,10)))
    split = source(("a","",square(0,0,5,10)),
                   ("b","",square(5,0,10,10)))
    result = map_compare.compare(snap(ref), snap(split))
    assert result["review"] == 1 and result["matched"] == 0
    assert result["coverage"] == pytest.approx(1)
    row = result["rows"][0]
    assert row["overlapCount"] == 2 and row["candidateId"] is None
    assert len(row["preview"]["candidates"]) == 2
    result = map_compare.compare(snap(split), snap(ref))
    assert result["review"] == 2 and result["matched"] == 0
    duplicates = source(("a","",square(0,0,10,10)),
                        ("b","",square(0,0,10,10)))
    result = map_compare.compare(snap(ref), snap(duplicates))
    assert result["review"] == 1 and result["coverage"] == pytest.approx(1)


def test_touching_only_missing_and_invalid_records_excluded():
    ref = source(("r","",square(0,0,10,10)))
    cand = source(("touch","",square(10,0,20,10)),
                  ("invalid","",[(0,0),(10,10),(0,10),(10,0)]))
    result = map_compare.compare(snap(ref), snap(cand))
    assert result["missing"] == 1 and result["coverage"] == 0
    assert result["candidate"]["excluded"] == {"invalid": 1}
    assert result["candidateOutsideReference"] == 1
    assert result["meanIoU"] is None


def test_coordinate_systems_and_limits(monkeypatch):
    raw = source(("a","",square(0,0,10,10)))
    with pytest.raises(ValueError, match="różne układy"):
        map_compare.compare(snap(raw, epsg=2180), snap(raw, epsg=2177))
    with pytest.raises(ValueError, match="metrach"):
        map_compare.compare(snap(raw, epsg=4326), snap(raw, epsg=4326))
    assert map_compare.compare(snap(raw), snap(raw))["unknownCrs"]
    assert not map_compare.compare(snap(raw, epsg=2180), snap(raw, epsg=2180))["unknownCrs"]
    monkeypatch.setattr(map_compare, "MAX_OBJECTS", 0)
    with pytest.raises(ValueError, match="Za duży"):
        snap(raw)


def test_api_is_scoped_read_only_and_preserves_working_maps():
    app = create_app(multi_document=True)
    client = TestClient(app)
    registry = app.state.documents
    rid, cid = registry.initial_id, registry.create()
    a, b = registry.get(rid).workspace, registry.get(cid).workspace
    raw_a = source(("r","1",square(0,0,10,10)))
    raw_b = source(("c","",square(1,0,11,10)))
    a.load_map(raw_a, "manual.MAP")
    b.load_map(raw_b, "auto.MAP")
    query = {"reference":rid, "candidate":cid, "code":"5310"}
    headers = {"X-GeoStudio-Token": app.state.api_token}
    assert client.get("/api/documents/compare", params=query).status_code == 403
    response = client.get("/api/documents/compare", params=query, headers=headers)
    assert response.status_code == 200
    assert response.json()["matched"] == 1
    assert a.export_copy(a.editing_status()["documentToken"])[1] == raw_a
    assert b.export_copy(b.editing_status()["documentToken"])[1] == raw_b
    assert a.editing_status()["revision"] == b.editing_status()["revision"] == 0
    assert not a.editing_status()["dirty"] and not b.editing_status()["dirty"]
    assert client.get("/api/documents/compare", params={**query,"candidate":rid}, headers=headers).status_code == 400
    assert client.get("/api/documents/compare", params={**query,"candidate":"missing"}, headers=headers).status_code == 404
    assert registry.freeze_for_update()
    try:
        assert client.get("/api/documents/compare", params=query, headers=headers).status_code == 409
    finally:
        registry.unfreeze_update()


def test_tabs_comparison_contract():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "geostudio/web_app/static"
    html = (root / "tabs.html").read_text(encoding="utf-8")
    js = (root / "tabs.js").read_text(encoding="utf-8")
    for identifier in ("compare-maps","compare-dialog","compare-reference","compare-candidate",
                       "compare-code","compare-run","compare-summary","compare-rows","compare-preview"):
        assert f'id="{identifier}"' in html
        assert f'"{identifier}"' in js
    assert "/api/documents/compare?" in js
    assert "compareBusy" in js and '||$("compare-dialog").open' in js
