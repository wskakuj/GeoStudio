"""Live 5310 sketch assistance remains a read-only frontend proposal."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "geostudio/web_app/static"


def node_script(script):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    result = subprocess.run([node, "-e", script], cwd=STATIC,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_follow_exact_boundary_graph_and_no_invented_gap():
    node_script(r"""
const assert=require("node:assert/strict");
const {follow5310}=require("./drawing_snap.js");
const f=(id,ring,code="5310")=>({id,code,closed:true,geometry:[ring]});
const a=f("a",[[0,0],[4,0],[5,2],[8,0],[10,0],[10,10],[0,10]]);
const b=f("b",[[10,0],[14,0],[20,0],[20,10],[10,10]]);
const route=follow5310([0,0],[20,0],[a,b]);
assert.deepEqual(route,[[0,0],[4,0],[5,2],[8,0],[10,0],[14,0],[20,0]]);
assert.deepEqual(follow5310([2,0],[8,0],[a]),[[2,0],[4,0],[5,2],[8,0]]);
assert.equal(follow5310([0,0],[20,0],[a,{...b,code:"5216"}]),null);
const gap=f("g",[[10.001,0],[20,0],[20,10],[10.001,10]]);
assert.equal(follow5310([0,0],[20,0],[a,gap]),null);
const t=f("t",[[5,10],[5,15],[15,15],[15,10]]);
assert.deepEqual(follow5310([0,10],[15,15],[a,t]),[[0,10],[5,10],[5,15],[15,15]]);
assert.equal(follow5310([0,0],[20,0],[a,b],{maxPoints:3}),null);
assert.equal(follow5310([0,0],[20,0],[a,{...b,reversibleCutout:true}]),null);
""")


def test_live_collision_shared_edges_and_enclaves():
    node_script(r"""
const assert=require("node:assert/strict");
const {pathCollision}=require("./drawing_snap.js");
const square=[[0,0],[10,0],[10,10],[0,10]];
const f={code:"5310",closed:true,geometry:[square]};
assert.equal(pathCollision([[-5,5]],[[5,5]],[f]),true);
assert.equal(pathCollision([[-5,5]],[[15,5]],[f]),true);
assert.equal(pathCollision([[0,0]],[[10,0]],[f]),false);
assert.equal(pathCollision([[-5,0]],[[15,0]],[f]),false);
assert.equal(pathCollision([[-5,-5]],[[0,0]],[f]),false);
assert.equal(pathCollision([[2,2],[3,2]],[[3,3]],[f]),false);
assert.equal(pathCollision([[2,2],[3,2]],[[12,3]],[f]),true);
assert.equal(pathCollision([[-1,2],[3,2]],[[3,3]],[f]),true);
assert.equal(pathCollision([[0,0]],[[5,5]],[{...f,code:"5216"}]),false);
const holed={...f,geometry:[square,[[2,2],[8,2],[8,8],[2,8]]]};
assert.equal(pathCollision([[3,3]],[[7,7]],[holed]),false);
assert.equal(pathCollision([[3,3]],[[9,7]],[holed]),true);
""")


def test_default_follow_click_toggle_alt_and_other_code():
    node_script(r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const js=fs.readFileSync("map.js","utf8");
const html=fs.readFileSync("index.html","utf8");
assert.match(js,/drawMagnet:true,autoFollow5310:true/);
assert.match(html,/id="float-follow-5310" class="floating active" aria-pressed="true"/);
assert.ok(js.includes('link("float-follow-5310",toggleAutoFollow5310)'));
assert.ok(js.includes('collision?"#df2638":route?"#00a994"'));
const helper=require("./drawing_snap.js");
const a=js.indexOf("  function drawingCode()");
const b=js.indexOf("  function drawingSnapAt(",a);
const c=js.indexOf("  function appendDrawingPoint(");
const d=js.indexOf("  function updateDrawingHover(",c);
const state={meta:{},tool:"draw",editBusy:false,drawMagnet:true,autoFollow5310:true,
  drawPoints:[[0,0]],features:[{code:"5310",closed:true,
  geometry:[[[0,0],[4,0],[5,2],[8,0],[10,0],[10,10],[0,10]]]}],
  fastDraw:{mode:"manual",code:"5310"}};
let code="5310",finished=0,pressed=true;
const $=id=>id==="create-code"?{value:code}:id==="float-follow-5310"?
  {classList:{toggle(){}},setAttribute(k,v){if(k==="aria-pressed")pressed=v==="true";}}:{};
const ui=new Function("state","$","window","isVisible","inform","requestDraw","screenToWorld",
  "drawingSnapAt","finishDrawPolygon",js.slice(a,b)+js.slice(c,d)+
  ";return {automaticFollowRoute,appendDrawingPoint,toggleAutoFollow5310};")(
  state,$,{GeoStudioDrawingSnap:helper},()=>true,()=>{},()=>{},(x,y)=>({x,y}),
  (point,alt)=>({point,kind:alt?null:"węzeł"}),()=>finished++);
const click=(alt=false)=>ui.appendDrawingPoint({altKey:alt},{x:8,y:0});
click();assert.deepEqual(state.drawPoints,[[0,0],[0,4],[-2,5],[0,8]]);
state.drawPoints=[[0,0]];
ui.toggleAutoFollow5310();assert.equal(pressed,false);
click();assert.deepEqual(state.drawPoints,[[0,0],[0,8]]);
state.drawPoints=[[0,0]];ui.toggleAutoFollow5310();
click(true);assert.deepEqual(state.drawPoints,[[0,0],[0,8]]);
state.drawPoints=[[0,0]];code="5216";
click();assert.deepEqual(state.drawPoints,[[0,0],[0,8]]);
state.drawPoints=[[0,0]];state.fastDraw={mode:"repeat",code:"5310"};
click();assert.equal(state.drawPoints.length,4);
""")


def test_committed_collision_segments_match_live_preview():
    node_script(r"""
const assert=require("node:assert/strict");
const {draftCollisionSegments,pathCollision}=require("./drawing_snap.js");
const square=[[0,0],[10,0],[10,10],[0,10]];
const f={code:"5310",closed:true,bbox:[0,0,10,10],geometry:[square]};
const draft=[[-5,5],[5,5],[15,5],[15,15],[0,15],[0,10],[0,0]];
assert.deepEqual(draftCollisionSegments(draft,[f]),[true,true,false,false,false,false]);
const enclave=[[2,2],[3,2],[3,3],[12,3]];
assert.deepEqual(draftCollisionSegments(enclave,[f]),[false,false,true]);
const holed={...f,geometry:[square,[[2,2],[8,2],[8,8],[2,8]]]};
const holeDraft=[[3,3],[7,7],[9,7],[12,7]];
assert.deepEqual(draftCollisionSegments(holeDraft,[holed]),[false,true,true]);
for(const [points,features] of [[draft,[f]],[enclave,[f]],[holeDraft,[holed]],
    [draft,[{...f,code:"5216"}]],[draft,[]]]){
  assert.deepEqual(draftCollisionSegments(points,features),
    points.slice(1).map((p,i)=>pathCollision(points.slice(0,i+1),[p],features)));
}
assert.deepEqual(draftCollisionSegments(draft.slice(0,1),[f]),[]);
""")


def test_persistent_red_draft_rendering_and_icon():
    node_script(r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const js=fs.readFileSync("map.js","utf8");
const html=fs.readFileSync("index.html","utf8");
const helper=require("./drawing_snap.js");
const button=html.match(/<button[^>]*id="float-follow-5310"[^>]*>[\s\S]*?<\/button>/)[0];
assert.ok(button.includes('class="follow-5310-glyph"'));
assert.ok(button.includes('aria-pressed="true"'));
assert.equal((html.match(/class="follow-5310-glyph"/g)||[]).length,1);
const a=js.indexOf("  function committedDrawCollisions(");
const b=js.indexOf("  // Assisted sketch modes",a);
const strokes=[];let path=null,checks=0,code="5310";
const ctx={strokeStyle:"",lineWidth:1,setLineDash(){},save(){},restore(){},
  beginPath(){path=null;},arc(){},fill(){},stroke(){if(path)strokes.push({path,color:this.strokeStyle});}};
const state={tool:"draw",drawPoints:[[ -5,-5],[-5,5],[-5,15],[-15,15]],
  edit:{documentToken:"d",revision:0},features:[
    {code:"5310",closed:true,bbox:[0,0,10,10],geometry:[[[0,0],[10,0],[10,10],[0,10]]]}
  ]};
const win={GeoStudioDrawingSnap:{...helper,draftCollisionSegments(...args){
  checks++;return helper.draftCollisionSegments(...args);
}}};
const ui=new Function("state","window","drawingCode","ctx","addPath","worldToScreen","automaticFollowRoute",
  js.slice(a,b)+";return {drawDraftPolygon,committedDrawCollisions};")(
  state,win,()=>code,ctx,p=>{path=p;},(x,y)=>({x,y}),()=>null);
function frame(){strokes.length=0;ui.drawDraftPolygon();return strokes.slice();}
const red=()=>strokes.filter(s=>s.color==="#df2638");
frame();
assert.deepEqual(red().map(s=>s.path),[[[[-5,5],[5,5],[15,5]]]]);
assert.equal(checks,1);
state.drawHover={x:15,y:20};frame();
assert.equal(checks,1);assert.equal(red().length,1);
state.drawPoints.push([-15,20]);frame();
assert.equal(red().length,1);assert.equal(checks,2);
// A streamed-out feature does not erase the warning on unchanged edges.
state.features=[];frame();assert.equal(red().length,1);
// Esc/pop removes only deleted edges; replacing the remaining edge clears it.
state.drawHover=null;
state.drawPoints.splice(1);state.drawPoints.push([-15,-5]);
frame();assert.equal(red().length,0);
state.drawPoints=[];frame();assert.equal(state.drawCollisionCache,null);
// A new sketch or different drawing code never inherits the warning.
state.drawPoints=[[-5,-5],[-5,5]];state.features=[
 {code:"5310",closed:true,bbox:[0,0,10,10],geometry:[[[0,0],[10,0],[10,10],[0,10]]]}
];frame();assert.equal(red().length,1);
code="5216";frame();assert.equal(red().length,0);
assert.equal(state.drawCollisionCache,null);
""")
