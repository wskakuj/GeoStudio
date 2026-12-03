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
                 "compartment-pick","compartment-isolate","tool-compartments","compartment-chip",
                 "compartment-a1-number","compartment-a1-preserve","compartment-a1-preview",
                 "compartment-a1-apply","compartment-literowanie","compartment-edit-number"):
        assert f'id="{name}"' in html
    assert '>Oddziały</button>' in html
    assert 'Odśwież oddziały</button>' in html
    assert 'Edycja numeru oddziału</button>' in html
    assert 'id="compartment-name"' not in html
    assert 'id="compartment-rename"' not in html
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
 setAttribute(k,v){this[k]=v;},addEventListener(k,f){this[k]=f;},
 focus(){this.focused=true;},select(){this.selected=true;}});
const $=id=>{if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
const first={id:"area-1",areaM2:5000,bounds:[0,-50,100,0],geometry:[[[0,0],[0,-50],[100,-50],[100,0],[0,0]]],
 numbers:[],numberCount:0,suggestions:["70"],divisionIds:["f1"],crossingIds:["f3"],
 a1Numbers:{"2":1},a1Missing:0};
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
 "shortcutSuffix","matchShortcut",
 part+";return {compartmentCurrent,invalidateCompartmentAreas,refreshCompartmentAreas,focusCompartmentArea,selectCompartmentDivisions,renderCompartmentAreas,drawCompartmentAreas,pickCompartmentArea,setCompartmentIsolation,compartmentA1Suggestion,compartmentA1Current,changeCompartmentA1};")(
 $,state,{createElement:element},String,n=>(n/10000).toFixed(4),api,()=>{},()=>{},
 ()=>{},()=>{},async id=>{state.active=id;},()=>{},ctx,g=>paint.push(g),()=>[-100,-100,100,100],()=>true,
 (ring,x,y)=>x>Math.min(...ring.map(p=>p[0]))&&x<Math.max(...ring.map(p=>p[0]))&&y>Math.min(...ring.map(p=>p[1]))&&y<Math.max(...ring.map(p=>p[1])),()=> " (F2)",(event,id)=>id==="renameCompartment"&&event.key==="F2");
(async()=>{
 const old=ui.refreshCompartmentAreas();
 state.edit.revision=2;ui.invalidateCompartmentAreas();
 const latest=ui.refreshCompartmentAreas();
 pending[0].resolve({documentToken:"doc",revision:1,areas:[first]});await old;
 assert.equal(state.compartmentReport,null);
 pending[1].resolve({documentToken:"doc",revision:2,areas:[first,second],invalidDivisions:0});await latest;
 assert.equal(ui.compartmentCurrent(),true);
 assert.equal($("compartment-rows").children.length,2);
 // A native double-click must hit the same button after both selection clicks.
 const firstRow=$("compartment-rows").children[0];
 firstRow.click();
 assert.equal($("compartment-rows").children[0],firstRow);
 firstRow.click();
 assert.equal($("compartment-rows").children[0],firstRow);
 firstRow.dblclick({preventDefault(){}});
 const editor=$("compartment-rows").children[0].children[0];
 assert.equal(editor.className,"compartment-inline-name");
 assert.equal(editor.value,"Obszar 1");
 assert.equal(editor.focused,true);
 assert.equal(editor.selected,true);
 editor.value="Nie zapisywać";
 editor.keydown({key:"Escape",preventDefault(){},stopPropagation(){}});
 assert.equal(state.compartmentNameEdit,null);
 editor.blur();
 assert.equal(pending.length,2);
 assert.equal($("compartment-rows").children[0].children[0].textContent,"Obszar 1");
 ui.focusCompartmentArea(first);
 assert.equal($("compartment-number").value,"70");
 assert.equal($("compartment-a1-number").value,"70");
 assert.equal($("compartment-a1-preserve").checked,true);
 assert.equal($("compartment-a1-preview").disabled,false);
 assert.equal(ui.compartmentA1Suggestion({...first,numbers:["2a"]}),"");
 assert.equal(ui.compartmentA1Suggestion({...first,numbers:["70","71"]}),"");
 state.compartmentA1Preview={documentToken:"doc",revision:2,areaId:"area-1",number:"70",
 preserveLetters:true,canApply:true,changedObjects:1,selected:1,alreadyEqual:0,addedFields:0,
 crossingSkipped:1,samples:[{before:"2fx",after:"70fx"}]};
 ui.renderCompartmentAreas();
 assert.equal(ui.compartmentA1Current(),true);
 assert.equal($("compartment-a1-apply").disabled,false);
 assert.equal($("compartment-a1-samples").children[0].children[1].textContent," → 70fx");
 $("compartment-a1-number").value="72";ui.changeCompartmentA1();
 assert.equal(state.compartmentA1Preview,null);
 assert.equal($("compartment-a1-apply").disabled,false);
 assert.equal($("compartment-literowanie").disabled,false);
 assert.deepEqual(state.center,{x:50,y:-25});
 assert.equal($("compartment-number-form").hidden,false);
 await ui.selectCompartmentDivisions();
 assert.deepEqual([...state.pinned],["f1"]);
 assert.equal(state.active,"f1");
 ui.drawCompartmentAreas();assert.equal(paint.length,1);assert.equal(paint[0],first.geometry);
 state.exporting=true;ui.drawCompartmentAreas();assert.equal(paint.length,1);
 state.exporting=false;ui.focusCompartmentArea(second);
 ui.drawCompartmentAreas();assert.equal(paint.length,2);assert.equal(paint[1],second.geometry);
 assert.equal($("compartment-number-form").hidden,true);
 assert.equal($("compartment-a1-number").value,"71");
 ui.setCompartmentIsolation(true);
 assert.deepEqual([...state.compartmentIsolation],["f2","f3"]);
 assert.equal(state.active,null);
 assert.equal(state.pinned.size,0);
 state.compartmentPicking=true;assert.equal(ui.pickCompartmentArea({x:20,y:-20}),true);
 assert.equal(state.compartmentSelected,"area-1");
 assert.deepEqual([...state.compartmentIsolation],["f1","f3"]);
 state.inspectorTab="object";
 ui.drawCompartmentAreas();assert.equal(paint.length,3);assert.equal(paint[2],first.geometry);
 state.compartmentSelected=null;ui.drawCompartmentAreas();assert.equal(paint.length,3);
 state.inspectorTab="compartments";
 state.edit.revision=3;ui.invalidateCompartmentAreas();
 assert.equal(state.compartmentIsolation,null);
 ui.drawCompartmentAreas();assert.equal(paint.length,3);
 assert.equal($("compartment-results").hidden,true);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    result=subprocess.run([node,"-e",script,str(STATIC/"map.js")],
                          capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr


def test_escape_clears_review_selection_but_keeps_reports_filters_and_colors():
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  function clearPanelSelections(){"),
                      text.indexOf("  async function refreshSheetGroupSelection("));
const elements=new Map(),row={classList:{remove(name){this.removed=name;}}};
const $=id=>{if(!elements.has(id))elements.set(id,{children:[],checked:true,hidden:false,
 setAttribute(k,v){this[k]=v;}});return elements.get(id);};
$("recon-rows").children=[row];$("recon-filter").value="missing";
const recon={rows:[{}]},areas={areas:[{}]};
const state={reconciliation:recon,compartmentReport:areas,reconSelected:recon.rows[0],
 reconOverlay:true,compartmentEnabled:true,compartmentSelected:"area-1",
 compartmentIsolation:new Set(["f1"]),compartmentPicking:true,compartmentA1Preview:{},
 compartmentA1Message:"Preview",inspectorTab:"compartments",pinned:new Set(["f1"]),
 active:"f1",lastPick:{},labelSelected:{}};
let render=0,draw=0;
const f=new Function("$","state","renderReconSidebar","renderCompartmentAreas","requestDraw","selectFeature","inform",
 part+";return {clearPanelSelections,clearAdvancedSelection};")(
 $,state,()=>render++,()=>render++,()=>draw++,id=>{state.active=id;},()=>{});
f.clearPanelSelections();f.clearAdvancedSelection();
assert.equal(state.reconSelected,null);
assert.equal(state.compartmentSelected,null);
assert.equal(state.compartmentIsolation,null);
assert.equal(state.compartmentPicking,false);
assert.equal(state.compartmentA1Preview,null);
assert.equal(state.active,null);assert.equal(state.pinned.size,0);
assert.equal(row.classList.removed,"active");
assert.equal($("recon-detail").hidden,true);
assert.equal($("compartment-isolate").checked,false);
assert.equal(state.reconciliation,recon);assert.equal(state.compartmentReport,areas);
assert.equal(state.reconOverlay,true);assert.equal(state.compartmentEnabled,true);
assert.equal($("recon-filter").value,"missing");
assert.equal(render,1);assert.equal(draw,2);
assert.ok(text.includes("ev.preventDefault();clearPanelSelections();clearAdvancedSelection();"));
"""
    result=subprocess.run([node,"-e",script,str(STATIC/"map.js")],
                          capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
