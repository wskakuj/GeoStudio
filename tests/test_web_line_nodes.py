"""Native open/closed line nodes in P mode, including 5214 junctions."""
from pathlib import Path
import shutil
import subprocess

import pytest

from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app.data import PreviewWorkspace


def auth(ws):
    status=ws.editing_status()
    return dict(document_token=status["documentToken"],revision=status["revision"])


def raw(ws):
    return ws.export_copy(auth(ws)["document_token"])[1]


def coords(ws,uid):
    return [(p.x,p.y) for p in ws._doc.by_id[uid].points]


def setup():
    source=(MapBuilder().object("5214","MAIN",{"A2":"70"},
                  [(0,0),(10,0),(20,0)],closed=False)
        .object("5214","BRANCH",{},[(10,0),(10,15)],closed=False)
        .object("5310","FOREST",{"A1":"1a"},[(0,0),(10,0),(10,10),(0,10)])
        .object("6900","LABEL",{"TX":"70"},[(3,3),(4,3)],closed=False)
        .build())
    ws=PreviewWorkspace();ws.load_map(source,"lines.MAP")
    return ws,source


def test_open_line_endpoints_move_and_same_code_shared_nodes_undo():
    ws,source=setup()
    d=ws.details("f0")
    assert not d["closed"] and d["lineNodeEditable"]
    assert d["vertexParts"]==[[0,1,2]] and d["segmentIndices"]==[0,1]
    result=ws.move_vertex("f0",1,10,2,shared=True,**auth(ws))
    assert result["foreignCodesProtected"] and result["sourceCode"]=="5214"
    assert {o["uid"] for o in result["affectedObjects"]}=={"MAIN","BRANCH"}
    assert coords(ws,"MAIN")==[(0,0),(10,2),(20,0)]
    assert coords(ws,"BRANCH")==[(10,2),(10,15)]
    ws.move_vertex("f0",2,22,1,shared=False,**auth(ws))
    assert coords(ws,"MAIN")[-1]==(22,1)
    ws.step_history("undo",**auth(ws))
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==source


def test_insert_delete_open_line_and_protect_minimum_and_foreign_code():
    ws,source=setup()
    result=ws.insert_vertex("f0",0,5,0,shared=False,**auth(ws))
    assert result["insertedVertexIndex"]==1
    assert coords(ws,"MAIN")==[(0,0),(5,0),(10,0),(20,0)]
    ws.delete_vertex("f0",1,shared=False,**auth(ws))
    assert coords(ws,"MAIN")==[(0,0),(10,0),(20,0)]
    ws.delete_vertex("f0",2,shared=False,**auth(ws))
    assert coords(ws,"MAIN")==[(0,0),(10,0)]
    before=raw(ws)
    with pytest.raises(ValueError):
        ws.delete_vertex("f0",1,shared=False,**auth(ws))
    assert raw(ws)==before
    with pytest.raises(ValueError):
        ws.move_vertex("f3",0,5,5,shared=False,**auth(ws))
    assert raw(ws)==before
    a,b=GeoMap(source),GeoMap(raw(ws))
    for uid in ("FOREST","LABEL","BRANCH"):
        x,y=a.by_id[uid],b.by_id[uid]
        assert a.lines[x.start:x.end]==b.lines[y.start:y.end]


def test_shared_t_junction_inserts_node_in_closed_5214_and_preserves_closure():
    source=(MapBuilder().object("5214","OUTSIDE",{},
               [(0,0),(100,0),(100,100),(0,100)])
        .object("5214","DIVIDER",{},[(50,.003),(50,100)],closed=False)
        .build())
    ws=PreviewWorkspace();ws.load_map(source,"boundary.MAP")
    assert len(ws.compartment_areas(**auth(ws))["areas"])==2
    result=ws.move_vertex("f1",0,51,2,shared=True,**auth(ws))
    assert result["insertedSameCodeVertices"]==1
    assert (51,2) in coords(ws,"OUTSIDE")
    assert coords(ws,"DIVIDER")[0]==(51,2)
    assert ws._doc.by_id["OUTSIDE"].is_closed
    assert len(ws.compartment_areas(**auth(ws))["areas"])==2
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==source
    ws.move_vertex("f0",0,-1,-1,shared=False,**auth(ws))
    assert coords(ws,"OUTSIDE")[0]==coords(ws,"OUTSIDE")[-1]==(-1,-1)


def test_native_p0_terminator_and_point_suffix_preserved():
    builder=MapBuilder().raw("*5214 16711680  22          0").field("ID","LINE")
    for row in ("P 1   0.000   0.000 ,A","P 1   10.000   0.000 ,B",
                "P 0   20.000   0.000 ,C","P 1   30.000   0.000 ,D",
                "P 1   40.000   0.000 ,E"):
        builder.raw(row)
    source=builder.build()
    ws=PreviewWorkspace();ws.load_map(source,"multipart-line.MAP")
    d=ws.details("f0")
    assert d["vertexParts"]==[[0,1,2],[3,4]]
    assert d["segmentIndices"]==[0,1,3]
    assert d["vertexPartClosed"]==[False,False]
    ws.move_vertex("f0",2,20,1,shared=False,**auth(ws))
    assert b"P 0   20.000   1.000 ,C" in raw(ws)
    with pytest.raises(ValueError):
        ws.insert_vertex("f0",2,25,0,shared=False,**auth(ws))
    ws.delete_vertex("f0",2,shared=False,**auth(ws))
    assert b"P 0   10.000   0.000 ,B" in raw(ws)
    assert ws.details("f0")["vertexParts"]==[[0,1],[2,3]]
    ws.step_history("undo",**auth(ws))
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==source


def test_line_node_client_hits_last_vertex_and_never_uses_hidden_p0_bridge():
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    js=Path(__file__).resolve().parents[1]/"geostudio/web_app/static/map.js"
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  function nativeWorldPoint("),text.indexOf("  // Węzły łapią kursor"));
const pts=[{x:0,y:0,type:1},{x:0,y:10,type:1},{x:0,y:20,type:0},
 {x:0,y:40,type:1},{x:0,y:50,type:1}];
const state={detail:{closed:false,lineNodeEditable:true,points:pts,
 vertexParts:[[0,1,2],[3,4]],segmentIndices:[0,1,3]}};
const f=new Function("state","worldToScreen","screenToWorld",
 part+";return {editableVertices,closestEditableVertex,closestEditableSegment};")(
 state,(x,y)=>({x:x*10,y:y*10}),(x,y)=>({x:x/10,y:y/10}));
assert.equal(f.editableVertices().length,5);
assert.equal(f.closestEditableVertex({x:500,y:0}),4);
assert.equal(f.closestEditableVertex({x:200,y:0}),2);
assert.equal(f.closestEditableSegment({x:450,y:0}).segmentIndex,3);
assert.equal(f.closestEditableSegment({x:300,y:0}),null);
state.detail.geometryTruncated=true;
assert.equal(f.closestEditableVertex({x:500,y:0}),-1);
assert.equal(f.closestEditableSegment({x:450,y:0}),null);
"""
    result=subprocess.run([node,"-e",script,str(js)],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
