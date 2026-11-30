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

def test_resize_existing_connector_preserves_native_id_and_history():
    ws = PreviewWorkspace()
    original = [(100,200),(100,205),(110,200),(110,205)]
    changed = [(95,197.5),(95,207.5),(115,197.5),(115,207.5)]
    ws.load_map(MapBuilder().object("4100","link",{},original,closed=False).build(),"test.MAP")
    detail = ws.details("f0")
    assert detail["sourceUid"] == "link"
    def context():
        st = ws.editing_status()
        return dict(document_token=st["documentToken"],revision=st["revision"])
    def coords():
        return [(p["x"],p["y"]) for p in ws.details("f0")["points"]]
    op = {"action":"edit_line","ids":["f0"],"points":[list(p) for p in changed]}
    plan = ws.preview_geometry_operation(op,**context())
    ws.apply_geometry_operation(op,preview_key=plan["previewKey"],**context())
    assert coords() == changed
    assert ws.details("f0")["sourceUid"] == "link"
    assert ws.step_history("undo",**context())["changed"]
    assert coords() == original
    assert ws.step_history("redo",**context())["changed"]
    assert coords() == changed
    _, raw = ws.export_copy(context()["document_token"])
    reopened = PreviewWorkspace()
    reopened.load_map(raw,"reopened.MAP")
    assert reopened.details("f0")["sourceUid"] == "link"
    assert [(p["x"],p["y"]) for p in reopened.details("f0")["points"]] == changed


def test_connector_resize_math_preserves_rotated_center():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node required for JS regression")
    script = r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const source=fs.readFileSync(process.argv[1],"utf8");
const start=source.indexOf("  function connectorDimensions(");
const end=source.indexOf("  async function resizeSelectedConnector(",start);
assert.ok(start>=0&&end>start);
const {connectorDimensions,resizedConnector}=new Function(source.slice(start,end)+";return {connectorDimensions,resizedConnector};")();
const center=[5840000,7523000],angle=.43,u=[Math.cos(angle),Math.sin(angle)];
const points=[[-5,-2.5],[-5,2.5],[5,-2.5],[5,2.5]].map(([a,b])=>({x:center[0]+a*u[0]-b*u[1],y:center[1]+a*u[1]+b*u[0],type:1}));
const detail={code:"4100",pointCount:4,points,closed:false};
const dim=connectorDimensions(detail);
assert.ok(Math.abs(dim.length-10)<.00001);
assert.ok(Math.abs(dim.width-5)<.00001);
const after=resizedConnector(dim,32,12).map(([x,y])=>({x,y,type:1}));
const next=connectorDimensions({...detail,points:after});
assert.ok(Math.abs(next.length-32)<.002);
assert.ok(Math.abs(next.width-12)<.002);
assert.ok(Math.hypot(next.centre[0]-center[0],next.centre[1]-center[1])<.001);
assert.ok(Math.hypot(next.ux-u[0],next.uy-u[1])<.001);
assert.equal(connectorDimensions({...detail,code:"5216"}),null);
assert.equal(connectorDimensions({...detail,closed:true}),null);
"""
    js = Path(__file__).resolve().parents[1] / "geostudio/web_app/static/map.js"
    result = subprocess.run([node,"-e",script,str(js)],capture_output=True,text=True,timeout=20)
    assert result.returncode == 0,result.stdout+result.stderr
