import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient
from geostudio.web_app import server
from geostudio.web_app.shortcuts import defaults, validate_bindings

STATIC=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"


def test_catalog_matches_server_and_no_default_conflicts():
    js=(STATIC/"map.js").read_text("utf-8")
    catalog=json.loads(re.search(r"const shortcutCatalog=(\[.*?\]);",js).group(1))
    assert {a["id"]:a["key"] for a in catalog}==defaults()
    assert validate_bindings(defaults())==defaults()
    assert defaults()["select"]=="S" and defaults()["leaderMode"]=="Shift+S"


def test_shortcuts_persist_validate_conflicts_and_preserve_other_settings(tmp_path,monkeypatch):
    path=tmp_path/"preferences.json"
    path.write_text(json.dumps({"last_number_size":90}),encoding="utf-8")
    monkeypatch.setattr(server,"preference_file",lambda:path)
    app=server.create_app()
    headers={"X-GeoStudio-Token":app.state.api_token}
    endpoint="/api/preferences/shortcuts"
    with TestClient(app) as c:
        assert c.get(endpoint).status_code==403
        assert c.get(endpoint,headers=headers).json()["bindings"]==defaults()
        modified={**defaults(),"copy":"Ctrl+Shift+C","paste":"F8","lettering":"F9","leaderMode":""}
        assert c.post(endpoint,headers=headers,json={"bindings":modified}).json()["bindings"]==modified
        for bad in ({"copy":"Ctrl+V"},{"copy":"Alt+F4"},{"copy":True},{"unknown":"F8"}):
            assert c.post(endpoint,headers=headers,json={"bindings":bad}).status_code==400
        assert c.get(endpoint,headers=headers).json()["bindings"]==modified
    app=server.create_app()
    with TestClient(app) as c:
        assert c.get(endpoint,headers={"X-GeoStudio-Token":app.state.api_token}).json()["bindings"]==modified
    assert json.loads(path.read_text("utf-8"))["last_number_size"]==90


def test_key_normalization_and_remapping():
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    script=r"""
const fs=require("node:fs"),assert=require("node:assert/strict");
const text=fs.readFileSync(process.argv[1],"utf8");
const part=text.slice(text.indexOf("  const shortcutCatalog="),text.indexOf("  const commands = ["));
const f=new Function(part+`
 return {shortcutKey,matchShortcut,shortcutBindings};
`)();
assert.equal(f.shortcutKey({key:"c",ctrlKey:true}),"Ctrl+C");
assert.equal(f.shortcutKey({key:"C",ctrlKey:true,shiftKey:true}),"Ctrl+Shift+C");
assert.equal(f.shortcutKey({key:"{",code:"BracketLeft",shiftKey:true}),"Shift+[");
assert.equal(f.shortcutKey({key:"Control"}),"");
assert.equal(f.shortcutKey({key:"ł",ctrlKey:true,altKey:true,getModifierState:()=>true}),"");
assert.ok(f.matchShortcut({key:"c",ctrlKey:true},"copy"));
f.shortcutBindings.copy="F8";
assert.ok(!f.matchShortcut({key:"c",ctrlKey:true},"copy"));
assert.ok(f.matchShortcut({key:"F8"},"copy"));
f.shortcutBindings.copy="";
assert.ok(!f.matchShortcut({key:"F8"},"copy"));
assert.ok(f.matchShortcut({key:"s"},"select"));
assert.ok(!f.matchShortcut({key:"s"},"leaderMode"));
"""
    result=subprocess.run([node,"-e",script,str(STATIC/"map.js")],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr


def test_dispatcher_respects_remap_and_calibration_context():
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    script=r"""
const fs=require("node:fs"),assert=require("node:assert/strict");
const text=fs.readFileSync(process.argv[1],"utf8");
const catalog=text.slice(text.indexOf("  const shortcutCatalog="),text.indexOf("  const commands = ["));
// Anchor at the dispatcher body instead of requiring its first guard verbatim.
const dispatch=text.indexOf("    const attributeDialog=drawingAttributesOpen();");
assert.ok(dispatch>=0);
const start=text.lastIndexOf('  document.addEventListener("keydown",ev=>{',dispatch);
const end=text.indexOf("  const toolbar=",start);
assert.ok(start>=0&&end>start);
const calls=[];
let handler,parcelOpen=false;
const parcelPopup={id:"parcel-inventory-dialog",open:true};
const document={
 querySelector:selector=>parcelOpen&&selector.startsWith("dialog[open]")&&
   !selector.includes(":not(.parcel-inventory-dialog)")?parcelPopup:null,
 addEventListener:(name,fn)=>{handler=fn;}
};
const window={getSelection:()=>({toString:()=>""})};
const state={edit:{documentToken:"map"},meta:{},tool:"select",editBusy:false,detail:{},selectedVertex:null,
  mapClipboard:{token:"map"}};
const gcpView={open:false};
const fn=name=>()=>calls.push(name);
const $=id=>({open:false,disabled:false,click:fn(id),focus(){},select(){}});
const names=["copyMapSelection","pasteMapSelection","deleteSelectedVertex","deleteObjects","setTool","startEditLine",
"openCommands","chooseMap","openLayoutDialog","downloadMapCopy","historyStep","openHistoryDialog","openShortcutDialog",
"toggleFocus","fitToMap","openAdvancedSelection","pinActive","openFindDialog","openReplaceDialog","openBulkEditor",
"mergePolygons","startSplit","quickDuplicate","openLabelSettings","toggleLeaderMode","openLiterowanie","openCompartmentPanel",
"openTopologyPanel","openReconciliation","openValDialog","openExcelDialog","openCopyEditor","openUnderlayDialog",
"openRasterDialog","openCrsDialog","toggleLabels","toggleGrid","showAllLayers","toggleTheme","clearPanelSelections",
"clearAdvancedSelection","toggleInspectorEdit","toggleDrawMagnet","finishGeometryDrawing","resetTransientDrags","inform",
"leaveLeaderMode","requestDraw","finishExportAreaSelection"];
const ui=new Function("document","window","state","gcpView","$","drawingAttributesOpen","activeTrace","pendingSheet",
"selectedObjectIds","dialog",...names,catalog+text.slice(start,end)+";return shortcutBindings;")(
 document,window,state,gcpView,$,()=>null,null,null,()=>["f0"],{open:false},
 ...names.map(name=>name==="setTool"?tool=>{state.tool=tool;calls.push(tool);}:fn(name)));
function key(key,extra={}){
  const ev={key,target:{closest:()=>null,isContentEditable:false},preventDefault(){this.defaultPrevented=true;},
    stopPropagation(){},...extra};
  handler(ev);return ev;
}
key("c",{ctrlKey:true});assert.deepEqual(calls.splice(0),["copyMapSelection"]);
ui.copy="F8";key("c",{ctrlKey:true});assert.deepEqual(calls.splice(0),[]);
key("F8");assert.deepEqual(calls.splice(0),["copyMapSelection"]);
ui.paste="F9";key("v",{ctrlKey:true});assert.deepEqual(calls.splice(0),[]);
key("F9");assert.deepEqual(calls.splice(0),["pasteMapSelection"]);
key("s");assert.deepEqual(calls.splice(0),["select"]);
key("S",{shiftKey:true});assert.deepEqual(calls.splice(0),["toggleLeaderMode"]);
key("F8",{target:{closest:()=>({}),isContentEditable:false}});assert.deepEqual(calls.splice(0),[]);
gcpView.open=true;ui.deleteContext="F10";ui.deleteObjects="F11";ui.focus="";
key("F10");assert.deepEqual(calls.splice(0),["raster-gcp-delete-selected"]);
key("F11");key("Backspace");assert.deepEqual(calls.splice(0),[]);
gcpView.open=false;
key("F10");assert.deepEqual(calls.splice(0),["deleteObjects"]);
// A modeless registry does not block map shortcuts when the map has focus.
parcelOpen=true;
key("F8");assert.deepEqual(calls.splice(0),["copyMapSelection"]);
key("F10");assert.deepEqual(calls.splice(0),["deleteObjects"]);
// Focus within the registry must never dispatch a destructive map shortcut.
const insideParcel={closest:selector=>selector.includes("#parcel-inventory-dialog")?parcelPopup:null,
 isContentEditable:false};
key("F10",{target:insideParcel});assert.deepEqual(calls.splice(0),[]);
key("F8",{target:insideParcel});assert.deepEqual(calls.splice(0),[]);
parcelOpen=false;
state.editBusy=true;key("F10");assert.deepEqual(calls.splice(0),[]);
state.drag={};key("Escape");assert.deepEqual(calls.splice(0),["resetTransientDrags","inform"]);
assert.equal(state.editBusy,true);
"""
    result=subprocess.run([node,"-e",script,str(STATIC/"map.js")],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
