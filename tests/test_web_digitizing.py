import pytest
from shapely.geometry import Polygon
from fastapi.testclient import TestClient
from conftest import MapBuilder
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app


def auth(ws):
    s=ws.editing_status()
    return dict(document_token=s["documentToken"],revision=s["revision"])


def workspace(builder):
    ws=PreviewWorkspace()
    ws.load_map(builder.build(),"digitizing.MAP")
    return ws


def line(builder,uid,points,code="5214"):
    return builder.object(code,uid,{},points,closed=False)


def test_boundary_open_and_closed_exact_native_vertices():
    ws=workspace(line(MapBuilder(),"L",[(0,0),(10,0),(10,10),(20,10)]))
    report=ws.digitize_boundary([2,0],[18,10],["f0"],.1,True,**auth(ws))
    assert report["paths"][0]["points"]==[[2,0],[10,0],[10,10],[18,10]]
    assert ws.editing_status()["revision"]==0
    with pytest.raises(ValueError):
        ws.digitize_boundary([2,1],[18,10],["f0"],2,True,**auth(ws))
    ws=workspace(MapBuilder().object("5310","P",{},[(0,0),(10,0),(10,10),(0,10)]))
    paths=ws.digitize_boundary([2,0],[10,8],["f0"],.1,True,**auth(ws))["paths"]
    assert len(paths)==2
    assert paths[0]["points"]==[[2,0],[10,0],[10,8]]
    assert paths[1]["points"]==[[2,0],[0,0],[0,10],[10,10],[10,8]]


def test_fill_uses_exact_intersections_and_preserves_existing_records():
    builder=MapBuilder()
    line(builder,"A",[(0,-5),(0,15)])
    line(builder,"B",[(-5,10),(15,10)],"5216") # not included in selected codes
    line(builder,"C",[(10,-5),(10,15)])
    line(builder,"D",[(-5,0),(15,0)])
    line(builder,"E",[(-5,10),(15,10)])
    ws=workspace(builder)
    before=ws.export_copy(auth(ws)["document_token"])[1]
    result=ws.digitize_empty([5,5],["5310","5214"],**auth(ws))
    assert result["areaM2"]==100
    assert Polygon(result["points"]).equals(Polygon([(0,0),(0,10),(10,10),(10,0)]))
    assert ws.export_copy(auth(ws)["document_token"])[1]==before
    op={"action":"create","code":"5310","points":result["points"],"fields":{},
        "mergeSameA1":False,"cutContained":False}
    preview=ws.preview_object_operation(op,**auth(ws))
    created=ws.apply_object_operation(op,preview_key=preview["previewKey"],**auth(ws))
    assert len(created["createdIds"])==1
    with pytest.raises(ValueError,match="już zajęte"):
        ws.digitize_empty([5,5],["5310","5214"],**auth(ws))
    ws.step_history("undo",**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==before


def test_empty_face_rejects_open_and_holes_and_optional_parcels():
    ws=workspace(line(MapBuilder(),"A",[(0,0),(10,0),(10,10),(0,10),(0,.1)]))
    with pytest.raises(ValueError,match="zamkniętego"):
        ws.digitize_empty([5,5],["5310","5214"],**auth(ws))
    ws=workspace(MapBuilder().object("5216","P",{},[(0,0),(10,0),(10,10),(0,10)]))
    with pytest.raises(ValueError):
        ws.digitize_empty([5,5],["5310","5214"],**auth(ws))
    assert ws.digitize_empty([5,5],["5310","5216"],**auth(ws))["areaM2"]==100
    ws=workspace(MapBuilder().object("5214","OUT",{},[(0,0),(10,0),(10,10),(0,10)])
        .object("5310","ISLAND",{},[(2,2),(4,2),(4,4),(2,4)]))
    with pytest.raises(ValueError,match="otwor"):
        ws.digitize_empty([7,7],["5310","5214"],**auth(ws))



def test_fill_mixed_boundaries_ignores_distant_malformed_5310():
    # A gap between two divisions, closed by two independent line codes.
    builder=MapBuilder()
    builder.object("5310","LEFT",{},[(-5,0),(0,0),(0,10),(-5,10)])
    builder.object("5310","RIGHT",{},[(10,0),(15,0),(15,10),(10,10)])
    line(builder,"BOTTOM",[(-1,0),(11,0)],"5214")
    line(builder,"TOP",[(-1,10),(11,10)],"5216")
    # Self-crossing imported division elsewhere on the same map.
    builder.object("5310","FAR_BAD",{},[(40,40),(50,50),(40,50),(50,40)])
    ws=workspace(builder)
    from geostudio.web_app.geometry_6a import geometry_of
    with pytest.raises(ValueError):
        geometry_of(ws._doc.by_id["FAR_BAD"])
    before=ws.export_copy(auth(ws)["document_token"])[1]
    result=ws.digitize_empty([5,5],["5310","5214","5216"],**auth(ws))
    assert result["areaM2"]==100
    assert Polygon(result["points"]).equals(Polygon([(0,0),(10,0),(10,10),(0,10)]))
    assert ws.export_copy(auth(ws)["document_token"])[1]==before
    op={"action":"create","code":"5310","points":result["points"],"fields":{},
        "mergeSameA1":False,"cutContained":False}
    preview=ws.preview_object_operation(op,**auth(ws))
    created=ws.apply_object_operation(op,preview_key=preview["previewKey"],**auth(ws))
    assert len(created["createdIds"])==1
    ws.step_history("undo",**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==before


def test_fill_rejects_malformed_5310_near_seed_or_candidate():
    outer=[(0,0),(10,0),(10,10),(0,10)]
    builder=MapBuilder().object("5214","OUT",{},outer)
    builder.object("5310","INSIDE_BAD",{},[(2,2),(8,8),(2,8),(8,2)])
    ws=workspace(builder)
    before=ws.export_copy(auth(ws)["document_token"])[1]
    with pytest.raises(ValueError,match="INSIDE_BAD"):
        ws.digitize_empty([5,4],["5310","5214"],**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==before

    builder=MapBuilder().object("5214","OUT",{},outer)
    builder.object("5310","TOUCH_BAD",{},[(10,2),(14,6),(10,6),(14,2)])
    ws=workspace(builder)
    before=ws.export_copy(auth(ws)["document_token"])[1]
    with pytest.raises(ValueError,match="TOUCH_BAD"):
        ws.digitize_empty([3,5],["5310","5214"],**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==before



def adjacent_parcels():
    builder=MapBuilder()
    for i in range(3):
        x=i*10
        builder.object("5216",f"PARCEL_{i}",{},[(x,0),(x+10,0),(x+10,10),(x,10)])
    builder.object("5216","DISTANT",{},[(40,0),(50,0),(50,10),(40,10)])
    builder.object("5216","CORNER",{},[(30,10),(40,10),(40,20),(30,20)])
    return builder


def test_fill_ctrl_combines_three_adjacent_parcels_without_touching_originals():
    ws=workspace(adjacent_parcels())
    before=ws.export_copy(auth(ws)["document_token"])[1]
    codes=["5310","5216"]
    first=ws.digitize_empty([5,5],codes,**auth(ws))
    assert first["areaCount"]==1 and first["areaM2"]==100
    second=ws.digitize_empty([15,5],codes,previous_points=first["selectedPoints"],**auth(ws))
    assert second["areaCount"]==2 and second["areaM2"]==200
    third=ws.digitize_empty([25,5],codes,previous_points=second["selectedPoints"],**auth(ws))
    assert third["areaCount"]==3 and third["areaM2"]==300
    assert Polygon(third["points"]).equals(Polygon([(0,0),(30,0),(30,10),(0,10)]))
    duplicate=ws.digitize_empty([16,6],codes,previous_points=third["selectedPoints"],**auth(ws))
    assert duplicate["areaCount"]==3 and duplicate["selectedPoints"]==third["selectedPoints"]
    assert ws.export_copy(auth(ws)["document_token"])[1]==before
    op={"action":"create","code":"5310","points":third["points"],"fields":{},
        "mergeSameA1":False,"cutContained":False}
    preview=ws.preview_object_operation(op,**auth(ws))
    created=ws.apply_object_operation(op,preview_key=preview["previewKey"],**auth(ws))
    assert len(created["createdIds"])==1
    assert sum(o.code=="5216" for o in ws._doc.objects)==5
    with pytest.raises(ValueError,match="już zajęte"):
        ws.digitize_empty([15,5],codes,**auth(ws))
    ws.step_history("undo",**auth(ws))
    assert ws.export_copy(auth(ws)["document_token"])[1]==before
    ws.step_history("redo",**auth(ws))
    assert sum(o.code=="5310" for o in ws._doc.objects)==1


def test_fill_ctrl_rejects_disjoint_corner_contact_occupied_and_holes():
    builder=adjacent_parcels()
    builder.object("5310","OCCUPIED",{},[(40,0),(50,0),(50,10),(40,10)])
    ws=workspace(builder)
    codes=["5310","5216"]
    with pytest.raises(ValueError,match="wspólną krawędź"):
        ws.digitize_empty([25,5],codes,previous_points=[[5,5]],**auth(ws))
    with pytest.raises(ValueError,match="wspólną krawędź"):
        ws.digitize_empty([35,15],codes,previous_points=[[25,5]],**auth(ws))
    with pytest.raises(ValueError,match="już zajęte"):
        ws.digitize_empty([45,5],codes,previous_points=[[25,5]],**auth(ws))
    with pytest.raises(ValueError,match="100"):
        ws.digitize_empty([5,5],codes,previous_points=[[5,5]]*101,**auth(ws))
    with pytest.raises(ValueError):
        ws.digitize_empty([5,5],codes,previous_points="wrong",**auth(ws))
    builder=MapBuilder()
    for x in range(3):
        for y in range(3):
            a,b=x*10,y*10
            builder.object("5216",f"P{x}_{y}",{},[(a,b),(a+10,b),(a+10,b+10),(a,b+10)])
    ws=workspace(builder)
    with pytest.raises(ValueError,match="otwor"):
        ws.digitize_empty([5,15],codes,
            previous_points=[[5,5],[15,5],[25,5],[25,15],[25,25],[15,25],[5,25]],**auth(ws))


def test_fill_ctrl_api_uses_previous_clicks_not_client_geometry():
    ws=workspace(adjacent_parcels())
    app=create_app(ws)
    with TestClient(app) as c:
        headers={"X-GeoStudio-Token":app.state.api_token}
        q={"documentToken":auth(ws)["document_token"],"revision":0,
           "point":[15,5],"codes":["5310","5216"],"previousPoints":[[5,5]]}
        r=c.post("/api/digitize/empty",json=q,headers=headers)
        assert r.status_code==200,r.text
        assert r.json()["areaM2"]==200 and r.json()["areaCount"]==2
        bad=c.post("/api/digitize/empty",json={**q,"point":[25,5]},headers=headers)
        assert bad.status_code==400,bad.text
        assert ws.editing_status()["revision"]==0


def test_quick_compartment_a1_is_exact_and_never_merges_same_number():
    ws=workspace(MapBuilder().object("5214","OUT",{"A2":"70"},[(0,0),(100,0),(100,100),(0,100)]))
    for x in (10,30):
        op={"action":"create","code":"5310","points":[[x,10],[x+5,10],[x+5,15],[x,15]],
            "fields":{},"autoCompartmentA1":True,"mergeSameA1":False,"cutContained":True}
        preview=ws.preview_object_operation(op,**auth(ws))
        assert preview["assignedA1"]=="70"
        ws.apply_object_operation(op,preview_key=preview["previewKey"],**auth(ws))
    divisions=[o for o in ws._doc.objects if o.code=="5310"]
    assert len(divisions)==2 and all(o.fields["A1"]=="70" for o in divisions)
    bad={**op,"points":[[95,10],[105,10],[105,15],[95,15]]}
    with pytest.raises(ValueError,match="jednoznacznego"):
        ws.preview_object_operation(bad,**auth(ws))
    with pytest.raises(ValueError):
        ws.preview_object_operation({**bad,"mergeSameA1":True},**auth(ws))


def test_digitizing_api_auth_and_revision():
    ws=workspace(MapBuilder().object("5214","OUT",{},[(0,0),(10,0),(10,10),(0,10)]))
    app=create_app(ws)
    with TestClient(app) as c:
        headers={"X-GeoStudio-Token":app.state.api_token}
        q={"documentToken":auth(ws)["document_token"],"revision":0,
           "point":[5,5],"codes":["5310","5214"]}
        assert c.post("/api/digitize/empty",json=q).status_code==403
        assert c.post("/api/digitize/empty",json={**q,"revision":1},headers=headers).status_code==409
        r=c.post("/api/digitize/empty",json=q,headers=headers)
        assert r.status_code==200,r.text
        assert r.json()["areaM2"]==100
        assert ws.editing_status()["revision"]==0


def test_assisted_drawing_frontend_keeps_preview_read_only_and_remembers_attributes():
    import shutil
    import subprocess
    from pathlib import Path
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    static=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    script=r"""
const fs=require("node:fs"),assert=require("node:assert/strict");
const js=fs.readFileSync(process.argv[1],"utf8");
const part=js.slice(js.indexOf("  function digitizeCurrent(d)"),js.indexOf("  function magneticMove("));
assert.ok(js.includes("digitizeClick(world,ev.ctrlKey)"));
const elements=new Map(),requests=[],notices=[];
const $=id=>{if(!elements.has(id))elements.set(id,{classList:{toggle(){}},setAttribute(){},checked:true,value:""});return elements.get(id);};
const state={tool:"draw",meta:{},edit:{documentToken:"d",revision:0},
  drawPoints:[[0,0],[1,0]],digitize:null,fastDraw:{mode:"manual",code:"5310"},
  features:[{id:"f0",bbox:[0,-10,10,0]}],scale:1,pinned:new Set()};
let next,finish=0,refresh=0,applied=false,fail=false;
const api=async(path,args)=>{
  const body=JSON.parse(args.body);requests.push({path,body});
  if(next){const pending=next;next=null;return await pending;}
  if(path==="/api/digitize/boundary")return {documentToken:"d",revision:0,paths:[
    {code:"5214",points:[[1,0],[1,5],[6,5]],lengthM:10},
    {code:"5214",points:[[1,0],[1,9],[6,9],[6,5]],lengthM:18}]};
  if(path==="/api/digitize/empty"){
    if(body.point[0]===9)throw Error("Brak wspólnej krawędzi.");
    const selectedPoints=[...(body.previousPoints||[]),body.point];
    return {documentToken:"d",revision:state.edit.revision,selectedPoints,
      points:[[0,0],[0,2],[2*selectedPoints.length,2],[2*selectedPoints.length,0]],
      areaM2:4*selectedPoints.length};
  }
  if(path==="/api/objects/preview"){
    if(fail)throw Error("Brak numeru oddziału");
    return {canApply:true,previewKey:"ok",assignedA1:"70"};
  }
  if(path==="/api/objects/apply"){applied=true;return {documentToken:"d",revision:state.edit.revision+1};}
  throw Error(path);
};
const ui=new Function("state","$","display","inform","notifyHost","requestDraw","drawingAttributesOpen",
 "gcpView","leaveLeaderMode","activateRibbonTab","setTool","drawingSnapAt","editRequestBody","isVisible","api",
 "finishDrawPolygon","ctx","worldToScreen","addPath","updateEditState","refreshEditedDocument","updateSelectionCount",
 part+";return {startBoundaryFollow,digitizeClick,acceptDigitize,startEmptyFill,cancelDigitize,nextDigitizePath,commitFastPolygon};")(
 state,$,String,m=>notices.push(m),()=>{},()=>{},()=>false,{open:false},()=>{},()=>{},tool=>state.tool=tool,
 world=>({kind:null,point:world}),()=>({...state.edit}),()=>true,api,()=>finish++,{},()=>{},()=>{},
 result=>{state.edit=result;},async()=>{refresh++;},()=>{});
(async()=>{
 const original=JSON.stringify(state.drawPoints);
 ui.startBoundaryFollow();await ui.digitizeClick({x:5,y:-6});
 assert.equal(JSON.stringify(state.drawPoints),original);
 assert.equal(state.digitize.paths.length,2);
 ui.nextDigitizePath();ui.acceptDigitize();
 assert.deepEqual(state.drawPoints,[[0,0],[1,0],[1,9],[6,9],[6,5]]);
 assert.equal(state.digitize,null);
 state.drawPoints=[];ui.startEmptyFill();await ui.digitizeClick({x:1,y:-1});
 assert.deepEqual(state.drawPoints,[]);
 assert.deepEqual(state.digitize.selectedPoints,[[1,1]]);
 await ui.digitizeClick({x:1,y:-3},true);
 assert.deepEqual(requests.at(-1).body.previousPoints,[[1,1]]);
 assert.deepEqual(state.digitize.selectedPoints,[[1,1],[3,1]]);
 assert.equal(state.digitize.paths[0].areaM2,8);
 await ui.digitizeClick({x:1,y:-9},true);
 assert.equal(state.digitize.paths[0].areaM2,8);
 assert.deepEqual(state.digitize.selectedPoints,[[1,1],[3,1]]);
 assert.match(elements.get("digitize-status").textContent,/Poprzedni obrys zachowano/);
 assert.equal(elements.get("digitize-accept").disabled,false);
 await ui.digitizeClick({x:1,y:-5});
 assert.equal(requests.at(-1).body.previousPoints,undefined);
 assert.deepEqual(state.digitize.selectedPoints,[[5,1]]);
 await ui.digitizeClick({x:1,y:-7},true);
 assert.equal(state.digitize.paths[0].areaM2,8);
 ui.acceptDigitize();assert.equal(finish,1);
 assert.equal(state.fillDraft,true);assert.equal(state.drawPoints.length,4);
 state.fastDraw={mode:"auto",code:"5310",a1:"",a2:""};
 await ui.commitFastPolygon();
 assert.equal(applied,true);assert.equal(refresh,1);
 assert.equal(state.lastDrawAttributes.a1,"70");
 assert.deepEqual(state.drawPoints,[]);assert.equal(state.editBusy,false);
 const write=requests.find(r=>r.path==="/api/objects/apply").body.operation;
 assert.equal(write.autoCompartmentA1,true);assert.equal(write.mergeSameA1,false);
 assert.equal(write.cutContained,false);
 state.drawPoints=[[0,0],[0,2],[2,2]];fail=true;applied=false;
 await ui.commitFastPolygon();
 assert.equal(applied,false);assert.equal(finish,2);
 assert.equal(state.fastDraw.mode,"manual");assert.equal(state.drawPoints.length,3);
 state.drawPoints=[];ui.startEmptyFill();
 let resolve;next=new Promise(r=>resolve=r);
 const old=ui.digitizeClick({x:1,y:-1});ui.cancelDigitize();
 resolve({documentToken:"d",revision:state.edit.revision,points:[[0,0],[0,2],[2,2]],areaM2:2,selectedPoints:[[1,1]]});
 await old;assert.equal(state.digitize,null);assert.deepEqual(state.drawPoints,[]);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    result=subprocess.run([node,"-e",script,str(static/"map.js")],
                          capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
