"""The first drawn connector introduces a new visible layer and extent."""
from pathlib import Path
import shutil
import subprocess

import pytest

from conftest import MapBuilder
from geostudio.web_app.data import PreviewWorkspace


def test_created_connector_is_native_visible_geometry():
    ws = PreviewWorkspace()
    ws.load_map(MapBuilder().object().build(), "test.MAP")
    status = ws.editing_status()
    operation = {"action": "create_line", "code": "4100", "fields": {},
                 "points": [[100, 200], [100, 205], [110, 200], [110, 205]]}
    context = {"document_token": status["documentToken"], "revision": status["revision"]}
    plan = ws.preview_geometry_operation(operation, **context)
    result = ws.apply_geometry_operation(operation, preview_key=plan["previewKey"], **context)
    meta = ws.metadata()
    layer = next(layer for layer in meta["layers"] if "4100" in layer["name"])
    assert layer["count"] == 1
    feature = next(f for f in ws.viewport(tuple(meta["bounds"]))["features"] if f["code"] == "4100")
    assert feature["id"] == result["createdIds"][0]
    assert feature["style"]["drawStroke"]
    assert feature["geometry"] == [[[200., -100.], [205., -100.], [200., -110.], [205., -110.]]]


def test_connector_refreshes_new_layer_in_actual_javascript():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node required for JS regression")
    script = r"""
const assert = require("node:assert/strict"), fs = require("node:fs");
const source = fs.readFileSync(process.argv[1], "utf8");
const section = (start,end) => source.slice(source.indexOf(start),source.indexOf(end,source.indexOf(start)));
const state={meta:{layers:[{name:"Działki"}],bounds:[0,0,10,10]},
  visibleLayers:new Set(["Działki"]),drawPoints:[[100,200],[120,200]],
  edit:{documentToken:"map",revision:0},inspectorCache:new Map()};
const updated={documentToken:"map",revision:1,createdIds:["f1"]};
const meta={...updated,layers:[{name:"Działki"},{name:"Łączniki · 4100"}],
  bounds:[0,-120,210,10],objectCount:2,vertexCount:9};
let fetched=false,notice="";
const api=async (path,options)=>{
  if(path==="/api/geometry/preview"){
    const body=JSON.parse(options.body);assert.equal(body.operation.code,"4100");
    assert.equal(body.operation.points.length,4);return {previewKey:"key",canApply:true};
  }
  if(path==="/api/geometry/apply")return updated;
  if(path==="/api/map")return meta;
  throw Error(path);
};
const run=new Function("state","api","editRequestBody","updateEditState","inform","$","display",
  "renderLayers","refreshViewport","updateInspector","requestDraw",
  section("  async function refreshEditedDocument(","  async function saveAttributeChanges(")+
  section("  function connectorPoints(","  async function finishGeometryDrawing(")+";return finishConnector;")(
    state,api,()=>state.edit,s=>{state.edit=s;},message=>{notice=message;},()=>({}),String,
    ()=>{},async()=>{fetched=true;assert.ok(state.visibleLayers.has("Łączniki · 4100"));},
    ()=>{},()=>{});
run().then(()=>{
  assert.equal(state.meta,meta);assert.equal(fetched,true);
  assert.match(notice,/Dodano łącznik/);assert.equal(state.editBusy,false);
}).catch(error=>{console.error(error);process.exitCode=1;});
"""
    js = Path(__file__).resolve().parents[1] / "geostudio/web_app/static/map.js"
    result = subprocess.run([node, "-e", script, str(js)], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
