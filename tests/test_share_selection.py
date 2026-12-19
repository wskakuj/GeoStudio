from pathlib import Path
import shutil
import subprocess
import pytest


def test_share_hit_detection():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js unavailable")
    path = Path(__file__).resolve().parents[1] / "geostudio/web_app/static/share/viewer.js"
    script = r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const code=fs.readFileSync(process.argv[1],"utf8");
const part=code.slice(code.indexOf("function hitTest("),code.indexOf("function inspect("));
const polygon=(size,code,layer)=>({code,layer,closed:true,areaM2:size*size,geometry:[[[0,0],[size,0],[size,size],[0,size]]]});
const features=[
 polygon(100,"5216","Działki"),polygon(40,"5310","Wydzielenie"),
 {code:"5214",layer:"Linia obrębu",closed:false,geometry:[[[60,20],[60,180]]]},
 polygon(12,"5230","Użytki Leśne"),polygon(18,"5220","Użytki"),
 {code:"6900",layer:"Numery oddziałów",closed:false,caption:{text:"8",anchor:[140,150]},geometry:[[[140,150]]]},
 {...polygon(180,"5310","Wydzielenie"),closed:false}
];
const visible=new Set(features.map(f=>f.layer));
const hit=new Function("features","visible","point",part+";return hitTest;")(features,visible,p=>p);
assert.equal(hit(12,12),1); // Smaller 5310, not overlying land use.
assert.equal(hit(80,80),0);
assert.equal(hit(62,50),0); // 5214 line does not intercept the parcel.
assert.equal(hit(60,150),null);
assert.equal(hit(140,150),null);
assert.equal(hit(175,175),null); // Open 5310 is not a polygon.
visible.delete("Wydzielenie");
assert.equal(hit(12,12),0);
visible.delete("Działki");
assert.equal(hit(12,12),null);
"""
    result = subprocess.run([node, "-e", script, str(path)], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def test_viewer_layers_match_editor_and_filter_by_name():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js unavailable")
    path = Path(__file__).resolve().parents[1] / "geostudio/web_app/static/share/viewer.js"
    script = r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const code=fs.readFileSync(process.argv[1],"utf8");
const logic=code.slice(code.indexOf("const layerCatalog="),code.indexOf("function resize("));
const render=code.slice(code.indexOf("function renderLayers("),code.indexOf("function hitTest("));
class Node {
 constructor(){this.children=[];this.style={};this.handlers={};}
 append(...nodes){this.children.push(...nodes);}
 replaceChildren(){this.children=[];}
 setAttribute(){}
 addEventListener(type,fn){this.handlers[type]=fn;}
}
const list=new Node(), selection=new Set([0,2]), calls=[];
const doc={createElement:()=>new Node()};
const featuresRaw=[
 {code:"5220",fields:{A2:" lS VI a "}},
 {code:"5230",fields:{A1:"Ls",A2:"inne"}},
 {code:"5230",fields:{A1:"Ps",A2:"PsIV"}},
 {code:"5220",fields:{}},{code:"5216"},{code:"5214"},{code:"5310"},{code:"6900"}
].map(f=>({...f,geometry:[]}));
const ctx=new Function("$","document","selection","inspect","raw",logic+render+`
 const features=validate({format:"geostudio-share-v1",bounds:[0,0,1,1],features:raw});
 const visible=new Set(features.map(f=>f.layer));
 const fmt=String;
 return {renderLayers,visible,validate,features};
`)(()=>list,doc,selection,(...args)=>calls.push(args),featuresRaw);
ctx.renderLayers();
const names=()=>list.children.map(x=>x.children.slice(2).map(y=>y.textContent));
assert.deepEqual(names(), [
 ["Działki","1"],["Linia obrębu","1"],["Numery oddziałów","1"],
 ["Użytki","2"],["Użytki Leśne","2"],["Wydzielenie","1"]
]);
const forestCheck=list.children[4].children[0];
assert(forestCheck.checked);
forestCheck.checked=false;forestCheck.handlers.change();
assert(!ctx.visible.has("Użytki Leśne"));
assert(ctx.visible.has("Użytki"));
assert.deepEqual([...selection],[2]);
assert.deepEqual(calls,[[2,true]]);
ctx.renderLayers();
assert(!list.children[4].children[0].checked);
assert(list.children[3].children[0].checked);
assert(ctx.features.every((feature,i)=>feature.code===featuresRaw[i].code));
for(const invalid of ["__proto__",5216])assert.throws(()=>ctx.validate({
 format:"geostudio-share-v1",bounds:[0,0,1,1],features:[{code:invalid,geometry:[]}]
}));
"""
    result = subprocess.run([node, "-e", script, str(path)], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def test_viewer_compartment_caption_replaces_native_baseline():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js unavailable")
    path = Path(__file__).resolve().parents[1] / "geostudio/web_app/static/share/viewer.js"
    script = r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const code=fs.readFileSync(process.argv[1],"utf8");
const logic=code.slice(code.indexOf("function compartmentCaption("),code.indexOf("function validate("));
const drawing=code.slice(code.indexOf("function path("),code.indexOf("function renderLayers("));
const picking=code.slice(code.indexOf("function hitTest("),code.indexOf("function locationNote("));
const events=[];
const ctx=new Proxy({}, {get(o,key) {return o[key]??((...args)=>{
 events.push([key,...args]);if(key==="measureText")return {width:24};
});},set(o,key,value){o[key]=value;events.push(["set",key,value]);return true;}});
const visible=new Set(["Numery oddziałów","Linia obrębu"]),selection=new Set([0]);
const search={value:""};
const app=new Function("ctx","visible","selection","$",logic+drawing+picking+`
 let scale=1;const fitScale=1,point=p=>p.map(x=>x*scale),canvas={width:200,clientWidth:200,clientHeight:100};
 const focusPin=null,pins=[],drawOrthophoto=()=>false;
 const raw=[
  {code:"6900",fields:{TX:" 17a "},geometry:[[[10,20],[70,20]]],layer:"Numery oddziałów"},
  {code:"6900",fields:{},geometry:[[[15,60],[75,60]]],layer:"Numery oddziałów"},
  {code:"5214",fields:{},geometry:[[[30,80],[90,80]]],layer:"Linia obrębu"}
 ];
 const features=raw.map(f=>({...f,closed:false,areaM2:null,style:{stroke:"#000000",strokeWidth:2,dash:[8,4]},
   caption:compartmentCaption(f.code,f.fields,f.geometry)}));
 return {draw,hitTest,features,setScale:s=>{scale=s;}};
`)(ctx,visible,selection,()=>search);
app.draw();
assert.deepEqual(app.features[0].caption,{text:"17a",anchor:[40,20]});
assert.deepEqual(events.filter(x=>x[0]==="fillText").map(x=>x.slice(0,4)),[["fillText","17a",40,20]]);
const picture=()=>{
 const font=events.find(e=>e[0]==="set"&&e[1]==="font")[2];
 return {height:Number(font.match(/([\d.]+)px/)[1]),
   width:events.find(e=>e[0]==="set"&&e[1]==="lineWidth")[2],
   dash:events.find(e=>e[0]==="setLineDash"&&e[1].length)[1]};
};
const atFit=picture();
assert.deepEqual(events.filter(x=>x[0]==="moveTo"),[["moveTo",15,60],["moveTo",30,80]]);
assert.equal(app.hitTest(41,24),null);
assert.equal(app.hitTest(12,20),null); // transparent old baseline is not clickable
assert.equal(app.hitTest(50,60),null);
search.value="brak";
assert.equal(app.hitTest(41,24),null);
search.value="";
events.length=0;app.setScale(.5);app.draw();
const far=picture();
assert.equal(far.height,atFit.height/2);
assert.equal(far.width,atFit.width/2);
assert.deepEqual(far.dash,[4,2]);
assert.equal(app.hitTest(20,10),null);
events.length=0;app.setScale(.125);app.draw();
assert.equal(events.some(x=>x[0]==="fillText"),false);
assert.notEqual(app.hitTest(5,2.5),0);
app.setScale(1);
visible.delete("Numery oddziałów");events.length=0;app.draw();
assert.equal(events.some(x=>x[0]==="fillText"),false);
assert.equal(app.hitTest(41,24),null);
"""
    result = subprocess.run([node, "-e", script, str(path)], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def test_viewer_pointer_gestures_keep_anchor_and_never_tap_after_pinch():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js unavailable")
    path = Path(__file__).resolve().parents[1] / "geostudio/web_app/static/share/viewer.js"
    script = r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const code=fs.readFileSync(process.argv[1],"utf8");
const logic=code.slice(code.indexOf("const pointers=new Map()"),code.indexOf('window.addEventListener("keydown"'));
const handlers={},taps=[];
const canvas={
 getBoundingClientRect:()=>({left:0,top:0}),
 setPointerCapture(){},addEventListener:(type,fn)=>{handlers[type]=fn;}
};
const app=new Function("canvas","taps",`
 let ox=0,oy=0,scale=1,pinMode=false;
 const draw=()=>{},inspect=i=>taps.push(i),hitTest=()=>1;
 const $=()=>({checked:false}),mobileLayout={matches:false};
 `+logic+`
 return {state:()=>[ox,oy,scale],size:()=>pointers.size};
`)(canvas,taps);
const e=(pointerId,clientX,clientY)=>({pointerId,clientX,clientY,pointerType:"touch"});
handlers.pointerdown(e(1,40,50));
handlers.pointerdown(e(2,60,50));
handlers.pointermove(e(1,30,50));handlers.pointermove(e(2,70,50));
assert.deepEqual(app.state(),[-50,-50,2]); // world (50,50) is still at screen (50,50)
handlers.pointerup(e(2,70,50));
handlers.pointermove(e(1,34,55));
assert.deepEqual(app.state(),[-46,-45,2]); // one finger remains, with no jump
handlers.pointerup(e(1,34,55));
assert.deepEqual(taps,[]);
assert.equal(app.size(),0);
handlers.pointerdown(e(3,10,10));handlers.pointermove(e(3,12,10));handlers.pointerup(e(3,12,10));
assert.deepEqual(taps,[1]);
handlers.pointerdown(e(4,10,10));handlers.pointercancel(e(4,10,10));
handlers.pointerup(e(4,10,10));assert.deepEqual(taps,[1]);
"""
    result = subprocess.run([node, "-e", script, str(path)], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def test_viewer_parcel_numbers_stagger_inside_slanted_strips_without_overlap():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js unavailable")
    path = Path(__file__).resolve().parents[1] / "geostudio/web_app/static/share/viewer.js"
    script = r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const code=fs.readFileSync(process.argv[1],"utf8");
const logic=code.slice(code.indexOf("const labelMeterPerPixel="),code.indexOf("function drawCompartmentCaptions("));
const labels=[],canvas={clientWidth:320,clientHeight:250},selection=new Set([1]);
const ctx={save(){},restore(){},strokeText(){},measureText:()=>({width:23}),fillText:(...args)=>labels.push(args)};
const api=new Function("ctx","canvas","selection",logic+`
 const scale=1,ox=0,oy=0;
 return {captionGrid,captionBox,labelPointInParcel,drawParcelNumbers,parcelCrossSection,labelPixels};
`)(ctx,canvas,selection);
const parcels=Array.from({length:8},(_,idx)=>{
 const x=75+idx*8,geometry=[[[x,15],[x+7,15],[x+27,235],[x+20,235]]];
 return {idx,geometry,box:[x,15,x+27,235],text:String(901+idx)};
});
const hole=[[[0,0],[20,0],[20,20],[0,20]],[[8,5],[12,5],[12,15],[8,15]]];
assert.equal(api.labelPointInParcel(10,10,hole),false);
assert.equal(api.parcelCrossSection(hole,true,10,10),4);
const occupied=api.captionGrid(),size=api.labelPixels(12);
const existing=api.captionBox(110,125,24,12);
occupied.add(existing);
api.drawParcelNumbers(parcels,occupied);
assert.equal(labels[0][0],"902"); // selection gets first place
assert.equal(labels.length,8);
const check=api.captionGrid();
check.add(existing);
for(const [text,x,y] of labels){
 const f=parcels[Number(text)-901],box=api.captionBox(x,y,23,size);
 assert(api.labelPointInParcel(x,y,f.geometry));
 assert(!check.intersects(box));
 check.add(box);
}
assert(new Set(labels.map(x=>x[2])).size>=3);
"""
    result = subprocess.run([node, "-e", script, str(path)], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
