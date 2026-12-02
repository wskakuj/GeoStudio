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
