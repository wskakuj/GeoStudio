const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../geostudio/web_app/static/map.js"),"utf8");
const a=source.indexOf("  function setupVisualCalibration()");
const b=source.indexOf("  function drawGcpMapMarkers()",a);
const auto=source.slice(source.indexOf("  function autoCalibrationCurrent("),source.indexOf("  function gcpCanvasLayout()"));
assert.ok(a>=0&&b>a);
const links={};
const canvas={addEventListener(){}};
const original=Array.from({length:5},(_,i)=>({u:i*10,v:i*20,x:500+i,y:800+i}));
const raster={image:{},gcps:original.slice(),automatic:false};
const view={activeIndex:2,waiting:false,pending:null};
let fits=0;
new Function("raster","gcpView","$","gcpNearestRasterPoint","gcpScreenToSource",
 "updateGcpUi","drawGcpCanvas","zoomGcpAt","link","finishGcpAdjustment",
 "applyVisualGCP","closeVisualCalibration","pickGcpMapPoint","moveGcpMapPoint",
 "releaseGcpMapPoint",auto+source.slice(a,b)+";setupVisualCalibration();")(
 raster,view,()=>canvas,()=>-1,()=>{},()=>{},()=>{},()=>{},
 (id,fn)=>links[id]=fn,()=>fits++,()=>{},()=>{},()=>{},()=>{},()=>{});
links["raster-gcp-delete-selected"]();
assert.deepEqual(raster.gcps,[original[0],original[1],original[3],original[4]]);
assert.equal(fits,1);assert.equal(view.activeIndex,null);
links["raster-gcp-delete-selected"]();assert.equal(fits,1);
for(const field of ["autoRun","autoPreview","dragging","mapDragging"]){
 view.activeIndex=0;view[field]={};
 links["raster-gcp-delete-selected"]();links["raster-gcp-undo"]();
 assert.equal(fits,1);assert.equal(raster.gcps.length,4);
 view[field]=null;
}
links["raster-gcp-undo"]();
assert.deepEqual(raster.gcps,[original[0],original[1],original[3]]);
assert.equal(fits,2);
view.activeIndex=1;links["raster-gcp-delete-selected"]();
assert.deepEqual(raster.gcps,[original[0],original[3]]);
assert.equal(fits,3);
assert.ok(source.includes('if(gcpView.open&&action==="deleteContext")'));
const gcpBranch=source.indexOf('if(gcpView.open&&action==="deleteContext")');
assert.ok(gcpBranch<source.indexOf('run(deleteSelectedVertex)',gcpBranch));
assert.ok(gcpBranch<source.indexOf('run(deleteObjects)',gcpBranch));
