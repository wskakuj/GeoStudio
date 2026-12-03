"use strict";
const assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm");
const source=fs.readFileSync("geostudio/web_app/static/map.js","utf8");
const start=source.indexOf("  // Object-local quick actions.");
const end=source.indexOf('  canvas.addEventListener("pointerdown", ev=>{',start);
assert.ok(start>=0&&end>start);
function element(tag){
  return {tag,children:[],style:{},offsetWidth:280,offsetHeight:210,disabled:false,
    append(...items){this.children.push(...items);},
    remove(){this.removed=true;},setAttribute(){},focus(){},select(){},
    contains(target){return this===target||this.children.some(child=>child.contains(target));},
    querySelector(selector){return this.children.find(child=>child.className===selector.slice(1));}};
}
function testUI(){
  const calls=[],notices=[],handlers={};
  const context={console,calls,notices,handlers,document:{body:element("body"),
    createElement:element,addEventListener(name,fn){handlers[name]=fn;}},
    window:{innerWidth:640,innerHeight:480,confirm:()=>true,addEventListener(name,fn){handlers[name]=fn;}}};
  vm.createContext(context);
  const init=
  'let quickPopup=null,quickSession=null,quickEpoch=0,activeTrace=null,labelMovesInFlight=0,'+
  'pendingSheet=null,sheetRotate=null,sheetDrag=null;const pendingLabelMoves=new Map(),gcpView={open:false};'+
  'const state={meta:{},edit:{documentToken:"doc",revision:5},tool:"select",active:null,pinned:new Set(["old"]),'+
  'features:[{id:"f0",geometry:[[]],bbox:[0,0,10,10]},{id:"f1",geometry:[[]],bbox:[0,0,10,10]}]};'+
  'const canvas={focus(){}},drawingAttributesOpen=()=>false,shortcutModalOpen=()=>false,isVisible=()=>true,groupMembersOf=()=>null;'+
  'const editRequestBody=()=>({...state.edit}),notifyHost=()=>{},inform=(s)=>notices.push(s),requestDraw=()=>{},scheduleViewport=()=>{};'+
  'let fail=false,selectionDelay=null;async function selectFeature(fid){state.active=fid;if(selectionDelay)await selectionDelay;'+
  'state.detail={id:fid,code:fid==="f0"?"5310":"5214",layer:"Test",closed:fid==="f0",lineNodeEditable:fid==="f1",'+
  'editableFields:fid==="f0"?["A1","A2","A3"]:["A1"],fields:{A1:"12",A2:"",A3:"x"}};}'+
  'async function api(url,opts){calls.push([url,JSON.parse(opts.body)]);if(fail)throw Error("Błąd");return {documentToken:"doc",revision:6};}'+
  'function updateEditState(s){state.edit=s;} async function refreshEditedDocument(fid){calls.push(["refresh",fid]);}'+
  'const toggleInspectorEdit=()=>{},setTool=t=>{state.tool=t;},openMoveEditor=()=>{},clearAdvancedSelection=()=>{},deleteObjects=()=>{};'+
  'const runAutoLabelLayout=(scope,ids)=>calls.push([scope,ids]);'+
  'const selectedObjectIds=()=>[...new Set([...state.pinned,...(state.active?[state.active]:[])])].sort();'+
  'const openBulkEditor=(field,ids)=>calls.push(["bulk",field,ids]),openReplaceDialog=(field,ids)=>calls.push(["replace",field,ids]);';
  vm.runInContext(init+source.slice(start,end)+
    ';Object.assign(globalThis,{openObjectPopup,quickContextCurrent,quickEditableFields,quickChanges,quickPickObject,state,'+
    'getPopup:()=>quickPopup,getSession:()=>quickSession,setFail:v=>fail=v,setDelay:v=>selectionDelay=v,closeQuickPopup});',context);
  return context;
}
const plain=x=>JSON.parse(JSON.stringify(x));
(async()=>{
  const ui=testUI();
  assert.deepEqual(plain(ui.quickEditableFields({editableFields:["A1","A3"]})),["A1"]);
  await ui.openObjectPopup("f0",{x:638,y:475},true);
  assert.equal(ui.state.active,"f0");
  assert.equal(ui.state.pinned.size,0);
  let popup=ui.getPopup(),form=popup.children[1],inputs=form.children.slice(0,2).map(row=>row.children[1]);
  assert.equal(popup.style.left,"352px");assert.equal(popup.style.top,"262px");
  assert.equal(inputs[0].value,"12");assert.equal(inputs[1].value,"");
  inputs[0].value="72a";inputs[1].value="Ol";
  ui.setFail(true);
  await form.onsubmit({preventDefault(){}});
  assert.equal(ui.getPopup(),popup);assert.equal(inputs[0].disabled,false);
  assert.match(form.children[2].textContent,/Nie zapisano/);
  ui.setFail(false);
  await form.onsubmit({preventDefault(){}});
  assert.deepEqual(plain(ui.calls[1]),["/api/object/f0/fields",{documentToken:"doc",revision:5,changes:{A1:"72a",A2:"Ol"}}]);
  assert.equal(ui.getPopup(),null);assert.equal(ui.state.edit.revision,6);assert.equal(ui.state.editBusy,false);
  await ui.openObjectPopup("f1",{x:20,y:20});
  const names=ui.getPopup().children.slice(1).map(x=>x.textContent);
  assert.ok(names.includes("Edytuj węzły"));assert.ok(!names.includes("Ułóż A1/A2 tego wydzielenia"));
  ui.closeQuickPopup();
  await ui.openObjectPopup("f0",{x:20,y:20});
  const arrange=ui.getPopup().children.find(x=>x.textContent==="Ułóż A1/A2 tego wydzielenia");
  arrange.onclick();
  assert.deepEqual(plain(ui.calls.at(-1)),["selected",["f0"]]);
  await ui.openObjectPopup("f0",{x:20,y:20},true);
  const staleForm=ui.getPopup().children[1],count=ui.calls.length;
  staleForm.children[0].children[1].value="BAD";
  ui.state.edit={documentToken:"other",revision:1};
  await staleForm.onsubmit({preventDefault(){}});
  assert.equal(ui.calls.length,count,"stale form must never edit a reused fID");
  ui.closeQuickPopup();
  ui.state.edit={documentToken:"doc",revision:7};
  ui.state.active="f0";ui.state.pinned=new Set(["f0","f1"]);
  assert.equal(ui.quickPickObject(["f9","f1"]), "f1");
  assert.equal(ui.quickPickObject([],true), "f0");
  await ui.openObjectPopup("f1",{x:20,y:20});
  assert.deepEqual([...ui.state.pinned],["f0","f1"],"PPM on pinned member preserves group");
  assert.equal(ui.state.active,"f0");
  assert.equal(ui.getPopup().children[0].children[0].children[0].textContent,"Zaznaczone obiekty · 2");
  const button=ui.getPopup().children.find(x=>x.textContent==="Ustaw A1 wszystkim…");
  button.onclick();
  assert.deepEqual(plain(ui.calls.at(-1)),["bulk","A1",["f0","f1"]]);
  await ui.openObjectPopup("f0",{x:20,y:20});
  ui.getPopup().children.find(x=>x.textContent==="Zamień fragment A2…").onclick();
  assert.deepEqual(plain(ui.calls.at(-1)),["replace","A2",["f0","f1"]]);
  await ui.openObjectPopup("f0",{x:20,y:20});
  const old=ui.getPopup().children.find(x=>x.textContent==="Ustaw A2 wszystkim…"),before=ui.calls.length;
  ui.state.pinned.delete("f1");old.onclick();
  assert.equal(ui.calls.length,before,"stale group cannot act on changed selection");
  assert.equal(ui.getPopup(),null);
  ui.state.pinned=new Set(["f0","f1"]);ui.state.active="f0";
  await ui.openObjectPopup("f1",{x:20,y:20},true);
  assert.equal(ui.state.pinned.size,0,"Alt+LPM remains single-object edit");
  ui.closeQuickPopup();
  ui.state.tool="nodes";
  await ui.openObjectPopup("f0",{x:20,y:20});
  assert.equal(ui.getPopup(),null);
  assert.match(source,/if\(d\.contextFid\)\{/);
  assert.match(source,/if\(d\.moved&&moving\)commitLabelDrag\(moving\)/);
  assert.match(source,/if\(state\.tool==="nodes"&&\(ev\.button===2\|\|ev\.button===1\)\)/);
  console.log("Quick map actions: OK");
})().catch(error=>{console.error(error);process.exitCode=1;});
