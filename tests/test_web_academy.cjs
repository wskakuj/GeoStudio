const test=require("node:test");
const assert=require("node:assert/strict");
const {lessons,makeSession,advance,safeProgress,saveProgress}=require("../geostudio/web_app/static/academy.js");
const snap=(extra={})=>({token:"training",tool:"select",code:null,selected:0,pinned:0,drawCount:0,group5310:false,...extra});
test("navigation requires zoom followed by fit",()=>{
  let s=makeSession("navigation",snap());
  s=advance(s,snap(),"fit");assert.equal(s.index,0);
  s=advance(s,snap(),"zoom");assert.equal(s.index,1);
  s=advance(s,snap(),"fit");assert.equal(s.complete,true);
});
test("selection requires 5310 and a pinned group and its actual context menu",()=>{
  let s=makeSession("selection",snap());
  s=advance(s,snap({code:"5214",selected:1}));assert.equal(s.index,0);
  s=advance(s,snap({code:"5310",selected:1}));assert.equal(s.index,1);
  s=advance(s,snap({code:"5214",selected:2,pinned:1,group5310:false}));assert.equal(s.index,1);
  s=advance(s,snap({code:"5310",selected:2,pinned:1,group5310:true}));assert.equal(s.index,2);
  s=advance(s,snap({code:"5310",selected:1,pinned:1}),"groupMenu");assert.equal(s.complete,false);
  s=advance(s,snap({code:"5310",selected:2,pinned:1,group5310:true}),"groupMenu");assert.equal(s.complete,true);
});
test("drawing accepts only a successfully created polygon with code 5310",()=>{
  let s=makeSession("drawing",snap());
  s=advance(s,snap({tool:"draw"}));assert.equal(s.index,1);
  s=advance(s,snap({tool:"draw",drawCount:2}));assert.equal(s.index,1);
  s=advance(s,snap({tool:"draw",drawCount:3}));assert.equal(s.index,2);
  s=advance(s,snap({tool:"draw"}),"created","5216");assert.equal(s.complete,false);
  s=advance(s,snap({tool:"draw"}),"created","5310");assert.equal(s.complete,true);
});
test("fast successful drawing can complete before the polling interval",()=>{
  const s=advance(makeSession("drawing",snap()),snap({tool:"draw"}),"created","5310");
  assert.equal(s.complete,true);
});
test("events from a different map never progress a lesson",()=>{
  const s=makeSession("navigation",snap());
  assert.equal(advance(s,snap({token:"other"}),"zoom"),s);
  assert.equal(makeSession("missing",snap()),null);
  assert.equal(makeSession("drawing",snap({token:undefined})),null);
});
test("progress survives multiple lesson sessions and malformed storage",()=>{
  let raw='{"broken":true}';
  const storage={getItem:()=>raw,setItem:(_,v)=>{raw=v;}};
  assert.equal(safeProgress(storage).size,0);
  saveProgress(storage,"navigation");saveProgress(storage,"drawing");saveProgress(storage,"unknown");
  assert.deepEqual([...safeProgress(storage)],["navigation","drawing"]);
  assert.equal(lessons.length,3);
  assert.equal(safeProgress({getItem(){throw Error("denied")}}).size,0);
});
