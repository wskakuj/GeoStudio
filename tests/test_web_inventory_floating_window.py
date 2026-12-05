"""Modeless parcel inventory and per-map workbook status."""
from pathlib import Path
import shutil
import subprocess

import pytest

STATIC = Path(__file__).resolve().parents[1] / "geostudio/web_app/static"


def test_inventory_controls_and_compact_window_markup():
    html = (STATIC / "index.html").read_text("utf-8")
    css = (STATIC / "styles.css").read_text("utf-8")
    js = (STATIC / "map.js").read_text("utf-8")
    assert html.index('id="btn-export"') < html.index('id="btn-inventory"') < html.index('id="btn-open"')
    assert html.index('id="document-title"') < html.index('id="header-inventory"') < html.index('class="header-actions"')
    assert 'id="header-inventory" class="header-inventory" hidden' in html
    start = html.index('id="parcel-inventory-dialog"')
    popup = html[start:html.index("</dialog>", start)]
    assert 'class="floating-dialog-handle"' in popup
    assert 'id="popup-inventory-import"' in popup
    assert 'id="popup-inventory-query-status"' in popup
    assert 'floatingWindows.inventory=GeoStudioFloatingDialog.attach($("parcel-inventory-dialog"))' in js
    assert 'floatingWindows.inventory.show()' in js
    assert 'link("btn-inventory",chooseParcelInventory)' in js
    assert '#parcel-inventory-dialog[open] {display:flex' in css
    assert 'width:min(346px,calc(100vw - 16px))' in css
    assert 'dialog[open]:not(.parcel-inventory-dialog)' in js
    assert 'dialog[open]:not(.raster-visual-dialog):not(.parcel-inventory-dialog)' in js
    start = js.index("  function showParcelInventoryPopup(fid)")
    assert "showModal()" not in js[start:js.index("  function chooseParcelInventory(", start)]


def test_inventory_header_and_modeless_parcel_refresh_are_revision_bound():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    script = r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const text=fs.readFileSync("map.js","utf8");
const part=(a,b)=>{const start=text.indexOf(a);assert.ok(start>=0,a);const end=text.indexOf(b,start);assert.ok(end>start,b);return text.slice(start,end);};
const nodes=new Map();
function makeNode(){return {hidden:false,open:false,textContent:"",children:[],
 append(...args){this.children.push(...args);},replaceChildren(){this.children=[];}};}
const $=id=>{if(!nodes.has(id))nodes.set(id,makeNode());return nodes.get(id);};
const state={inventoryName:"",inventoryCount:0,editBusy:false,meta:{name:"Test.MAP"},
 edit:{documentToken:"map-a",revision:7},detail:{code:"5216",id:"f1"}};
const pending=[];
const api=path=>new Promise(resolve=>pending.push({path,resolve}));
const document={createElement:makeNode,querySelector(selector){
  assert.match(selector,/:not\(\.parcel-inventory-dialog\)/);return null;
}};
let shows=0;
const floatingWindows={inventory:{show(){shows++;$("parcel-inventory-dialog").open=true;}}};
const ui=new Function("$","state","document","display","settlementAreaText","editRequestBody","api","floatingWindows","notifyHost",
 part("  function renderInventoryHeader(){","  function reconSourceUI(){")+
 part("  const registryHa=","  async function refreshInspectorInventory(){")+
 part("  let popupInventoryFid=","  function chooseParcelInventory(")+
 "return {renderInventoryHeader,renderInspectorInventory,showParcelInventoryPopup,refreshParcelInventoryPopup};")(
 $,state,document,String,n=>(n/10000).toFixed(4)+" ha",()=>({...state.edit}),api,floatingWindows,()=>{});
ui.renderInventoryHeader();
assert.equal($("header-inventory").hidden,true);
assert.equal($("inspector-inventory-load").hidden,false);
state.inventoryName="Rejestr.xlsx";state.inventoryCount=15;
ui.renderInventoryHeader();
assert.equal($("header-inventory").hidden,false);
assert.equal($("header-inventory-name").textContent,"Rejestr.xlsx");
assert.equal($("inspector-inventory-load").hidden,true);
assert.equal($("popup-inventory-import").hidden,true);
const data=(id,number)=>({id,number,documentToken:"map-a",revision:7,
 inventoryName:"Rejestr.xlsx",inventoryCount:15,source:"Excel",fieldM2:1000,lsM2:200,
 owners:[{name:"Właściciel "+number,address:"Adres",share:"1/1"}],holders:[],uses:[{code:"Ls",areaM2:200}]});
(async()=>{
 ui.showParcelInventoryPopup("f1");
 assert.equal(shows,1);
 state.detail={code:"5216",id:"f2"};
 ui.showParcelInventoryPopup("f2");
 assert.equal(shows,2);
 assert.match(pending[1].path,/parcel\/f2\?/);
 pending[1].resolve(data("f2","22"));await Promise.resolve();
 assert.equal($("parcel-inventory-title").textContent,"Ewidencja działki 22");
 assert.equal($("popup-inventory-content").hidden,false);
 assert.equal($("popup-inventory-import").hidden,true);
 pending[0].resolve(data("f1","11"));await Promise.resolve();
 assert.equal($("parcel-inventory-title").textContent,"Ewidencja działki 22");
 const stale=ui.refreshParcelInventoryPopup("f2");
 state.edit={documentToken:"map-b",revision:1};state.inventoryName="";state.inventoryCount=0;
 ui.renderInventoryHeader();
 assert.equal($("header-inventory").hidden,true);
 assert.equal($("header-inventory-name").textContent,"");
 assert.equal($("inspector-inventory-load").hidden,false);
 assert.equal($("popup-inventory-import").hidden,false);
 pending[2].resolve(data("f2","99"));await stale;
 assert.equal($("popup-inventory-content").hidden,true);
 ui.renderInspectorInventory({inventoryCount:0,number:"22",owners:[],uses:[]},"popup");
 assert.equal($("popup-inventory-import").hidden,false);
 ui.renderInspectorInventory(data("f2","22"));
 assert.equal($("inspector-inventory-load").hidden,true);
 assert.equal($("inspector-inventory-clear").hidden,false);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    result = subprocess.run([node, "-e", script], cwd=STATIC, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
