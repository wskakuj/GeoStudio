from fastapi.testclient import TestClient
from conftest import MapBuilder
from geostudio.web_app.server import create_app
from geostudio.web_app.data import PreviewWorkspace


def test_history_timeline_and_jump_revision_and_undo_redo():
    app=create_app()
    with TestClient(app) as client:
        headers={"X-GeoStudio-Token":app.state.api_token}
        raw=MapBuilder().object("5310","A",{"A1":"1a"}).build()
        loaded=client.post("/api/map",content=raw,headers={**headers,"X-Map-Name":"test.MAP"}).json()
        token=loaded["documentToken"]
        revision=loaded["revision"]
        for value in ("1b","1c"):
            r=client.patch("/api/object/f0/fields",headers=headers,json={
                "documentToken":token,"revision":revision,"changes":{"A1":value}})
            assert r.status_code==200,r.text
            revision=r.json()["revision"]
        path="/api/edit/history"
        report=client.get(path,headers=headers,params={"documentToken":token,"revision":revision}).json()
        assert len(report["states"])==3
        assert report["states"][-1]["current"] and report["states"][0]["saved"]
        first=report["states"][0]["stateId"]
        last=report["states"][-1]["stateId"]
        body={"documentToken":token,"revision":revision,"stateId":first}
        r=client.post(path+"/jump",headers=headers,json=body)
        assert r.status_code==200,r.text
        assert r.json()["canRedo"] and not r.json()["dirty"]
        assert client.post(path+"/jump",headers=headers,json=body).status_code==409
        r=client.post(path+"/jump",headers=headers,json={
            **body,"revision":r.json()["revision"],"stateId":last})
        assert r.status_code==200,r.text
        assert r.json()["canUndo"] and not r.json()["canRedo"] and r.json()["dirty"]
