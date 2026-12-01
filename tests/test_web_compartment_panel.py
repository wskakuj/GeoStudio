"""Revision-safe 5214 map preview and inspector controls."""
from pathlib import Path
import shutil
import subprocess

import pytest

STATIC=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"


def test_area_panel_markup_and_js():
    html=(STATIC/"index.html").read_text(encoding="utf-8")
    for name in ("inspector-tab-compartments","inspector-pane-compartments",
                 "compartment-overlay","compartment-rows","compartment-select-divisions",
                 "compartment-add-number","outline-style-dash","outline-style-preview",
                 "compartment-pick","compartment-isolate","tool-compartments","compartment-chip"):
        assert f'id="{name}"' in html
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  // 5214 network areas are derived previews"),
                      text.indexOf("  function draw() {"));
const nodes=new Map();
const element=()=>({value:"",checked:true,hidden:false,textContent:"",style:{},children:[],
 append(...a){this.children.push(...a);},replaceChildren(){this.children=[];},
 setAttribute(k,v){this[k]=v;},addEventListener(k,f){this[k]=f;}});
const $=id=>{if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
const first={id:"area-1",areaM2:5000,bounds:[0,-50,100,0],geometry:[[[0,0],[0,-50],[100,-50],[100,0],[0,0]]],
 numbers:[],numberCount:0,suggestions:["70"],divisionIds:["f1"],crossingIds:["f3"]};
const second={...first,id:"area-2",bounds:[0,-100,100,-50],numbers:["71"],numberCount:1,
 suggestions:[],divisionIds:["f2"]};
const state={inspectorTab:"compartments",meta:{},edit:{documentToken:"doc",revision:1},
 compartmentReport:null,compartmentSelected:null,compartmentRequest:0,
 compartmentLoading:false,compartmentTimer:null,compartmentFailed:null,
 width:800,height:600,editBusy:false,pinned:new Set()};
const pending=[],paint=[];
const api=(url,options)=>new Promise((resolve,reject)=>pending.push({url,options,resolve,reject}));
const ctx={save(){},restore(){},fill(){},stroke(){}};
const ui=new Function("$","state","document","display","reconHa","api","requestDraw","scheduleViewport",
 "setTool","updateSelectionCount","selectFeature","inform","ctx","addPath","boundsFromViewport","isInView","containsPoint",
 part+";return {compartmentCurrent,invalidateCompartmentAreas,refreshCompartmentAreas,focusCompartmentArea,selectCompartmentDivisions,renderCompartmentAreas,drawCompartmentAreas,pickCompartmentArea,setCompartmentIsolation};")(
 $,state,{createElement:element},String,n=>(n/10000).toFixed(4),api,()=>{},()=>{},
 ()=>{},()=>{},async id=>{state.active=id;},()=>{},ctx,g=>paint.push(g),()=>[-100,-100,100,100],()=>true,
 (ring,x,y)=>x>Math.min(...ring.map(p=>p[0]))&&x<Math.max(...ring.map(p=>p[0]))&&y>Math.min(...ring.map(p=>p[1]))&&y<Math.max(...ring.map(p=>p[1])));
(async()=>{
 const old=ui.refreshCompartmentAreas();
 state.edit.revision=2;ui.invalidateCompartmentAreas();
 const latest=ui.refreshCompartmentAreas();
 pending[0].resolve({documentToken:"doc",revision:1,areas:[first]});await old;
 assert.equal(state.compartmentReport,null);
 pending[1].resolve({documentToken:"doc",revision:2,areas:[first,second],invalidDivisions:0});await latest;
 assert.equal(ui.compartmentCurrent(),true);
 assert.equal($("compartment-rows").children.length,2);
 ui.focusCompartmentArea(first);
 assert.equal($("compartment-number").value,"70");
 assert.deepEqual(state.center,{x:50,y:-25});
 assert.equal($("compartment-number-form").hidden,false);
 await ui.selectCompartmentDivisions();
 assert.deepEqual([...state.pinned],["f1"]);
 assert.equal(state.active,"f1");
 ui.drawCompartmentAreas();assert.equal(paint.length,2);
 state.exporting=true;ui.drawCompartmentAreas();assert.equal(paint.length,2);
 state.exporting=false;ui.focusCompartmentArea(second);
 assert.equal($("compartment-number-form").hidden,true);
 ui.setCompartmentIsolation(true);
 assert.deepEqual([...state.compartmentIsolation],["f2","f3"]);
 assert.equal(state.active,null);
 assert.equal(state.pinned.size,0);
 state.compartmentPicking=true;assert.equal(ui.pickCompartmentArea({x:20,y:-20}),true);
 assert.equal(state.compartmentSelected,"area-1");
 assert.deepEqual([...state.compartmentIsolation],["f1","f3"]);
 state.inspectorTab="object";
 ui.drawCompartmentAreas();assert.equal(paint.length,4);
 state.inspectorTab="compartments";
 state.edit.revision=3;ui.invalidateCompartmentAreas();
 assert.equal(state.compartmentIsolation,null);
 ui.drawCompartmentAreas();assert.equal(paint.length,4);
 assert.equal($("compartment-results").hidden,true);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    result=subprocess.run([node,"-e",script,str(STATIC/"map.js")],
                          capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
