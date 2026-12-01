"""Node editing of native P0 holes, exact enclave borders and mouse controls."""
from pathlib import Path
import shutil
import subprocess

import pytest
from shapely.geometry import Polygon

from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.geometry_6a import geometry_of


def auth(ws):
    status=ws.editing_status()
    return dict(document_token=status["documentToken"],revision=status["revision"])


def raw(ws):
    return ws.export_copy(auth(ws)["document_token"])[1]


def act(ws,operation):
    preview=ws.preview_object_operation(operation,**auth(ws))
    return ws.apply_object_operation(operation,preview_key=preview["previewKey"],**auth(ws))


def setup(hole_points=None):
    original=(MapBuilder(ext=(5000,0,0,100,100))
        .object("5310","OUTER",{"A1":"a","A2":"las"},
                [(0,0),(30,0),(30,30),(0,30)])
        .object("5220","FOREIGN",{"A1":"R"},
                [(0,0),(30,0),(30,30),(0,30)]).build())
    ws=PreviewWorkspace()
    ws.load_map(original,"enclave.MAP")
    result=act(ws,{"action":"create","code":"5310","cutContained":True,
                   "fields":{"A1":"b","A2":"enklawa"},
                   "points":hole_points or [[8,8],[12,8],[12,12],[8,12]]})
    return ws,result["createdUids"][0],result["createdIds"][0]


def index_at(obj,x,y):
    return next(i for i in obj.vertex_indices if (obj.points[i].x,obj.points[i].y)==(x,y))


def assert_joined(ws,child_uid):
    doc=GeoMap(raw(ws))
    outer,child=doc.by_id["OUTER"],doc.by_id[child_uid]
    large,small=geometry_of(outer),geometry_of(child)
    assert large.is_valid and small.is_valid
    assert large.intersection(small).area==pytest.approx(0,abs=1e-10)
    assert large.union(small).equals(Polygon([(0,0),(30,0),(30,30),(0,30)]))
    assert large.area+small.area==pytest.approx(900)
    assert outer.area_m2==pytest.approx(large.area)
    assert child.area_m2==pytest.approx(small.area)
    assert doc.checksum_valid
    return doc


def assert_foreign(before,after):
    a=before.by_id["FOREIGN"]
    b=after.by_id["FOREIGN"]
    assert before.lines[a.start:a.end]==after.lines[b.start:b.end]


@pytest.mark.parametrize("choose_parent",[False,True])
@pytest.mark.parametrize("shared",[False,True])
def test_move_enclave_or_hole_first_corner_moves_both(choose_parent,shared):
    ws,uid,fid=setup()
    before=assert_joined(ws,uid)
    initial=raw(ws)
    target=before.by_id["OUTER" if choose_parent else uid]
    index=index_at(target,8,8)
    result=ws.move_vertex("f0" if choose_parent else fid,index,7,9,
                          shared=shared,snap_radius=0,**auth(ws))
    assert set(result["affected"])=={"OUTER",uid}
    after=assert_joined(ws,uid)
    assert index_at(after.by_id["OUTER"],7,9)>=0
    assert index_at(after.by_id[uid],7,9)>=0
    assert_foreign(before,after)
    assert after.by_id["OUTER"].fields==before.by_id["OUTER"].fields
    changed=raw(ws)
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==initial
    ws.step_history("redo",**auth(ws))
    assert raw(ws)==changed


def test_moving_outer_first_corner_preserves_every_ring_and_global_closure():
    ws,uid,fid=setup()
    before=GeoMap(raw(ws))
    parent=before.by_id["OUTER"]
    first=parent.points[0]
    x,y=first.x,first.y
    nx,ny=(1 if x==0 else 29),(1 if y==0 else 29)
    result=ws.move_vertex("f0",0,nx,ny,shared=False,**auth(ws))
    assert result["affected"]==["OUTER"]
    after=GeoMap(raw(ws))
    obj=after.by_id["OUTER"]
    assert obj.is_closed and len(obj.display_parts)==2
    assert [(p.x,p.y) for p in obj.display_parts[1]]==[
        (p.x,p.y) for p in parent.display_parts[1]]
    assert (obj.points[0].x,obj.points[0].y)==(nx,ny)
    assert (obj.points[-1].x,obj.points[-1].y)==(nx,ny)
    assert geometry_of(after.by_id[uid]).equals(geometry_of(before.by_id[uid]))
    assert_foreign(before,after)


@pytest.mark.parametrize("choose_parent",[False,True])
def test_insert_and_delete_shared_hole_corner(choose_parent):
    ws,uid,fid=setup()
    before=assert_joined(ws,uid)
    obj=before.by_id["OUTER" if choose_parent else uid]
    segment=next(i for i in obj.vertex_indices
                 if {(obj.points[i].x,obj.points[i].y),
                     (obj.points[i+1].x,obj.points[i+1].y)}=={(8,8),(12,8)})
    chosen="f0" if choose_parent else fid
    added=ws.insert_vertex(chosen,segment,10,8,shared=False,**auth(ws))
    assert set(added["affected"])=={"OUTER",uid}
    after=assert_joined(ws,uid)
    index=index_at(after.by_id["OUTER" if choose_parent else uid],10,8)
    removed=ws.delete_vertex(chosen,index,shared=False,**auth(ws))
    assert set(removed["affected"])=={"OUTER",uid}
    assert removed["removedHoles"]==0
    after=assert_joined(ws,uid)
    assert after.by_id["OUTER"].area_m2==884
    assert_foreign(before,after)


def test_delete_child_then_nodes_fills_hole_only_after_last_triangle():
    ws,uid,fid=setup()
    act(ws,{"action":"delete","ids":[fid]})
    initial=raw(ws)
    obj=GeoMap(initial).by_id["OUTER"]
    assert len(obj.ring_indices)==2
    cut=ws.delete_vertex("f0",obj.ring_indices[1][0],shared=False,**auth(ws))
    assert cut["removedHoles"]==0
    triangular=raw(ws)
    obj=GeoMap(triangular).by_id["OUTER"]
    assert obj.is_closed and len(obj.ring_indices[1])==4
    assert obj.area_m2==892
    result=ws.delete_vertex("f0",obj.ring_indices[1][0],shared=False,**auth(ws))
    assert result["removedHoles"]==1
    filled=raw(ws)
    doc=GeoMap(filled)
    obj=doc.by_id["OUTER"]
    assert obj.is_closed and len(obj.display_parts)==1
    assert len(obj.points)==5 and obj.area_m2==900
    assert uid not in doc.by_id
    assert obj.fields["A1"]=="a" and obj.fields["A2"]=="las"
    assert_foreign(GeoMap(initial),doc)
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==triangular
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==initial
    ws.step_history("redo",**auth(ws))
    ws.step_history("redo",**auth(ws))
    assert raw(ws)==filled
    reopened=PreviewWorkspace()
    reopened.load_map(filled,"filled.MAP")
    assert reopened.details("f0")["areaM2"]==900


def test_cannot_fill_hole_with_existing_triangular_enclave():
    ws,uid,fid=setup([[8,8],[12,8],[8,12]])
    initial=raw(ws)
    parent=GeoMap(initial).by_id["OUTER"]
    with pytest.raises(ValueError):
        ws.delete_vertex("f0",parent.ring_indices[1][0],shared=False,**auth(ws))
    assert raw(ws)==initial
    assert_joined(ws,uid)


def test_cannot_move_hole_outside_parent_or_edit_closure_records():
    ws,uid,fid=setup()
    initial=raw(ws)
    parent=GeoMap(initial).by_id["OUTER"]
    with pytest.raises(ValueError):
        ws.move_vertex("f0",parent.ring_indices[1][0],40,40,shared=False,**auth(ws))
    assert raw(ws)==initial
    for ring in parent.ring_indices:
        with pytest.raises(ValueError):
            ws.delete_vertex("f0",ring[-1],shared=False,**auth(ws))
    with pytest.raises(ValueError):
        ws.move_vertex("f0",len(parent.points)-1,10,10,shared=False,**auth(ws))
    assert raw(ws)==initial


def test_node_detail_has_raw_ring_indices_and_ui_has_no_phantom_edges():
    ws,uid,fid=setup()
    obj=GeoMap(raw(ws)).by_id["OUTER"]
    assert ws.details("f0")["vertexParts"]==[r[:-1] for r in obj.ring_indices]
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    root=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const code=fs.readFileSync(process.argv[1],"utf8");
const native=code.slice(code.indexOf("  function nativeWorldPoint("),
                       code.indexOf("  // Węzły łapią kursor"));
const pick=code.slice(code.indexOf("  function containsPoint("),
                     code.indexOf("  function pickLabelAt("));
const coords=[[0,0],[30,0],[30,30],[0,30],[0,0],
  [8,8],[8,12],[12,12],[12,8],[8,8],[0,0]];
const pts=coords.map(([x,y],i)=>({x:-y,y:x,type:i===4?0:1}));
const parent={id:"parent",code:"5310",bbox:[0,0,30,30],closed:true,
  geometry:[coords.slice(0,5),coords.slice(5,10)]};
const child={id:"child",code:"5310",bbox:[8,8,12,12],closed:true,
  geometry:[coords.slice(5,10)]};
const state={detail:{closed:true,points:pts,vertexParts:[[0,1,2,3],[5,6,7,8]]},
  tool:"nodes",scale:100,features:[parent,child]};
const f=new Function("state","worldToScreen","screenToWorld","isVisible",
  native+pick+";return {closestEditableVertex,closestEditableSegment,pick};")(
  state,(x,y)=>({x:x*100,y:y*100}),(x,y)=>({x:x/100,y:y/100}),()=>true);
assert.equal(f.closestEditableVertex({x:800,y:800}),5);
assert.equal(f.closestEditableVertex({x:0,y:0}),0);
assert.equal(f.closestEditableSegment({x:800,y:1000}).segmentIndex,5);
assert.equal(f.closestEditableSegment({x:400,y:400}),null); // P0 / global bridge
assert.deepEqual(f.pick({x:10,y:10}),["child"]);
state.features=[parent];
assert.deepEqual(f.pick({x:10,y:10}),[]);
assert.deepEqual(f.pick({x:20,y:20}),["parent"]);
assert.ok(code.includes("state.selectedVertex=index;deleteSelectedVertex();"));
assert.ok(code.includes("response.removedHoles"));
"""
    result=subprocess.run([node,"-e",script,str(root/"map.js")],
                          capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr


@pytest.mark.parametrize("shared",[False,True])
def test_delete_enclave_nodes_until_it_disappears_and_parent_is_filled(shared):
    ws,uid,fid=setup()
    start=raw(ws)
    child=GeoMap(start).by_id[uid]
    result=ws.delete_vertex(fid,child.vertex_indices[0],shared=shared,**auth(ws))
    assert result["removedHoles"]==0 and set(result["affected"])=={"OUTER",uid}
    triangle=raw(ws)
    doc=assert_joined(ws,uid)
    assert len(doc.by_id[uid].vertex_indices)==3
    assert doc.by_id["OUTER"].area_m2==892
    result=ws.delete_vertex(fid,doc.by_id[uid].vertex_indices[0],
                            shared=shared,**auth(ws))
    assert result["removedEnclave"]==uid
    assert result["removedHoles"]==1
    assert result["selectedId"]=="f0"
    assert result["object"]["sourceUid"]=="OUTER"
    assert result["object"]["areaM2"]==900
    assert result["sourceCode"]=="5310" and result["foreignCodesProtected"]
    assert set(result["affected"])=={"OUTER",uid}
    assert uid not in ws._overlay_uids()
    filled=raw(ws)
    doc=GeoMap(filled)
    assert doc.checksum_valid
    assert doc.declared_lines==len(doc.lines)
    assert uid not in doc.by_id
    assert doc.by_id["OUTER"].area_m2==900
    assert len(doc.by_id["OUTER"].display_parts)==1
    assert doc.by_id["OUTER"].fields==GeoMap(start).by_id["OUTER"].fields
    assert_foreign(GeoMap(start),doc)
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==triangle
    assert uid in ws._overlay_uids()
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==start
    ws.step_history("redo",**auth(ws))
    ws.step_history("redo",**auth(ws))
    assert raw(ws)==filled
    reopened=PreviewWorkspace()
    reopened.load_map(filled,"filled.MAP")
    assert reopened.details("f0")["areaM2"]==900


def test_collapse_triangle_keeps_other_holes_and_enclaves():
    ws,uid,fid=setup([[8,8],[12,8],[8,12]])
    other=act(ws,{"action":"create","code":"5310","cutContained":True,
                  "fields":{"A1":"c"},"points":[[18,18],[22,18],[22,22],[18,22]]})
    other_uid=other["createdUids"][0]
    before=GeoMap(raw(ws))
    result=ws.delete_vertex(fid,0,shared=False,**auth(ws))
    assert result["removedEnclave"]==uid
    doc=GeoMap(raw(ws))
    assert set(doc.by_id)=={"OUTER","FOREIGN",other_uid}
    assert doc.by_id["OUTER"].area_m2==884
    assert len(geometry_of(doc.by_id["OUTER"]).interiors)==1
    old,new=before.by_id[other_uid],doc.by_id[other_uid]
    assert before.lines[old.start:old.end]==doc.lines[new.start:new.end]
    assert_foreign(before,doc)


def test_collapse_triangle_parent_with_collinear_hole_nodes():
    # An imported parent may have more native P records than its exact
    # triangular enclave, while still representing precisely the same area.
    from geostudio.web_app.ring_nodes import edit_multipart
    ws,uid,fid=setup([[8,8],[12,8],[8,12]])
    outer=ws._doc.by_id["OUTER"]
    segment=next(i for i in outer.vertex_indices if
                 {(outer.points[i].x,outer.points[i].y),
                  (outer.points[i+1].x,outer.points[i+1].y)}=={(8,8),(12,8)})
    edit_multipart(ws._doc,"OUTER",insert=(segment,[(10,8)]))
    ws._reindex(ws._doc,ws._doc.filename)
    assert_joined(ws,uid)
    assert len(ws._doc.by_id["OUTER"].ring_indices[1])==5
    response=ws.delete_vertex(fid,0,shared=False,**auth(ws))
    assert response["removedEnclave"]==uid and response["object"]["areaM2"]==900


def test_collapse_is_rejected_if_another_same_code_object_occupies_hole():
    ws,uid,fid=setup([[8,8],[12,8],[8,12]])
    # Deliberately malformed legacy overlap: don't silently cover an
    # unrelated same-code polygon when the enclosing triangle disappears.
    other=ws._doc.append_polygon([(8.5,8.5),(9,8.5),(8.5,9)],
                                 code="5310",fields={"A1":"overlap"})
    ws._reindex(ws._doc,ws._doc.filename)
    initial=raw(ws)
    with pytest.raises(ValueError,match="nakłada"):
        ws.delete_vertex(fid,0,shared=False,**auth(ws))
    assert raw(ws)==initial
    assert other in ws._doc.by_id and uid in ws._doc.by_id


def test_collapse_returns_current_parent_id_when_child_is_before_parent():
    # Imported MAPs need not order the enclave after its enclosing object.
    ws,uid,fid=setup([[8,8],[12,8],[8,12]])
    doc=ws._doc
    child=doc.by_id[uid]
    records=doc.lines[child.start:child.end]
    del doc.lines[child.start:child.end]
    doc.lines[doc.by_id["OUTER"].start:doc.by_id["OUTER"].start]=records
    doc._parse()
    ws._reindex(doc,doc.filename)
    assert ws.details("f0")["sourceUid"]==uid
    assert ws.details("f1")["sourceUid"]=="OUTER"
    result=ws.delete_vertex("f0",0,shared=False,**auth(ws))
    assert result["selectedId"]=="f0"
    assert result["object"]["sourceUid"]=="OUTER"
    assert ws.step_history("undo",**auth(ws))["selectedId"]=="f0"
    assert ws.details("f0")["sourceUid"]==uid
    assert ws.step_history("redo",**auth(ws))["selectedId"]=="f0"
    assert ws.details("f0")["sourceUid"]=="OUTER"


def test_final_enclave_click_reselects_current_parent_in_browser():
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    root=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const code=fs.readFileSync(process.argv[1],"utf8");
const part=code.slice(code.indexOf("  async function deleteSelectedVertex()"),
                      code.indexOf("  async function commitVertexDrag("));
const state={tool:"nodes",detail:{closed:true,code:"5310"},edit:{},editBusy:false,
  active:"old-child",selectedVertex:2,pinned:new Set(["old-child","other"]),
  selectionRequest:1};
const refreshed=[],messages=[];
let requested;
const api=async(path,options)=>{
 requested={path,options};
 return {removedEnclave:"child",removedHoles:1,selectedId:"new-parent",
         sourceCode:"5310",foreignCodesProtected:true,
         affectedObjects:[{uid:"child",code:"5310"},{uid:"parent",code:"5310"}]};
};
const f=new Function("state","api","editRequestBody","updateEditState","updateDeleteNodeButton",
 "refreshEditedDocument","updateSelectionCount","inform","requestDraw",
 part+";return deleteSelectedVertex;")(
 state,api,()=>({}),()=>{},()=>{},async fid=>refreshed.push(fid),()=>{},
 m=>messages.push(m),()=>{});
(async()=>{
 await f();
 assert.equal(requested.path,"/api/object/old-child/vertices/2");
 assert.deepEqual(refreshed,["new-parent"]);
 assert.equal(state.pinned.size,0);
 assert.equal(state.selectedVertex,null);
 assert.equal(state.editBusy,false);
 assert.match(messages[0],/Usunięto enklawę i wypełniono otwór/);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    result=subprocess.run([node,"-e",script,str(root/"map.js")],
                          capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr



def test_imported_two_p0_rings_plus_global_p1_can_edit_shell_and_hole():
    # Synthetic reproduction of the native layout observed in Marianow:
    # both the exterior and hole end at P0; a global P1 follows.
    builder=MapBuilder().raw("*5310 255  24          0  #").field("ID","OUTER").field("A1","2fx")
    for x,y,flag in [(0,0,1),(30,0,1),(30,30,1),(0,30,1),(0,0,0),
                     (8,8,1),(8,12,1),(12,12,1),(12,8,1),(8,8,0),(0,0,1)]:
        builder.raw(f"P {flag}   {x:.3f}   {y:.3f}")
    source=(builder.object("5310","CHILD",{"A1":"child"},[(8,8),(12,8),(12,12),(8,12)])
                   .object("5220","FOREIGN",{"A1":"R"},[(0,0),(30,0),(30,30),(0,30)]).build())
    ws=PreviewWorkspace()
    ws.load_map(source,"imported-enclave.MAP")
    before=GeoMap(source)
    parent=before.by_id["OUTER"]
    assert parent.is_closed and len(parent.display_parts)==2
    assert parent.ring_indices==[[0,1,2,3,4],[5,6,7,8,9]]
    assert ws.details("f0")["closed"]
    assert ws.details("f0")["vertexParts"]==[[0,1,2,3],[5,6,7,8]]
    assert parent.area_m2==884
    ws.move_vertex("f0",0,1,1,shared=False,**auth(ws))
    after=GeoMap(raw(ws))
    assert after.by_id["OUTER"].is_closed
    assert after.by_id["OUTER"].points[9].point_type==0
    assert (after.by_id["OUTER"].points[-1].x,after.by_id["OUTER"].points[-1].y)==(1,1)
    assert [(p.x,p.y,p.point_type) for p in after.by_id["OUTER"].display_parts[1]]==[
        (p.x,p.y,p.point_type) for p in parent.display_parts[1]]
    assert geometry_of(after.by_id["CHILD"]).equals(geometry_of(before.by_id["CHILD"]))
    assert_foreign(before,after)
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==source
    ws.move_vertex("f0",5,7,9,shared=False,**auth(ws))
    assert_joined(ws,"CHILD")
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==source
    added=ws.insert_vertex("f0",0,15,0,shared=False,**auth(ws))
    assert added["sourceCode"]=="5310"
    edited=GeoMap(raw(ws)).by_id["OUTER"]
    index=index_at(edited,15,0)
    ws.delete_vertex("f0",index,shared=False,**auth(ws))
    assert geometry_of(GeoMap(raw(ws)).by_id["OUTER"]).equals(geometry_of(parent))


def test_unrelated_trailing_p1_is_not_a_global_closure():
    builder=MapBuilder().raw("*5310 255  24          0").field("ID","BAD")
    for x,y,flag in [(0,0,1),(30,0,1),(30,30,1),(0,30,1),(0,0,0),(99,99,1)]:
        builder.raw(f"P {flag}   {x:.3f}   {y:.3f}")
    obj=GeoMap(builder.build()).by_id["BAD"]
    assert not obj.is_closed
    assert obj.ring_indices==[]
