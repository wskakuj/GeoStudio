const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../geostudio/web_app/static/map.js"), "utf8");
const begin=source.indexOf("  function autoCalibrationCurrent(");
const end=source.indexOf("  function gcpCanvasLayout()",begin);
assert.ok(begin>=0&&end>begin);
function setup(){
  const raster={image:{},digest:"a".repeat(64),id:2,ticket:1,sourceWidth:600,sourceHeight:500,
    gcps:[{u:10,v:20,x:500,y:700}],affine:[1,0,500,0,1,700],file:{}};
  const state={edit:{documentToken:"map",revision:4},mapEPSG:2178,editBusy:false};
  const gcpView={open:true,fitSerial:0,autoRun:null,autoPreview:null};
  const oldAffine=raster.affine,oldPoints=raster.gcps;
  let resolve,reject,request,saves=0,status="",interval=null;
  const result={digest:raster.digest,documentToken:"map",revision:4,sourceWidth:600,sourceHeight:500,
    points:[{u:0,v:0,x:1,y:2},{u:600,v:0,x:1,y:602},{u:600,v:500,x:-499,y:602},{u:0,v:500,x:-499,y:2}],
    coefficients:[0,-1,1,1,0,2],overlay:[],agreement:.95};
  const api=(url,options)=>{if(url.endsWith("/progress")){assert.equal(options.headers["X-Calibration-Run"],request.options.headers["X-Calibration-Run"]);return Promise.resolve({stage:"contrast"});}request={url,options};return new Promise((ok,bad)=>{resolve=ok;reject=bad;});};
  const controls=new Function("raster","gcpView","state","api","updateGcpUi","rememberCalibration",
    "rasterInfo","closeVisualCalibration","requestDraw","AbortController","Blob","setInterval","clearInterval",
    source.slice(begin,end)+";return {startAutoCalibration,discardAutoCalibration,acceptAutoCalibration,clearAutoCalibration,showAutoCalibrationProposal};")
    (raster,gcpView,state,api,message=>{status=message;},()=>{saves++;},()=>{},()=>{gcpView.open=false;},
    ()=>{},class{constructor(){this.signal={aborted:false};}abort(){this.signal.aborted=true;}},class{},
    callback=>{interval=callback;return 7;},id=>{assert.equal(id,7);interval=null;});
  return {raster,state,gcpView,oldAffine,oldPoints,result,controls,
    resolve:(response=result)=>resolve(response),reject:()=>reject(Error("brak pewnego dopasowania")),
    request:()=>request,saves:()=>saves,status:()=>status,tick:()=>interval?.(),polling:()=>!!interval};
}
async function run(){
  {
    const f=setup(),pending=f.controls.startAutoCalibration();
    assert.equal(f.request().url,"/api/underlay/raster/auto-calibrate");
    assert.equal(f.request().options.headers["X-Map-Revision"],"4");
    assert.equal(f.request().options.headers["X-Calibration-Proposals"],"1");
    assert.equal(f.polling(),true);await f.tick();
    assert.equal(f.gcpView.autoRun.stage,"contrast");
    assert.equal(f.raster.affine,f.oldAffine);
    f.resolve();await pending;
    assert.equal(f.polling(),false);
    assert.ok(f.gcpView.autoPreview);
    assert.equal(f.raster.affine,f.oldAffine);assert.equal(f.raster.gcps,f.oldPoints);
    assert.equal(f.saves(),0);
    f.controls.discardAutoCalibration();
    assert.equal(f.gcpView.autoPreview,null);assert.equal(f.raster.affine,f.oldAffine);
    assert.equal(f.raster.gcps,f.oldPoints);assert.equal(f.saves(),0);
  }
  {
    const f=setup(),pending=f.controls.startAutoCalibration();f.resolve();await pending;
    f.controls.acceptAutoCalibration();
    assert.deepEqual(f.raster.affine,f.result.coefficients);
    assert.deepEqual(f.raster.gcps,f.result.points);
    assert.equal(f.raster.automatic,true);assert.equal(f.saves(),1);
    f.controls.acceptAutoCalibration();assert.equal(f.saves(),1);
  }
  {
    const f=setup(),pending=f.controls.startAutoCalibration();
    Object.assign(f.result,{clippedSide:"left",visibleFraction:.984,visibleOutlineFraction:.874});
    f.resolve();await pending;
    assert.ok(f.gcpView.autoPreview);
    assert.match(f.status(),/Zgodność widocznych próbek linii: 95%/);
    assert.match(f.status(),/Ucięty brzeg rastra od lewej/);
    assert.match(f.status(),/98.4% próbek granic i 87.4% próbek obrysu/);
    assert.equal(f.raster.affine,f.oldAffine);assert.equal(f.saves(),0);
    f.controls.acceptAutoCalibration();
    assert.equal(f.saves(),1);
  }
  {
    const f=setup(),pending=f.controls.startAutoCalibration();
    Object.assign(f.result,{clippedSide:"left",visibleFraction:NaN,visibleOutlineFraction:.9});
    f.resolve();await pending;
    assert.equal(f.gcpView.autoPreview,null);assert.equal(f.saves(),0);
    assert.equal(f.raster.affine,f.oldAffine);
  }
  {
    const f=setup(),pending=f.controls.startAutoCalibration();
    Object.assign(f.result,{paperEdge:true,clippedSide:"top",visibleFraction:.953,visibleOutlineFraction:.875});
    f.resolve();await pending;
    assert.ok(f.gcpView.autoPreview);
    assert.match(f.status(),/Ucięty brzeg kartki od góry/);
    assert.match(f.status(),/Na widocznej kartce: 95.3%/);
    assert.equal(f.raster.affine,f.oldAffine);assert.equal(f.saves(),0);
    f.controls.acceptAutoCalibration();
    assert.equal(f.saves(),1);
  }
  {
    const f=setup(),pending=f.controls.startAutoCalibration();
    f.result.paperEdge=true;
    f.resolve();await pending;
    assert.equal(f.gcpView.autoPreview,null);assert.equal(f.saves(),0);
  }
  {
    const f=setup(),pending=f.controls.startAutoCalibration();
    Object.assign(f.result,{detailMatch:true,approximate:true,visibleFraction:.483,fineAgreement:.978});
    f.resolve();await pending;
    assert.ok(f.gcpView.autoPreview);
    assert.match(f.status(),/Kalibracja fragmentu obrębu/);
    assert.match(f.status(),/Kontrola dokładniejsza: 97.8%/);
    assert.match(f.status(),/48.3% próbek granic/);
    assert.match(f.status(),/Wynik wstępny/);
    assert.equal(f.raster.affine,f.oldAffine);assert.equal(f.saves(),0);
    f.controls.acceptAutoCalibration();
    assert.equal(f.saves(),1);
  }
  for(const invalid of [{fineAgreement:NaN},{visibleFraction:.30},{approximate:false},{clippedSide:"left"}]){
    const f=setup(),pending=f.controls.startAutoCalibration();
    Object.assign(f.result,{detailMatch:true,approximate:true,visibleFraction:.483,fineAgreement:.978},invalid);
    f.resolve();await pending;
    assert.equal(f.gcpView.autoPreview,null);assert.equal(f.saves(),0);
    assert.equal(f.raster.affine,f.oldAffine);
  }
  for(const good of [true,false]){
    const f=setup(),pending=f.controls.startAutoCalibration();
    Object.assign(f.result,{darkOutline:true,fineAgreement:.969,fineOutlineAgreement:good?1:.4});
    f.resolve();await pending;
    assert.equal(!!f.gcpView.autoPreview,good);
    assert.equal(f.saves(),0);
    if(good)assert.match(f.status(),/odfiltrowaniu jasnych linii/);
  }
  for(const good of [true,false]){
    const f=setup(),pending=f.controls.startAutoCalibration();
    const rough={...f.result,agreement:.71,fineAgreement:.63,fineOutlineAgreement:good ? .59 : .50,
      approximateProposal:true,contourForward:.91,contourBackward:.32,darkOutline:true};
    f.resolve({...f.result,proposals:[rough]});await pending;
    assert.equal(!!f.gcpView.autoPreview,good);
    assert.equal(f.raster.affine,f.oldAffine);assert.equal(f.saves(),0);
    if(good){
      assert.match(f.status(),/Wynik wstępny/);
      assert.match(f.status(),/32% zgodności odwrotnej/);
      f.controls.discardAutoCalibration();
      assert.equal(f.gcpView.autoPreview,null);assert.equal(f.saves(),0);
    }
  }
  for(const accept of [true,false]){
    const f=setup(),pending=f.controls.startAutoCalibration();
    const first={...f.result,rotationDegrees:0,fineAgreement:.96,fineOutlineAgreement:.95,approximateProposal:false};
    const second={...f.result,rotationDegrees:180,coefficients:[0,1,-499,-1,0,602],
      points:f.result.points.map(p=>({...p,x:1-p.x,y:602-p.y})),
      fineAgreement:.82,fineOutlineAgreement:.79,approximateProposal:true};
    f.resolve({...f.result,proposals:[first,second]});await pending;
    assert.equal(f.gcpView.autoPreview.index,0);
    assert.match(f.status(),/Propozycja 1 z 2/);
    f.controls.showAutoCalibrationProposal(1);
    assert.equal(f.gcpView.autoPreview.result,second);
    assert.match(f.status(),/Propozycja 2 z 2/);
    assert.match(f.status(),/Wynik wstępny/);
    assert.equal(f.raster.affine,f.oldAffine);
    assert.equal(f.raster.gcps,f.oldPoints);
    assert.equal(f.saves(),0);
    f.controls.showAutoCalibrationProposal(20);
    assert.equal(f.gcpView.autoPreview.result,second);
    if(accept){
      f.controls.acceptAutoCalibration();
      assert.deepEqual(f.raster.affine,second.coefficients);
      assert.deepEqual(f.raster.gcps,second.points);
      assert.equal(f.saves(),1);
    }else{
      f.controls.discardAutoCalibration();
      assert.equal(f.gcpView.autoPreview,null);
      assert.equal(f.raster.affine,f.oldAffine);
      assert.equal(f.raster.gcps,f.oldPoints);
      assert.equal(f.saves(),0);
      assert.match(f.status(),/kalibrować ręcznie/);
    }
  }
  for(const invalid of [[],[null],Array(5).fill({}),[{agreement:.95}]]){
    const f=setup(),pending=f.controls.startAutoCalibration();
    f.resolve({...f.result,proposals:invalid});await pending;
    assert.equal(f.gcpView.autoPreview,null);assert.equal(f.saves(),0);
  }
  for(const stale of ["revision","raster","close","cancel"]){
    const f=setup(),pending=f.controls.startAutoCalibration();
    if(stale==="revision")f.state.edit.revision++;
    if(stale==="raster")f.raster.ticket++;
    if(stale==="close"){f.gcpView.open=false;f.controls.clearAutoCalibration();}
    if(stale==="cancel"){f.controls.discardAutoCalibration();assert.equal(f.request().options.signal.aborted,true);}
    f.resolve();await pending;
    assert.equal(f.gcpView.autoPreview,null);assert.equal(f.saves(),0);
    assert.equal(f.raster.affine,f.oldAffine);
  }
  {
    const f=setup(),pending=f.controls.startAutoCalibration();f.resolve();await pending;
    f.state.edit.revision++;
    f.controls.acceptAutoCalibration();
    assert.equal(f.raster.affine,f.oldAffine);assert.equal(f.saves(),0);
    assert.equal(f.gcpView.autoPreview,null);
  }
  {
    const f=setup(),pending=f.controls.startAutoCalibration();f.reject();await pending;
    assert.equal(f.raster.affine,f.oldAffine);assert.equal(f.saves(),0);
    assert.match(f.status(),/brak pewnego dopasowania/);
  }
}
run().catch(error=>{console.error(error);process.exitCode=1;});
