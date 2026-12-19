"""Orthophoto uses only explicitly exported CRS and a fixed public image request."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from geostudio.web_app import share_client
from geostudio.web_app.server import create_app
from geostudio.web_app.share_snapshot import build_snapshot
from test_share import workspace


def test_local_owner_opt_in_sends_only_supported_crs(monkeypatch):
    class Gate:
        def allows_http(self, method, path):
            return True

        def share_identity(self):
            return 'synthetic-owner'

    uploaded = []
    def remote(method, path, identity, data):
        uploaded.append(data)
        return {'id': 'a' * 24}

    monkeypatch.setattr(share_client, 'call_share', remote)
    ws = workspace()
    ws.map_epsg = 2177
    # Even confirmed workspace metadata is not copied without explicit opt-in.
    assert "orthoEpsg" not in json.loads(build_snapshot(ws))
    app = create_app(ws, access_gate=Gate())
    with TestClient(app) as client:
        headers = {"X-GeoStudio-Token": app.state.api_token}
        assert "orthoEpsg" not in client.post('/api/share/preview', json={}, headers=headers).json()
        preview = client.post('/api/share/preview', json={"orthoEpsg": 2177}, headers=headers)
        assert preview.status_code == 200 and preview.json()["orthoEpsg"] == 2177
        assert client.post('/api/share/publish', json={"orthoEpsg": 2177}, headers=headers).status_code == 200
        assert uploaded[0]['snapshot'] == preview.json() | {'createdAt': uploaded[0]['snapshot']['createdAt']}
        assert set(uploaded[0]['snapshot']) == {'format', 'bounds', 'name', 'features', 'createdAt',
                                                'options', 'orthoEpsg'}
        for bad in (None, "2180", True, 4326, 2180.4):
            assert client.post('/api/share/publish', json={"orthoEpsg":bad}, headers=headers).status_code == 400
        assert client.post('/api/share/publish', json={"wmsUrl":"https://other.invalid"}, headers=headers).status_code == 400
        assert len(uploaded) == 1
        csp = client.get('/viewer.html').headers['content-security-policy']
        assert ("img-src 'self' data: https://mapy.geoportal.gov.pl/wss/service/PZGIK/ORTO/WMS/"
                "StandardResolution; connect-src 'self'") in csp


def test_viewer_wms_request_only_sends_visible_intersection_in_wms111_axis_order():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js unavailable")
    path = Path(__file__).resolve().parents[1] / "geostudio/web_app/static/share/viewer.js"
    script = r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const code=fs.readFileSync(process.argv[1],"utf8");
const logic=code.slice(code.indexOf("const ORTHO_ENDPOINT="),code.indexOf("function clearOrthoPending("));
const request=new Function(logic+";return orthoRequest;")();
const bounds=[500000,-700200,500100,-700100];
const fit={width:400,height:400,scale:2,ox:-999900,oy:1400500};
const frame=request(bounds,2180,fit);
const url=new URL(frame.href),p=url.searchParams;
assert.equal(url.origin,"https://mapy.geoportal.gov.pl");
assert.equal(url.pathname,"/wss/service/PZGIK/ORTO/WMS/StandardResolution");
assert.equal(p.get("VERSION"),"1.1.1");
assert.equal(p.get("SRS"),"EPSG:2180");
assert.equal(p.get("BBOX"),"500000,700100,500100,700200");
assert.deepEqual(frame.bounds,bounds);
assert.deepEqual([...p.keys()].sort(),["BBOX","FORMAT","HEIGHT","LAYERS","REQUEST","SERVICE",
 "SRS","STYLES","TRANSPARENT","VERSION","WIDTH"].sort());
const zoom={...fit,width:500,height:500,scale:10,ox:-5000200,oy:7001800};
assert.equal(new URL(request(bounds,2180,zoom).href).searchParams.get("BBOX"),"500020,700130,500070,700180");
const hires={...fit,width:10000,height:10000,scale:100,ox:-50000000,oy:70020000};
assert.equal(new URL(request(bounds,2180,hires).href).searchParams.get("WIDTH"),"1280");
for(const epsg of [4326,"2180",null,undefined])assert.equal(request(bounds,epsg,fit),null);
assert.equal(request(bounds,2180,{...fit,ox:0}),null);
"""
    result = subprocess.run([node, "-e", script, str(path)], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
