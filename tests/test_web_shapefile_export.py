"""Shapefile datasets use GIS axis order, real DBF and standard ring topology."""
from io import BytesIO
import json
from zipfile import ZipFile

import pytest
import shapefile
from fastapi.testclient import TestClient
from pyproj import CRS, Transformer
from shapely.geometry import shape

from conftest import MapBuilder
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.native_picker import NativeMapPicker
from geostudio.web_app.server import create_app


def map_bytes():
    return (MapBuilder()
            .object("5216", "parcel", {"A2": "Łódź", "A7": "pełna treść"},
                    [(100, 200), (100, 210), (110, 210), (110, 200)])
            .object("5214", "boundary", {}, [(100, 200), (100, 210), (110, 210), (110, 200)])
            .object("4100", "connector", {}, [(120, 200), (125, 210), (130, 200)], closed=False)
            .object("1246", "point", {}, [(150, 280)], closed=False)
            .object("5310", "bad", {}, [(300, 400), (310, 410), (300, 410), (310, 400)])
            .build())


def read_layer(archive, name):
    return shapefile.Reader(shp=BytesIO(archive.read(name+".shp")),
                            shx=BytesIO(archive.read(name+".shx")),
                            dbf=BytesIO(archive.read(name+".dbf")), encoding="utf-8")


def export(workspace, **kwargs):
    status = workspace.editing_status()
    return workspace.export_shp(status["documentToken"], status["revision"], **kwargs)


def test_shp_readback_coordinates_attributes_invalid_geometry_and_crs():
    ws = PreviewWorkspace()
    original = map_bytes()
    ws.load_map(original, "Łódź.MAP", epsg=2180)
    status = ws.editing_status()
    name, payload = export(ws)
    assert name == "Łódź_SHP.zip"
    with ZipFile(BytesIO(payload)) as archive:
        for layer in ("punkty", "linie", "poligony"):
            assert archive.read(layer+".cpg") == b"UTF-8"
            restored_crs = CRS.from_wkt(archive.read(layer+".prj").decode())
            expected_crs = CRS.from_epsg(2180)
            # ESRI WKT1 does not preserve all EPSG axis/authority metadata.
            # Require both the correct recognized CRS and the same projection
            # of real Polish coordinates, using explicit GIS east/north axes.
            assert restored_crs.is_projected
            assert restored_crs.to_epsg() == 2180
            actual = Transformer.from_crs(restored_crs.geodetic_crs, restored_crs,
                                          always_xy=True)
            expected = Transformer.from_crs(expected_crs.geodetic_crs, expected_crs,
                                            always_xy=True)
            for lon, lat in ((19.0, 52.0), (15.5, 50.2), (23.0, 54.0)):
                assert actual.transform(lon, lat, errcheck=True) == pytest.approx(
                    expected.transform(lon, lat, errcheck=True), rel=0, abs=0.001)
        points = read_layer(archive, "punkty")
        assert points.shapeType == shapefile.POINT
        assert list(points.shape(0).points[0]) == [280., 150.]
        lines = read_layer(archive, "linie")
        assert lines.shapeType == shapefile.POLYLINE
        records = {r.record["UID"]: r for r in lines.shapeRecords()}
        assert set(records) == {"boundary", "connector", "bad"}
        assert records["bad"].record["GEOM_NOTE"] == "INVALID_POLYGON"
        assert list(records["connector"].shape.points[0]) == [200., 120.]
        polygons = read_layer(archive, "poligony")
        assert polygons.shapeType == shapefile.POLYGON
        assert polygons.record(0)["A2"] == "Łódź"
        assert shape(polygons.shape(0).__geo_interface__).area == pytest.approx(100.)
        all_fields = [json.loads(row) for row in archive.read("atrybuty.jsonl").splitlines()]
        assert next(row for row in all_fields if row["UID"]=="parcel")["fields"]["A7"] == "pełna treść"
    assert ws.editing_status() == status
    assert ws.export_copy(status["documentToken"])[1] == original


def test_shp_preserves_holes_and_disconnected_polygon_parts():
    builder = MapBuilder().raw("*5216 0").field("ID", "multipart")
    for ring in (
        [(0, 0), (0, 20), (20, 20), (20, 0), (0, 0)],
        [(5, 5), (5, 10), (10, 10), (10, 5), (5, 5)],
        [(40, 50), (40, 60), (50, 60), (50, 50), (40, 50)],
    ):
        for index, (north, east) in enumerate(ring):
            builder.raw(f"P {0 if index == len(ring)-1 else 1} {north}.000 {east}.000")
    ws = PreviewWorkspace()
    ws.load_map(builder.build(), "parts.MAP")
    _, payload = export(ws)
    with ZipFile(BytesIO(payload)) as archive:
        assert "poligony.prj" not in archive.namelist()
        result = shape(read_layer(archive, "poligony").shape(0).__geo_interface__)
        assert result.geom_type == "MultiPolygon"
        assert result.is_valid
        assert result.area == pytest.approx(475.)
        assert sum(len(p.interiors) for p in result.geoms) == 1


def test_shp_http_requires_token_revision_and_valid_bounds():
    app = create_app()
    with TestClient(app) as client:
        headers = {"X-GeoStudio-Token": app.state.api_token}
        meta = client.post("/api/map", headers={**headers, "X-Map-Name": "test.MAP"},
                           content=map_bytes()).json()
        query = {"documentToken": meta["documentToken"], "revision": 0}
        assert client.get("/api/export/shp", params=query).status_code == 403
        assert client.get("/api/export/shp", params={**query, "revision": 1},
                          headers=headers).status_code == 409
        assert client.get("/api/export/shp", params={**query, "epsg": 9999},
                          headers=headers).status_code == 400
        assert client.get("/api/export/shp", params={**query, "bounds": "[0,0,0,1]"},
                          headers=headers).status_code == 400
        good = client.get("/api/export/shp", params={**query, "bounds": "[279,-151,281,-149]"},
                          headers=headers)
        assert good.status_code == 200
        with ZipFile(BytesIO(good.content)) as archive:
            assert "punkty.shp" in archive.namelist()
            assert "linie.shp" not in archive.namelist()
            assert "poligony.shp" not in archive.namelist()


def test_shp_native_save_uses_existing_export_ticket(tmp_path, monkeypatch):
    from geostudio.web_app import native_picker
    ws = PreviewWorkspace()
    ws.load_map(map_bytes(), "test.MAP")
    name, payload = export(ws)
    status = ws.editing_status()
    ticket = ws.store_generated_export(status["documentToken"], status["revision"],
                                       name, "zip", payload)
    target = tmp_path / "wynik.zip"
    monkeypatch.setattr(native_picker, "run_dialog", lambda *a, **kw: str(target))
    picker = NativeMapPicker(ws, settings=tmp_path/"prefs.json")
    assert picker.save_generated_export(ticket)["cancelled"] is False
    assert target.read_bytes() == payload
    with pytest.raises(LookupError):
        ws.generated_export(ticket)
