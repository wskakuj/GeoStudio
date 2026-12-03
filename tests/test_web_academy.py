"""Offline Academy uses synthetic MAP data and validates real editor events."""
from pathlib import Path
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from geostudio.geomap import GeoMap
from geostudio.web_app.academy_map import training_map_bytes
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app

STATIC = Path(__file__).resolve().parents[1] / "geostudio" / "web_app" / "static"


def test_synthetic_training_map_is_valid_and_has_room_for_drawing():
    raw = training_map_bytes()
    doc = GeoMap(raw)
    assert doc.checksum_valid
    assert doc.declared_lines == len(doc.lines)
    assert len(doc.objects) == 6
    assert set(doc.by_id) == {
        "ACADEMY-OUTER", "ACADEMY-DIVIDER", "ACADEMY-70A",
        "ACADEMY-70B", "ACADEMY-70C", "ACADEMY-71A",
    }
    ws = PreviewWorkspace()
    metadata = ws.load_map(raw, "Akademia.MAP")
    assert metadata["objectCount"] == 6
    assert metadata["codes"]["5310"] == 4


@pytest.mark.parametrize("multi", [False, True])
def test_academy_resources_are_local_and_read_only(multi):
    app = create_app(multi_document=multi)
    with TestClient(app) as client:
        for path in ["/academy.js", "/academy.css", "/academy-map.MAP"]:
            response = client.get(path)
            assert response.status_code == 200
            assert "no-store" in response.headers["cache-control"]
            assert "'unsafe-inline'" not in response.headers["content-security-policy"]
        assert client.get("/academy-map.MAP").content == training_map_bytes()
        if multi:
            response = client.post("/api/documents", headers={"X-GeoStudio-Token": app.state.api_token})
            assert response.status_code == 201
            page = client.get("/document/" + response.json()["id"])
        else:
            page = client.get("/")
        assert 'id="btn-academy"' in page.text
        assert 'id="empty-academy"' in page.text
        assert 'src="/academy.js"' in page.text
        assert 'href="/academy.css"' in page.text


def test_lesson_engine_tracks_actual_state_and_scopes_to_training_map():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is unavailable")
    result = subprocess.run([node, "--test", str(STATIC.parents[2] / "tests" / "test_web_academy.cjs")],
                            cwd=STATIC, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def test_training_opens_new_tab_and_never_replaces_loaded_standalone_map():
    js = (STATIC / "map.js").read_text(encoding="utf-8")
    tabs = (STATIC / "tabs.js").read_text(encoding="utf-8")
    assert 'if(!host()&&state.meta)throw Error(' in js
    assert 'if(host())return host().openAcademyInNew(file,lesson);' in js
    assert 'if(state.meta||state.editBusy||pickerBusy)throw Error(' in js
    assert 'openAcademyInNew:(file,lesson)=>newTab(false,file,null,null,lesson)' in tabs
    assert 'if(!opened||!editor.startAcademy?.(academyLesson))' in tabs
    assert 'academy?.record("created",request.operation.code)' in js
    assert 'academy?.record("groupMenu")' in js


def test_training_upload_is_independent_of_existing_document():
    app = create_app(multi_document=True)
    with TestClient(app) as client:
        auth = {"X-GeoStudio-Token": app.state.api_token}
        original = client.post("/api/documents", headers=auth).json()["id"]
        training = client.post("/api/documents", headers=auth).json()["id"]
        def scoped(key):
            return {**auth, "X-GeoStudio-Document": key, "X-Map-Name": "source.MAP"}
        raw = training_map_bytes()
        first = client.post("/api/map", headers=scoped(original), content=raw)
        assert first.status_code == 200
        before = client.get("/api/map", headers=scoped(original)).json()
        second = client.post("/api/map", headers={**scoped(training), "X-Map-Name": "Akademia.MAP"}, content=raw)
        assert second.status_code == 200
        assert second.json()["name"] == "Akademia.MAP"
        assert second.json()["documentToken"] != before["documentToken"]
        assert client.get("/api/map", headers=scoped(original)).json() == before
