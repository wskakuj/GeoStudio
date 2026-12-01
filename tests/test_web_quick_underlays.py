"""Permanent disabled WMTS/KIEG slots; no network before enabling."""
from pathlib import Path
import shutil
import subprocess

import pytest

STATIC=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"


def test_quick_underlay_markup_and_lifecycle():
    html=(STATIC/"index.html").read_text(encoding="utf-8")
    assert "Rastry i WMS’y" in html
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  function ensureQuickUnderlays(){"),
                      text.indexOf("  function parseWorldFileText("))+
 text.slice(text.indexOf("  function cancelUnderlayRequest(item){"),
            text.indexOf("  async function refreshUnderlayItem("));
const underlays=[],underlay={enabled:false};
const state={meta:{},edit:{documentToken:"map-a"},mapEPSG:"2180"};
const calls=[],scheduled=[];
const api=(url,options)=>new Promise(resolve=>calls.push({url,options,resolve}));
const ui=new Function("state","underlays","underlay","$","api","renderRasterLayers",
 "requestDraw","scheduleUnderlayRefresh","updateUnderlayStatus","inform",
 part+";return {ensureQuickUnderlays,setQuickUnderlayVisible,quickUnderlayLayer,cancelUnderlayRequest};")(
 state,underlays,underlay,()=>({value:"2180"}),api,()=>{},()=>{},x=>scheduled.push(x),()=>{},()=>{});
(async()=>{
 ui.ensureQuickUnderlays();ui.ensureQuickUnderlays();
 assert.equal(underlays.length,2);
 assert.deepEqual(underlays.map(x=>x.preset),["standard_wmts","kieg"]);
 assert.ok(underlays.every(x=>!x.visible&&!x.layer&&!x.activating));
 assert.equal(calls.length,0);assert.equal(scheduled.length,0);
 const [ortho,kieg]=underlays;
 const a=ui.setQuickUnderlayVisible(ortho,true);
 assert.equal(ortho.activating,true);assert.equal(ortho.visible,false);
 assert.equal(calls.length,1);assert.match(calls[0].url,/preset=standard_wmts/);
 calls[0].resolve({layers:[{id:"Other",epsg:[2177]},{id:"Raster",epsg:[2180]}]});
 await a;
 assert.equal(ortho.visible,true);assert.equal(ortho.layer,"Raster");
 assert.equal(ortho.epsg,2180);assert.equal(kieg.visible,false);
 await ui.setQuickUnderlayVisible(ortho,false);
 assert.equal(underlay.enabled,false);assert.equal(ortho.visible,false);
 await ui.setQuickUnderlayVisible(ortho,true);
 assert.equal(calls.length,1);assert.equal(ortho.visible,true);
 const b=ui.setQuickUnderlayVisible(kieg,true);
 assert.equal(calls.length,2);assert.match(calls[1].url,/preset=kieg/);
 await ui.setQuickUnderlayVisible(kieg,false);
 assert.equal(calls[1].options.signal.aborted,true);
 calls[1].resolve({layers:[{id:"dzialki,numery_dzialek",epsg:[2180]}]});await b;
 assert.equal(kieg.visible,false);assert.equal(kieg.layer,"");
 const c=ui.setQuickUnderlayVisible(kieg,true);
 calls[2].resolve({layers:[{id:"dzialki,numery_dzialek",epsg:[2180]}]});await c;
 assert.equal(kieg.visible,true);assert.equal(kieg.opacity,1);
 assert.equal(ortho.visible,true);
 for(const item of underlays)ui.cancelUnderlayRequest(item);
 underlays.length=0;state.edit.documentToken="map-b";
 ui.ensureQuickUnderlays();assert.equal(underlays.length,2);
 assert.ok(underlays.every(x=>!x.visible&&!x.layer&&!x.image));
 assert.equal(calls.length,3);
 const d=ui.setQuickUnderlayVisible(underlays[0],true);
 state.edit.documentToken="map-c";
 calls[3].resolve({layers:[{id:"Raster",epsg:[2180]}]});await d;
 assert.equal(underlays[0].visible,false);
 assert.equal(ui.quickUnderlayLayer("kieg",[{id:"dzialki",epsg:[2180]}],2180),null);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    result=subprocess.run([node,"-e",script,str(STATIC/"map.js")],
                          capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
