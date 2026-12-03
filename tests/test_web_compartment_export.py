"""Native MAP subsets preserve all records and explicit review objects."""
from io import BytesIO
from zipfile import ZipFile

import pytest

from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.data import PreviewWorkspace


def auth(ws):
    status = ws.editing_status()
    return dict(document_token=status["documentToken"], revision=status["revision"])


def setup():
    builder = (MapBuilder(ext=(5000, 0, 0, 100, 100))
        .object("5214", "OUTER", {}, [(0, 0), (100, 0), (100, 100), (0, 100)])
        .object("5214", "DIVIDER", {}, [(50, 0), (50, 100)], closed=False)
        .object("5310", "LEFT", {"A1": "70a", "A2": "OL"}, [(10, 10), (20, 10), (20, 20), (10, 20)])
        .raw("L 2 0.000 1.000 0.0000000 1.0000000 21")
        .raw(":UNKNOWN[zachowaj]")
        .object("5310", "RIGHT", {"A1": "71a"}, [(70, 10), (80, 10), (80, 20), (70, 20)])
        .object("5310", "CROSS", {"A1": "70b"}, [(45, 30), (55, 30), (55, 40), (45, 40)])
        .object("5216", "PARCEL", {"A2": "9"}, [(30, 50), (70, 50), (70, 60), (30, 60)])
        .object("5220", "USE", {"A2": "LsIII"}, [(10, 70), (40, 70), (40, 80), (10, 80)])
        .object("5310", "OUTSIDE", {"A1": "72a"}, [(120, 10), (130, 10), (130, 20), (120, 20)])
        .object("6900", "N70", {"TX": "70"}, [(25, 30), (25, 31)], closed=False)
        .object("6900", "N71", {"TX": "71"}, [(75, 30), (75, 31)], closed=False))
    ws = PreviewWorkspace()
    ws.load_map(builder.build(), "oddzialy.MAP")
    return ws


def test_partition_archive_keeps_complete_objects_and_source_unchanged():
    ws = setup()
    before = ws._doc.to_bytes()
    status = ws.editing_status()
    ready = ws.prepare_compartment_export(**auth(ws))
    assert ready["compartments"] == 2
    assert ready["reviewObjects"] == 2
    assert ready["sharedObjects"] == 3  # outer boundary, divider, parcel
    assert ws._doc.to_bytes() == before
    assert ws.editing_status() == status
    name, raw = ws.download_compartment_export(**auth(ws), ticket=ready["ticket"])
    assert name.endswith(".zip")
    original = GeoMap(before)
    with ZipFile(BytesIO(raw)) as archive:
        assert set(archive.namelist()) == {
            "Oddzial_001_70.MAP", "Oddzial_002_71.MAP",
            "DO_SPRAWDZENIA.MAP", "Raport_podzialu.txt"}
        maps = [GeoMap(archive.read(name)) for name in
                ("Oddzial_001_70.MAP", "Oddzial_002_71.MAP", "DO_SPRAWDZENIA.MAP")]
        assert set(maps[0].by_id) == {"OUTER", "DIVIDER", "LEFT", "PARCEL", "USE", "N70"}
        assert set(maps[1].by_id) == {"OUTER", "DIVIDER", "RIGHT", "PARCEL", "N71"}
        assert set(maps[2].by_id) == {"CROSS", "OUTSIDE"}
        for doc in maps:
            assert doc.checksum_valid
            assert doc.declared_lines == len(doc.lines)
            coords = [(p.x,p.y) for obj in doc.objects for p in obj.points]
            assert doc.declared_extent == (min(x for x,y in coords), min(y for x,y in coords),
                                           max(x for x,y in coords), max(y for x,y in coords))
            for obj in doc.objects:
                src = original.by_id[obj.uid]
                assert doc.lines[obj.start:obj.end] == original.lines[src.start:src.end]
        report = archive.read("Raport_podzialu.txt").decode("utf-8-sig")
        assert "CROSS" in report and "OUTSIDE" in report and "PARCEL" in report
        assert "pełna kopia" in report


def test_export_requires_closed_areas_and_current_revision():
    ws = PreviewWorkspace()
    ws.load_map(MapBuilder().object().build(), "no-areas.MAP")
    with pytest.raises(ValueError, match="Brak zamkniętych oddziałów"):
        ws.prepare_compartment_export(**auth(ws))
    ws = setup()
    with pytest.raises(RuntimeError):
        ws.prepare_compartment_export(document_token="wrong", revision=auth(ws)["revision"])
    ready = ws.prepare_compartment_export(**auth(ws))
    old = auth(ws)
    ws.edit_fields("f2", {"A1":"70z"}, **old)
    with pytest.raises(RuntimeError):
        ws.download_compartment_export(**old, ticket=ready["ticket"])
    with pytest.raises(RuntimeError):
        ws.generated_export(ready["ticket"])


def test_native_partition_refuses_reversible_masks_instead_of_losing_them():
    ws = setup()
    ws._raise_to_top(["LEFT"])
    with pytest.raises(ValueError, match="odwracalne wycięcia"):
        ws.prepare_compartment_export(**auth(ws))
