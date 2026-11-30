"""Crash recovery must protect committed revisions across every native tab."""
from pathlib import Path
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from conftest import MapBuilder
from geostudio.geomap import GeoMap
from geostudio.web_app import native_picker, documents
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.recovery import LocalRecoveryStore
from geostudio.web_app.server import create_app


def map_bytes():
    return MapBuilder().object("5310","DZ-1",{"A1":"old"},
                [(0,0),(0,10),(10,10),(10,0)]).build()


def change(workspace,value):
    status=workspace.editing_status()
    workspace.edit_fields("f0",{"A1":value},document_token=status["documentToken"],
                          revision=status["revision"])


@pytest.fixture
def local(tmp_path,monkeypatch):
    cfg=tmp_path/"cfg"/"preferences.json"
    monkeypatch.setattr(native_picker,"preference_file",lambda:cfg)
    pending=[]
    class Deferred:
        def __init__(self,delay,callback):
            self.callback=callback
            self.cancelled=False
        def start(self):
            pending.append(self)
        def cancel(self):
            self.cancelled=True
        def fire(self):
            if not self.cancelled:
                self.callback()
    monkeypatch.setattr(documents.threading,"Timer",Deferred)
    return cfg,LocalRecoveryStore(cfg.parent/"recovery"),pending


def test_native_close_flushes_all_tabs_even_same_source(local,tmp_path,monkeypatch):
    cfg,store,pending=local
    src=tmp_path/"mapa.MAP"
    src.write_bytes(map_bytes())
    monkeypatch.setattr(native_picker.NativeMapPicker,"_choose_path",lambda self:str(src))
    registry=documents.DocumentRegistry(recovery_enabled=True)
    ids=[registry.initial_id,registry.create()]
    bridge=documents.DocumentNativeBridge(registry)
    for key,value in zip(ids,["one","two"]):
        bridge.document_call(key,"open_map",[])
        change(registry.get(key).workspace,value)
        registry.get(key).queue_recovery()
    assert not store.entries()
    assert bridge._allow_window_close()
    assert not registry.begin_operation()
    assert src.read_bytes()==map_bytes()
    records=store.entries()
    assert len(records)==2
    assert {GeoMap(store.load_key(r["key"])[1]).by_id["DZ-1"].fields["A1"]
            for r in records}=={"one","two"}
    # A new process can recover a chosen copy without selecting the source.
    recovered=documents.DocumentRegistry(recovery_enabled=True)
    ui=documents.DocumentNativeBridge(recovered)
    record=ui.list_recoveries()[0]
    restored=ui.document_call(recovered.initial_id,"restore_saved_session",
                             [record["key"],record["generation"]])
    assert restored["restored"] and restored["metadata"]["dirty"]
    session=recovered.get(recovered.initial_id)
    assert session.native._source_path is None
    assert len(ui.list_recoveries())==1
    assert src.read_bytes()==map_bytes()
    with pytest.raises(ValueError):
        session.native.save_over_source()
    target=tmp_path/"recovered.MAP"
    monkeypatch.setattr(native_picker,"_ask_save_as",lambda *a:str(target))
    assert not session.native.save_map().get("cancelled")
    assert len(store.entries())==1
    assert src.read_bytes()==map_bytes()


def test_upload_edit_checkpoints_without_javascript_and_close_is_immediate(local):
    cfg,store,pending=local
    app=create_app(multi_document=True,recovery_enabled=True)
    registry=app.state.documents
    key=registry.initial_id
    headers={"X-GeoStudio-Token":app.state.api_token,"X-GeoStudio-Document":key,
             "X-Map-Name":"upload.MAP"}
    with TestClient(app) as client:
        meta=client.post("/api/map",headers=headers,content=map_bytes()).json()
        def edit(meta,value):
            result=client.patch("/api/object/f0/fields",headers=headers,
                     json={"documentToken":meta["documentToken"],"revision":meta["revision"],
                           "changes":{"A1":value}})
            assert result.status_code==200,result.text
            return result.json()
        first=edit(meta,"first")
        assert len(pending)==1
        pending[0].fire()
        records=store.entries()
        assert len(records)==1 and records[0]["revision"]==first["revision"]
        second=edit(first,"second")
        assert client.delete("/api/documents/"+key,headers=headers,
                             params={"discard":"true"}).status_code==200
        records=store.entries()
        assert len(records)==1 and records[0]["revision"]==second["revision"]
        assert GeoMap(store.load_key(records[0]["key"])[1]).by_id["DZ-1"].fields["A1"]=="second"
        assert registry.ids()==[]


def test_failed_final_checkpoint_keeps_window_open(local,monkeypatch):
    registry=documents.DocumentRegistry(recovery_enabled=True)
    session=registry.get(registry.initial_id)
    session.native._open_uploaded(map_bytes(),"upload.MAP")
    change(session.workspace,"keep")
    messages=[]
    bridge=documents.DocumentNativeBridge(registry,close_notice=messages.append)
    original=LocalRecoveryStore.save_key
    def fail(*a,**kw):
        raise OSError("disk full")
    monkeypatch.setattr(LocalRecoveryStore,"save_key",fail)
    assert not bridge._allow_window_close()
    assert messages and "disk full" in messages[0]
    assert registry.begin_operation()
    registry.end_operation()
    assert session.workspace.editing_status()["dirty"]
    monkeypatch.setattr(LocalRecoveryStore,"save_key",original)
    assert bridge._allow_window_close()


def test_recovery_catalog_detects_damage_and_preserves_original(local):
    cfg,store,pending=local
    workspace=PreviewWorkspace()
    picker=native_picker.NativeMapPicker(workspace,settings=cfg)
    picker._open_uploaded(map_bytes(),"upload.MAP")
    change(workspace,"changed")
    picker.save_recovery()
    record=store.entries()[0]
    (store.directory/record["generation"]).write_bytes(b"corrupt")
    assert not store.entries()
    # Final checkpoint must repair the damaged cached copy, not trust an
    # earlier success result.
    picker._flush_recovery()
    assert len(store.entries())==1
    assert GeoMap(store.load_key(record["key"])[1]).by_id["DZ-1"].fields["A1"]=="changed"


def test_delete_selected_gcp_preserves_other_pairs():
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    result=subprocess.run([node,str(Path(__file__).with_name("test_web_gcp_remove_selected.cjs"))],
                          capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr


def test_recovery_helpers_stay_private_and_restore_requires_access(local):
    registry=documents.DocumentRegistry(recovery_enabled=True)
    key=registry.initial_id
    bridge=documents.DocumentNativeBridge(registry)
    for operation in ("flush_recovery","open_uploaded","_flush_recovery",
                      "_open_uploaded","_restore_saved_session"):
        with pytest.raises(ValueError):
            bridge.document_call(key,operation,[])

    class Denied:
        def allows_native(self,operation):
            return False

    restricted=documents.DocumentNativeBridge(registry,access_gate=Denied())
    with pytest.raises(PermissionError):
        restricted.list_recoveries()
    with pytest.raises(PermissionError):
        restricted.document_call(key,"restore_saved_session",["0"*24,"invalid"])


def test_recovery_button_shares_tab_toolbar_style():
    root = Path(__file__).resolve().parents[1] / "geostudio/web_app/static"
    html = (root / "tabs.html").read_text(encoding="utf-8")
    css = (root / "tabs.css").read_text(encoding="utf-8")
    assert 'id="recover-maps"' in html and 'id="compare-maps"' in html
    shared = css.split("#compare-maps,#recover-maps{", 1)[1].split("}", 1)[0]
    for rule in ("padding:5px 9px", "border:1px solid var(--edge)",
                 "border-radius:7px", "background:var(--card)",
                 "color:var(--accent)", "font-size:12px", "white-space:nowrap"):
        assert rule in shared
    assert "#compare-maps:hover:not(:disabled),#recover-maps:hover:not(:disabled){background:var(--active)}" in css
    assert "[hidden]{display:none!important}" in css


def _dismissal(record):
    return {field:record[field] for field in ("key","generation")}


def test_skip_displayed_recoveries_persists_without_removing_backups(local,tmp_path,monkeypatch):
    cfg,store,pending=local
    src=tmp_path/"mapa.MAP"
    src.write_bytes(map_bytes())
    monkeypatch.setattr(native_picker.NativeMapPicker,"_choose_path",lambda self:str(src))
    registry=documents.DocumentRegistry(recovery_enabled=True)
    ids=[registry.initial_id,registry.create()]
    bridge=documents.DocumentNativeBridge(registry)
    for key,value in zip(ids,["one","two"]):
        bridge.document_call(key,"open_map",[])
        change(registry.get(key).workspace,value)
    assert bridge._allow_window_close()
    fresh=documents.DocumentNativeBridge(documents.DocumentRegistry(recovery_enabled=True))
    offered=fresh.list_recoveries(True)
    assert len(offered)==2
    before={r["key"]:store.load_key(r["key"]) for r in offered}
    assert fresh.skip_recoveries([_dismissal(r) for r in offered])=={"skipped":2,"changed":0}
    assert LocalRecoveryStore(store.directory).entries(include_skipped=False)==[]
    restarted=documents.DocumentRegistry(recovery_enabled=True)
    ui=documents.DocumentNativeBridge(restarted)
    assert ui.list_recoveries(True)==[]
    manual=ui.list_recoveries()
    assert len(manual)==2 and all(r["skipped"] for r in manual)
    assert all(store.load_key(r["key"])==before[r["key"]] for r in manual)
    # Opening the original MAP must not bypass the dismissal.
    opened=ui.document_call(restarted.initial_id,"open_map",[])
    assert "recoveryAvailable" not in opened["metadata"]
    assert src.read_bytes()==map_bytes()
    # New edits to the source create a separate, unskipped journal.
    session=restarted.get(restarted.initial_id)
    change(session.workspace,"new unsaved work")
    assert ui._allow_window_close()
    next_start=documents.DocumentNativeBridge(documents.DocumentRegistry(recovery_enabled=True))
    offered=next_start.list_recoveries(True)
    assert len(offered)==1 and not offered[0]["skipped"]
    assert GeoMap(store.load_key(offered[0]["key"])[1]).by_id["DZ-1"].fields["A1"]=="new unsaved work"
    assert len(next_start.list_recoveries())==3


def test_recovered_skipped_copy_is_offered_again_only_after_new_edits(local):
    cfg,store,pending=local
    first=documents.DocumentRegistry(recovery_enabled=True)
    session=first.get(first.initial_id)
    session.native._open_uploaded(map_bytes(),"upload.MAP")
    change(session.workspace,"before skip")
    assert documents.DocumentNativeBridge(first)._allow_window_close()
    old=store.entries()[0]
    store.skip_entries([_dismissal(old)])
    # Manual restoration alone does not rewrite a skipped generation.
    second=documents.DocumentRegistry(recovery_enabled=True)
    ui=documents.DocumentNativeBridge(second)
    ui.document_call(second.initial_id,"restore_saved_session",[old["key"],old["generation"]])
    assert ui._allow_window_close()
    assert store.entries(include_skipped=False)==[]
    assert store.entries()[0]["generation"]==old["generation"]
    third=documents.DocumentRegistry(recovery_enabled=True)
    ui=documents.DocumentNativeBridge(third)
    ui.document_call(third.initial_id,"restore_saved_session",[old["key"],old["generation"]])
    change(third.get(third.initial_id).workspace,"after skip")
    assert ui._allow_window_close()
    new=store.entries(include_skipped=False)[0]
    assert new["key"]==old["key"] and new["generation"]!=old["generation"]
    assert store.skip_entries([_dismissal(old)])=={"skipped":0,"changed":1}
    assert store.entries(include_skipped=False)==[new]
    assert GeoMap(store.load_key(new["key"])[1]).by_id["DZ-1"].fields["A1"]=="after skip"
    assert not store._skip_marker(old["generation"]).exists()


def test_skip_does_not_hide_unlisted_or_invalid_generations(local):
    from hashlib import sha256
    cfg,store,pending=local
    source=sha256(map_bytes()).hexdigest()
    a,b="a"*24,"b"*24
    for key in (a,b):
        store.save_key(key,source,map_bytes(),b"{}",1,name="upload.MAP")
    records={r["key"]:r for r in store.entries()}
    with pytest.raises(ValueError):
        store.skip_entries([_dismissal(records[a]),{"key":b,"generation":"../bad.MAP"}])
    assert len(store.entries(include_skipped=False))==2
    with pytest.raises(ValueError):
        store.skip_entries([{"key":a,"generation":records[b]["generation"]}])
    store.skip_entries([_dismissal(records[a])])
    assert [r["key"] for r in store.entries(include_skipped=False)]==[b]
    # Marker files do not change journal validation or physical bytes.
    assert store.load_key(a)[1]==map_bytes()
    assert store.discard_key(a,generation=records[a]["generation"])
    assert not store._skip_marker(records[a]["generation"]).exists()


def test_skip_recovery_requires_access_and_local_recovery(local):
    registry=documents.DocumentRegistry(recovery_enabled=True)
    class Denied:
        def allows_native(self,operation):
            return False
    ui=documents.DocumentNativeBridge(registry,access_gate=Denied())
    with pytest.raises(PermissionError):
        ui.skip_recoveries([])
    with pytest.raises(ValueError):
        documents.DocumentNativeBridge(documents.DocumentRegistry()).skip_recoveries([])


def test_recovery_skip_ui_persists_displayed_list_before_closing():
    node=shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    root=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(root/"tabs.html").read_text("utf-8")
    assert 'id="recovery-later" class="update-later">Pomiń</button>' in html
    script=r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const code=fs.readFileSync(process.argv[1],"utf8");
assert.ok(code.includes("const available=await refreshRecovery(true)"));
const section=code.slice(code.indexOf('  const recoveryDialog=$("recovery-dialog");'),
  code.indexOf("  async function initVersionBadge()"));
const listeners={},options=[];
const elements={
  "recovery-dialog":{open:true,close(){this.open=false;},addEventListener(k,f){listeners[k]=f;}},
  "recover-maps":{},"recovery-list":{replaceChildren(){options.length=0;},append(o){options.push(o);}},
  "recovery-restore":{},"recovery-later":{},"recovery-status":{}
};
for(const el of Object.values(elements))if(!el.addEventListener)el.addEventListener=()=>{};
const records=[{key:"one",generation:"first",name:"MAP 1",savedAt:"2026-01-01",revision:1},
  {key:"two",generation:"second",name:"MAP 2",savedAt:"2026-01-02",revision:2}];
const calls=[];
let finish,fail=false;
const bridge={async list_recoveries(automatic){calls.push(automatic);return records;},
  skip_recoveries(entries){calls.push(entries);return new Promise((resolve,reject)=>{
    finish=()=>fail?reject(Error("disk full")):resolve({skipped:2,changed:0});});}};
const api=new Function("$","waitForBridge","document","accessActive",section+
  "\nreturn {refreshRecovery,skipRecovery};")(
  k=>elements[k],async()=>bridge,{createElement(){return {};}},true);
(async()=>{
  assert.equal(await api.refreshRecovery(true),true);
  assert.equal(calls[0],true);
  let skipping=api.skipRecovery();await Promise.resolve();
  assert.equal(elements["recovery-dialog"].open,true);
  assert.equal(elements["recovery-restore"].disabled,true);
  assert.deepEqual(calls[1],[{key:"one",generation:"first"},{key:"two",generation:"second"}]);
  finish();await skipping;
  assert.equal(elements["recovery-dialog"].open,false);
  await api.refreshRecovery();
  assert.equal(calls[2],false);
  elements["recovery-dialog"].open=true;fail=true;
  skipping=api.skipRecovery();await Promise.resolve();finish();await skipping;
  assert.equal(elements["recovery-dialog"].open,true);
  assert.match(elements["recovery-status"].textContent,/disk full/);
  assert.equal(elements["recovery-later"].disabled,false);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    result=subprocess.run([node,"-e",script,str(root/"tabs.js")],
                          capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr
