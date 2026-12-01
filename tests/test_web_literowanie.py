"""Integrated FORESTLY lettering: spatial parity, safe preview and native MAP."""
from __future__ import annotations

from itertools import islice
from pathlib import Path
import random
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from conftest import MapBuilder
from forestly_literacja_reference import (forestry_letters as reference_letters,
    parse_objects as reference_parse,order_by_forest_complexes as reference_order)
from geostudio.geomap import GeoMap
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.literowanie import forestry_letters,plan_literation
from geostudio.web_app.server import create_app


def square(x,y,size=10):
    return [(x,y),(x+size,y),(x+size,y+size),(x,y+size)]


def auth(ws):
    status=ws.editing_status()
    return dict(document_token=status["documentToken"],revision=status["revision"])


def raw(ws):
    return ws.export_copy(auth(ws)["document_token"])[1]


def workspace(data):
    ws=PreviewWorkspace()
    ws.load_map(data,"Literowanie.MAP")
    return ws


def apply(ws,report):
    return ws.apply_literation(report["tolerance"],preview_key=report["previewKey"],
                              fallback_oddzial=report["fallbackOddzial"],**auth(ws))


def records(doc,uid):
    o=doc.by_id[uid]
    return doc.lines[o.start:o.end]


def fixture():
    # Keep an isolated object geographically between members of a complex:
    # completing the complex takes precedence over simple spatial sorting.
    return (MapBuilder(ext=(5000,0,0,200,200))
        .raw(";# keep header note")
        .object("5310","SW",{"A1":"7","A2":"Ls","TX":"1"},square(0,0))
        .object("5310","C",{"A1":"7","A6":"999","TX":"2"},square(80,100))
        .object("5310","D",{"A1":"old","A6":"7z","TX":"9"},square(95,70))
        .object("5310","A",{"A1":"7z","A2":"bór","TX":"8"},square(100,100))
        .raw("L 2 0.000 -1.500 0.0000000 1.0000000 21")
        .raw("L 3 0.000 0.000 0.0015708 1.0000000 21")
        .raw("L 1 0.000 0.000 0.0015708 1.0000000 21")
        .raw(":UNKNOWN[zachowaj]")
        .object("5310","B",{"A1":"7","TX":"3"},square(90,100))
        .object("5310","OTHER",{"A6":"8a","A2":"Ls"},square(100,100))
        .object("5220","LAND",{"A1":"99","A2":"R"},square(0,0,200))
        .build())


def test_alphabet_and_reference_suffix_sequence():
    result=list(islice(forestry_letters(),250))
    assert result==list(islice(reference_letters(),250))
    assert result[:22]==list("abcdfghijklmnoprstwxyz")
    assert result[22:26]==["ax","bx","cx","dx"]
    assert len(set(result))==len(result)


@pytest.mark.parametrize("tolerance",[0.0,1.0,2.0])
def test_original_forestly_order_matches_on_ordinary_polygons(tolerance):
    rng=random.Random(137)
    locations=[(x*11,y*11) for x in range(6) for y in range(5)]
    rng.shuffle(locations)
    b=MapBuilder()
    for i,(x,y) in enumerate(locations):
        # Integer coordinates avoid cancellation differences in the legacy
        # shoelace centroid. Geometry and source order are independent of TX.
        b.object("5310",f"S{i}",{"A1":str(1+i%2)+"z","TX":str(100-i)},square(x,y))
    b.object("5220","FOREIGN",{"A1":"12"},square(0,0))
    data=b.build()
    old=reference_parse(data.decode("cp1250").splitlines())
    expected=[]
    for number in ("1","2"):
        group=[o for o in old if o.layer=="5310" and o.oddzial==number]
        ordered,_=reference_order(group,tolerance)
        for i,(obj,letter) in enumerate(zip(ordered,reference_letters()),1):
            expected.append((obj.attrs["ID"],number+letter,obj.complex_no,i))
    report=plan_literation(GeoMap(data),tolerance)
    assert [(r["uid"],r["after"],r["complex"],r["sequence"]) for r in report["rows"]]==expected


@pytest.mark.parametrize("eol",["\r\n","\n"])
def test_preview_apply_preserves_all_other_records_and_undo(eol):
    data=fixture().replace(b"\r\n",eol.encode())
    # Use valid input checksums for both line endings.
    data=GeoMap(data).to_bytes()
    ws=workspace(data)
    before=GeoMap(data)
    start=raw(ws)
    report=ws.preview_literation(1.0,**auth(ws))
    assert raw(ws)==start and not ws.editing_status()["dirty"]
    assert report["selected"]==6 and report["changedObjects"]==6
    assert report["complexes"]==4
    assert [(r["uid"],r["after"],r["complex"]) for r in report["rows"]]==[
        ("A","7a",1),("B","7b",1),("C","7c",1),("D","7d",2),("SW","7f",3),
        ("OTHER","8a",1)]
    response=apply(ws,report)
    assert response["changed"] and response["changedObjects"]==6
    assert response["dirty"] and response["canUndo"]
    output=raw(ws)
    after=GeoMap(output)
    assert after.checksum_valid and after.declared_lines==len(after.lines)
    assert records(before,"LAND")==records(after,"LAND")
    assert b":UNKNOWN[zachowaj]" in output
    for uid in ("A","B","C","D","SW","OTHER"):
        old,new=before.by_id[uid],after.by_id[uid]
        assert old.fields.get("A6")==new.fields.get("A6")
        assert old.fields.get("TX")==new.fields.get("TX")
        assert old.fields.get("A2")==new.fields.get("A2")
        assert old.points==new.points
        assert old.style==new.style
        assert all(r in records(after,uid) for r in records(before,uid)
                   if not r.startswith(b":A1["))
        assert {r.split()[1] for r in records(after,uid) if r.startswith(b"L ")}=={b"1",b"2",b"3"}
    assert after.by_id["OTHER"].fields["A1"]=="8a"
    assert after.by_id["C"].fields["A6"]=="999"
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==start
    ws.step_history("redo",**auth(ws))
    assert raw(ws)==output
    reopened=workspace(output)
    second=reopened.preview_literation(1.0,**auth(reopened))
    assert second["changedObjects"]==0 and not second["canApply"]
    assert not apply(reopened,second)["changed"]


def test_tolerance_is_exact_and_numbering_restarts_per_oddzial():
    b=MapBuilder()
    b.object("5310","A",{"A1":"1"},square(0,0))
    b.object("5310","B",{"A1":"1"},square(11,0))
    b.object("5310","C",{"A1":"1"},square(22.125,0))
    b.object("5310","D",{"A1":"2"},square(11,0))
    doc=GeoMap(b.build())
    one=plan_literation(doc,1)
    assert [(g["oddzial"],g["complexes"]) for g in one["groups"]]==[("1",2),("2",1)]
    assert one["rows"][-1]["after"]=="2a"
    two=plan_literation(doc,1.125)
    assert two["groups"][0]["complexes"]==1


def test_real_p0_hole_and_enclave_centroids_and_unmodified_geometry():
    doc=GeoMap((MapBuilder()
        .object("5310","OUTER",{"A1":"5"},square(0,0,30))
        .object("5310","INNER",{"A1":"5"},square(8,8,4))
        .object("5310","SEPARATE",{"A1":"5"},square(13,13,1))
        .build()))
    shell=square(0,0,30)
    # Large courtyard. Exact matching child belongs to a second hole.
    hole=square(8,8,4)
    other_hole=square(12.5,12.5,3)
    close=lambda ring:ring+[ring[0]]
    doc.replace_polygon_components("OUTER",[close(shell),close(list(reversed(hole))),
                                                 close(list(reversed(other_hole)))])
    ws=workspace(doc.to_bytes())
    original=GeoMap(raw(ws))
    report=ws.preview_literation(0,**auth(ws))
    rows={r["uid"]:r for r in report["rows"]}
    assert rows["OUTER"]["complex"]==rows["INNER"]["complex"]
    assert rows["OUTER"]["complex"]!=rows["SEPARATE"]["complex"]
    assert rows["OUTER"]["areaM2"]==875
    apply(ws,report)
    result=GeoMap(raw(ws))
    for uid in rows:
        assert original.by_id[uid].points==result.by_id[uid].points
    assert len(result.by_id["OUTER"].display_parts)==3


@pytest.mark.parametrize("fields,points,closed,duplicate,error",[
    ({"A1":"b","A6":"z"},square(0,0),True,False,"Brak numeru"),
    ({"A1":"2"},[(0,0),(10,10),(10,0),(0,10)],True,False,"geometria"),
    ({"A1":"2"},square(0,0),False,False,"geometria"),
    ({"A1":"2"},square(0,0),True,True,"niejednoznaczne"),
])
def test_invalid_map_is_not_partially_literated(fields,points,closed,duplicate,error):
    b=MapBuilder().object("5310","GOOD",{"A1":"1"},square(30,30))
    b.object("5310","BAD",fields,points,closed=closed)
    if duplicate:b.object("5220","BAD",{"A1":"5"},square(60,60))
    ws=workspace(b.build())
    initial=raw(ws)
    with pytest.raises(ValueError,match=error):
        ws.preview_literation(1,**auth(ws))
    assert raw(ws)==initial
    assert not ws.editing_status()["canUndo"]


def test_explicit_missing_oddzial_is_applied_only_to_missing_numbers_and_undoable():
    b=MapBuilder()
    b.object("5310","GOOD",{"A1":"1"},square(0,0))
    b.object("5310","BLANK",{"A1":""},square(10,0))
    b.object("5310","ABSENT",{"TX":"3"},square(20,0))
    b.object("5310","LETTER",{"A1":"b","A6":"z"},square(30,0))
    b.object("5310","A6",{"A1":"z","A6":"8a"},square(40,0))
    b.object("5310","OTHER",{"A1":"9","A6":"1"},square(50,0))
    b.object("5220","FOREIGN",{},square(60,0))
    ws=workspace(b.build())
    original=raw(ws)
    with pytest.raises(ValueError,match=r"Brak numeru.*BLANK.*A1=''"):
        ws.preview_literation(1,**auth(ws))
    assert raw(ws)==original
    report=ws.preview_literation(1,fallback_oddzial="1",**auth(ws))
    assert report["fallbackCount"]==3 and report["fallbackOddzial"]=="1"
    rows={r["uid"]:r for r in report["rows"]}
    assert set(rows)=={"GOOD","BLANK","ABSENT","LETTER","A6","OTHER"}
    for uid in ("BLANK","ABSENT","LETTER"):
        assert rows[uid]["oddzial"]=="1" and rows[uid]["oddzialSource"]=="manual"
    assert rows["GOOD"]["oddzialSource"]=="A1"
    assert rows["A6"]["oddzial"]=="8" and rows["A6"]["oddzialSource"]=="A6"
    assert rows["OTHER"]["oddzial"]=="9"
    assert raw(ws)==original and not ws.editing_status()["dirty"]
    with pytest.raises(RuntimeError,match="Podgląd"):
        ws.apply_literation(1,preview_key=report["previewKey"],fallback_oddzial="2",**auth(ws))
    assert raw(ws)==original
    apply(ws,report)
    after=GeoMap(raw(ws))
    assert {after.by_id[uid].fields["A1"] for uid in ("GOOD","BLANK","ABSENT","LETTER")}=={"1a","1b","1c","1d"}
    assert after.by_id["A6"].fields["A1"]=="8a"
    assert after.by_id["OTHER"].fields["A1"]=="9a"
    assert records(after,"FOREIGN")==records(GeoMap(original),"FOREIGN")
    ws.step_history("undo",**auth(ws))
    assert raw(ws)==original


@pytest.mark.parametrize("value",[1,True,"1a","-1","1.2","1"*129,{},[]])
def test_invalid_fallback_oddzial_rejected(value):
    ws=workspace(fixture())
    with pytest.raises(ValueError,match="Numer oddziału"):
        ws.preview_literation(1,fallback_oddzial=value,**auth(ws))


def test_explicit_fallback_does_not_bypass_invalid_geometry():
    b=MapBuilder().object("5310","BAD",{},square(0,0),closed=False)
    ws=workspace(b.build())
    with pytest.raises(ValueError,match="geometria"):
        ws.preview_literation(1,fallback_oddzial="1",**auth(ws))


@pytest.mark.parametrize("tol",[-1,1001,"1",float("nan"),float("inf"),True,None,10**500])
def test_invalid_tolerance_rejected(tol):
    ws=workspace(fixture())
    with pytest.raises(ValueError,match="Tolerancja"):
        ws.preview_literation(tol,**auth(ws))


def test_plan_token_tolerance_revision_and_document_checks():
    ws=workspace(fixture())
    first=ws.preview_literation(1,**auth(ws))
    with pytest.raises(RuntimeError):
        ws.apply_literation(1,preview_key="fake",**auth(ws))
    with pytest.raises(RuntimeError):
        ws.apply_literation(2,preview_key=first["previewKey"],**auth(ws))
    second=ws.preview_literation(1,**auth(ws))
    assert first["previewKey"]!=second["previewKey"]
    with pytest.raises(RuntimeError):
        apply(ws,first)
    ws.edit_fields("f0",{"A1":"7z"},**auth(ws))
    with pytest.raises(RuntimeError):
        apply(ws,second)
    third=ws.preview_literation(1,**auth(ws))
    ws.load_map(fixture(),"new.MAP")
    with pytest.raises(RuntimeError):
        apply(ws,third)


def test_literation_http_requires_preview_and_native_csv_is_allowed():
    app=create_app()
    with TestClient(app) as client:
        headers={"X-GeoStudio-Token":app.state.api_token}
        meta=client.post("/api/map",content=fixture(),headers={**headers,"X-Map-Name":"test.MAP"}).json()
        payload=dict(documentToken=meta["documentToken"],revision=0,tolerance=1)
        report=client.post("/api/literowanie/preview",headers=headers,json=payload)
        assert report.status_code==200,report.text
        assert client.post("/api/literowanie/apply",headers=headers,
                           json={**payload,"previewKey":"bad"}).status_code==409
        result=client.post("/api/literowanie/apply",headers=headers,
                           json={**payload,"previewKey":report.json()["previewKey"]})
        assert result.status_code==200,result.text
        assert result.json()["changedObjects"]==6
        csv=client.post("/api/export/buffer",content=b"oddzial;A1\r\n7;7a\r\n",headers={
            **headers,"X-Export-Name":"RAPORT_LITERACJI.csv","X-Export-Format":"csv",
            "X-Document-Token":meta["documentToken"],"X-Document-Revision":"1"})
        assert csv.status_code==200,csv.text
        out=client.get("/api/export/map",headers=headers,params={"documentToken":meta["documentToken"]})
        assert out.status_code==200
        assert GeoMap(out.content).by_id["A"].fields["A1"]=="7a"


def test_literation_modal_preview_apply_and_safe_csv():
    root=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(root/"index.html").read_text("utf-8")
    assert 'id="tool-literowanie"' in html
    assert 'id="literowanie-tolerance" type="text" inputmode="decimal" maxlength="12" value="1.0"' in html
    assert 'id="literowanie-apply" class="button primary" disabled' in html
    assert 'id="literowanie-fallback-oddzial"' in html
    node=shutil.which("node")
    if not node:pytest.skip("Node.js is required")
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const code=fs.readFileSync(process.argv[1],"utf8");
const part=code.slice(code.indexOf("  let literowaniePreview="),
                      code.indexOf("  function invalidateBulkPreview("));
const elements={};
const create=()=>({children:[],append(...v){this.children.push(...v);},
  replaceChildren(){this.children=[];},textContent:"",hidden:false,disabled:false});
const $=id=>elements[id]||(elements[id]=create());
$("literowanie-tolerance").value="1,0";
$("literowanie-fallback-oddzial").value="7";
$("literowanie-dialog").open=true;
const state={meta:{name:"test.MAP"},edit:{documentToken:"map",revision:0},editBusy:false,active:"f0"};
const report={documentToken:"map",revision:0,previewKey:"one",selected:1,
  changedObjects:1,unchanged:0,complexes:1,canApply:true,fallbackCount:1,fallbackOddzial:"7",groups:[
    {oddzial:"7",count:1,complexes:1,changed:1,first:"7a",last:"7a"}],
  rows:[{oddzial:"7",complex:1,sequence:1,tx:"=1+1",before:"7z",after:"7a",
    areaM2:5,x:-2,y:3,line:3,uid:'U"ID',oddzialSource:"manual"}]};
const calls=[],refresh=[],notices=[];
const api=async(path,options)=>{
 const request=JSON.parse(options.body);calls.push({path,request});
 return path.endsWith("/preview")?report:{documentToken:"map",revision:1,changedObjects:1};
};
const f=new Function("$","state","document","display","editRequestBody","updateEditState",
 "api","refreshEditedDocument","inform","downloadLayoutFile",
 part+";return {previewLiterowanie,applyLiterowanie,saveLiterowanieCsv,literowanieCsv,updateLiterowanieControls};")(
 $,state,{createElement:create},String,()=>({...state.edit}),s=>{state.edit=s;},api,
 async fid=>refresh.push(fid),m=>notices.push(m),async()=>true);
(async()=>{
 f.updateLiterowanieControls();assert.equal($("literowanie-apply").disabled,false);
 await f.previewLiterowanie();
 assert.equal(calls[0].request.tolerance,1);
 assert.equal(calls[0].request.fallbackOddzial,"7");
 assert.ok($("literowanie-summary").textContent.includes("Uzupełniony oddział 7"));
 assert.equal($("literowanie-apply").disabled,false);
 assert.equal($("literowanie-csv").disabled,false);
 const csv=f.literowanieCsv(report);
 assert.ok(csv.startsWith("\uFEFF"));
 assert.ok(csv.includes("\"'=1+1\""));
 assert.ok(csv.includes('"U""ID"'));
 assert.ok(csv.includes('"-2"'));
 await f.applyLiterowanie({preventDefault(){}});
 assert.equal(calls[1].request.previewKey,"one");
 assert.equal(calls[1].request.fallbackOddzial,"7");
 assert.ok(csv.includes('"manual"'));
 assert.deepEqual(refresh,["f0"]);
 assert.equal($("literowanie-apply").disabled,true);
 assert.equal($("literowanie-csv").disabled,false);
 assert.equal(state.editBusy,false);
 await f.saveLiterowanieCsv();
 assert.ok(notices.some(m=>m.includes("CSV")));
 // Reopen a fresh revision: one click must execute preview and apply.
 state.edit={documentToken:"map",revision:0};
 $("literowanie-fallback-oddzial").value="7";
 await f.applyLiterowanie({preventDefault(){}});
 assert.equal(calls.length,4);
 assert.ok(calls[2].path.endsWith("/preview"));
 assert.ok(calls[3].path.endsWith("/apply"));
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    result=subprocess.run([node,"-e",script,str(root/"map.js")],
                          capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
