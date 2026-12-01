import json

from fastapi.testclient import TestClient

from geostudio.web_app import server


def test_number_size_is_persistent_and_does_not_overwrite_other_preferences(tmp_path,monkeypatch):
    path = tmp_path/"preferences.json"
    path.write_text(json.dumps({"last_raster_directory":"C:/rasters"}),encoding="utf-8")
    monkeypatch.setattr(server,"preference_file",lambda:path)
    endpoint = "/api/preferences/number-size"
    app = server.create_app()
    headers = {"X-GeoStudio-Token":app.state.api_token}
    with TestClient(app) as client:
        assert client.get(endpoint).status_code == 403
        assert client.get(endpoint,headers=headers).json() == {"size":90.0}
        assert client.post(endpoint,headers=headers,json={"size":150.5}).json() == {"size":150.5}
        for size in (0,-1,True,"150",10**400):
            assert client.post(endpoint,headers=headers,json={"size":size}).status_code == 400
        assert client.get(endpoint,headers=headers).json() == {"size":150.5}
    restarted = server.create_app()
    with TestClient(restarted) as client:
        assert client.get(endpoint,headers={"X-GeoStudio-Token":restarted.state.api_token}).json() == {"size":150.5}
    assert json.loads(path.read_text(encoding="utf-8"))["last_raster_directory"] == "C:/rasters"
