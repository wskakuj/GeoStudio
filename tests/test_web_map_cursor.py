"""Cursor contrast and rectangle selection must not depend on Windows settings."""
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import unquote
from xml.etree import ElementTree

import pytest

STATIC = Path(__file__).resolve().parents[1] / "geostudio/web_app/static"


def test_map_crosshair_is_an_explicit_black_image_with_center_hotspot():
    css = (STATIC / "styles.css").read_text("utf-8")
    js = (STATIC / "map.js").read_text("utf-8")
    match = re.search(r'--gs-crosshair:\s*url\("data:image/svg\+xml,([^"]+)"\)\s+16 16,\s*crosshair;', css)
    assert match
    svg = ElementTree.fromstring(unquote(match.group(1)))
    assert svg.attrib["width"] == svg.attrib["height"] == "32"
    paths = svg.findall(".//{http://www.w3.org/2000/svg}path")
    assert [p.attrib["stroke"] for p in paths] == ["#ffffff", "#000000"]
    assert float(paths[0].attrib["stroke-width"]) > float(paths[1].attrib["stroke-width"])
    assert paths[0].attrib["d"] == paths[1].attrib["d"]
    assert re.search(r"#map-canvas\s*\{[^}]*cursor:var\(--gs-crosshair\)", css)
    assert ".canvas-shell.block-rect-picking #map-canvas { cursor:var(--gs-crosshair) !important; }" in css
    assert not re.search(r"cursor:\s*crosshair\b", css)
    assert not re.search(r'\.style\.cursor\s*=[^\n]*"none"', js)
    assert "paintCrosshair" not in js and "crosshairAt" not in js
    assert "drawBlockRectangle();" in js
    assert js.index("installBlockRectangleCapture();") < js.index('canvas.addEventListener("pointerdown",ev=>')


def test_block_rectangle_pointer_lifecycle_and_exact_release_position():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    script = r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const code=fs.readFileSync(process.argv[1],"utf8");
const shortcuts=code.slice(code.indexOf("  const shortcutCatalog="),code.indexOf("  const commands = ["));
const part=code.slice(code.indexOf("  function startBlockRectangle(){"),
                      code.indexOf("  function selectedObjectIds()"));
function target(){
  const handlers={};
  return {addEventListener(name,fn){(handlers[name]??=[]).push(fn);},
    async emit(name,props={}){
      const ev={button:0,pointerId:7,x:0,y:0,preventDefault(){this.prevented=true;},
        stopImmediatePropagation(){this.stopped=true;},...props};
      for(const fn of handlers[name]||[]){await fn(ev);if(ev.stopped)break;}
      return ev;
    }};
}
const canvas=target(),window=target(),document=target();
document.querySelector=()=>null;
let capture=null;
canvas.setPointerCapture=id=>{capture=id;};
canvas.hasPointerCapture=id=>capture===id;
canvas.releasePointerCapture=id=>{assert.equal(id,capture);capture=null;};
const classes=new Set(),shell={classList:{add:c=>classes.add(c),remove:c=>classes.delete(c)}};
const elements={"block-code":{value:"5310"},"cursor-coords":{}};
const state={meta:{},editBusy:false,blockRectPicking:false,blockRectDrag:null};
const selected=[],rects=[],notices=[];
let draws=0;
const labelCtx={save(){},restore(){},setLineDash(){},
  fillRect(...p){rects.push(["fill",...p]);},
  strokeRect(...p){rects.push([this.strokeStyle,...p]);}};
const tool=new Function("$","state","canvas","shell","window","document","gcpView",
 "drawingAttributesOpen","activeTrace","requestDraw","inform","eventCoords",
 "screenToWorld","selectByCode","labelCtx",
 shortcuts+part+";return {startBlockRectangle,cancelBlockRectangle,installBlockRectangleCapture,drawBlockRectangle,shortcutBindings};")(
 id=>elements[id],state,canvas,shell,window,document,{open:false},()=>false,null,
 ()=>draws++,m=>notices.push(m),ev=>({x:ev.x,y:ev.y}),(x,y)=>({x:x*2,y:-y*2}),
 async b=>selected.push(b),labelCtx);
tool.installBlockRectangleCapture();
function start(){
  tool.startBlockRectangle();
  assert.ok(classes.has("block-rect-picking"));
  assert.equal(state.blockRectPicking,true);
}
function idle(){
  assert.equal(state.blockRectPicking,false);
  assert.equal(state.blockRectDrag,null);
  assert.equal(capture,null);
  assert.ok(!classes.has("block-rect-picking"));
}
(async()=>{
  start();
  assert.ok((await canvas.emit("pointermove",{x:5,y:10})).stopped);
  assert.equal(elements["cursor-coords"].textContent,"X: 20.000   Y: 10.000");
  await canvas.emit("pointerdown",{x:10,y:15});
  assert.equal(capture,7);
  await canvas.emit("pointermove",{x:30,y:35});
  tool.drawBlockRectangle();
  assert.deepEqual(rects,[["fill",10,15,20,20],["#ffffff",10,15,20,20],["#174aab",10,15,20,20]]);
  await canvas.emit("pointerup",{x:40,y:45});
  assert.deepEqual(selected,[[20,-90,80,-30]]);
  idle();
  for(const event of ["pointercancel","lostpointercapture"]){
    start();await canvas.emit("pointerdown",{x:2,y:3});
    if(event==="lostpointercapture")capture=null;
    await canvas.emit(event);idle();
  }
  start();await canvas.emit("pointerdown");await document.emit("keydown",{key:"Escape"});idle();
  tool.shortcutBindings.cancel="F8";
  start();await canvas.emit("pointerdown");
  await document.emit("keydown",{key:"Escape"});assert.equal(state.blockRectPicking,true);
  await document.emit("keydown",{key:"F8"});idle();
  tool.shortcutBindings.cancel="Escape";
  start();await window.emit("blur");idle();
  start();await canvas.emit("pointerdown");document.hidden=true;
  await document.emit("visibilitychange");idle();
  start();await canvas.emit("pointerdown");capture=null;
  await canvas.emit("pointerleave");idle();
  start();await canvas.emit("pointerdown",{x:2,y:3});
  await canvas.emit("pointerup",{x:2,y:3});idle();
  assert.equal(selected.length,1);
  assert.ok(draws>0);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    result = subprocess.run([node, "-e", script, str(STATIC / "map.js")],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
