import test from "node:test";
import assert from "node:assert/strict";
import worker, {testInternals} from "./worker.mjs";

const origin="https://geostudio-share.example.workers.dev";
const id="x".repeat(24);
const env=overrides=>({DB:{prepare:()=>({bind:()=>({
  first:async()=>null,run:async()=>({meta:{changes:1}}),all:async()=>({results:[]})
})})},MAPS:{get:async()=>null,delete:async()=>{},put:async()=>{}},...overrides});
const ctx={waitUntil:p=>{Promise.resolve(p).catch(()=>{});}};
function snapshot(){
  return {
    format:"geostudio-share-v1",name:"Mapa",bounds:[0,0,10,10],
    options:{attributes:true,inventory:false},
    features:[{code:"5216",closed:true,geometry:[[[0,0],[10,0],[10,10],[0,10]]],
      fields:{A2:"101"},areaM2:100,
      style:{stroke:"#334455",strokeWidth:1,fill:null,opacity:0,dash:[]}}]
  };
}
test("strict upload allowlist prevents accidental publication of owners or extra fields",()=>{
  assert.doesNotThrow(()=>testInternals.validateSnapshot(snapshot()));
  for(const [where,key,value] of [
    ["root","owners",[{name:"Private"}]],
    ["feature","owner","Private"],
    ["style","owner","Private"],
    ["fields","OWNER","Private"],
    ["options","secret",true]
  ]){
    const valueToCheck=snapshot();
    if(where==="root")valueToCheck[key]=value;
    if(where==="feature")valueToCheck.features[0][key]=value;
    if(where==="style")valueToCheck.features[0].style[key]=value;
    if(where==="fields")valueToCheck.features[0].fields[key]=value;
    if(where==="options")valueToCheck.options[key]=value;
    assert.throws(()=>testInternals.validateSnapshot(valueToCheck),e=>e.status===400);
  }
  const opts=snapshot();opts.options.attributes=false;
  assert.throws(()=>testInternals.validateSnapshot(opts),e=>e.status===400);
  const registry=snapshot();registry.options.inventory=true;
  registry.features[0].registry={fieldM2:100,lsM2:25};
  assert.doesNotThrow(()=>testInternals.validateSnapshot(registry));
  registry.features[0].registry.owner="Secret";
  assert.throws(()=>testInternals.validateSnapshot(registry),e=>e.status===400);
});
test("anonymous users cannot list, publish or delete owner publications",async()=>{
  for(const [path,method] of [["/api/shares","GET"],["/api/shares","POST"],["/api/shares/"+id,"DELETE"]]){
    const response=await worker.fetch(new Request(origin+path,{method}),env(),ctx);
    assert.equal(response.status,401);
  }
  const response=await worker.fetch(new Request(origin+"/api/map"),env(),ctx);
  assert.equal(response.status,404);
});
test("expired and paused links are revoked before reading R2",async()=>{
  for(const row of [{status:"paused",expires_at:null,owner_uid:"uid"},
                    {status:"active",expires_at:Date.now()-1,owner_uid:"uid"}]){
    let reads=0;
    const db={prepare:()=>({bind:()=>({first:async()=>row})})};
    const maps={get:async()=>{reads++;return null;}};
    const response=await worker.fetch(new Request(origin+"/api/public/"+id),
      env({DB:db,MAPS:maps}),ctx);
    assert.equal(response.status,410);
    assert.equal(reads,0);
  }
});
test("live public snapshot reads private R2 object only, without editor routes",async()=>{
  const db={prepare:()=>({bind:()=>({
    first:async()=>({status:"active",expires_at:null,owner_uid:"uid"}),
    run:async()=>({meta:{changes:1}})
  })})};
  const object={body:new Response(JSON.stringify(snapshot())).body};
  const maps={get:async key=>{assert.equal(key,"shares/uid/"+id+".json");return object;}};
  const response=await worker.fetch(new Request(origin+"/api/public/"+id),
    env({DB:db,MAPS:maps}),ctx);
  assert.equal(response.status,200);
  assert.equal((await response.json()).format,"geostudio-share-v1");
  assert.equal(response.headers.get("cache-control"),"no-store, private");
});
test("worker serves only viewer assets, with restrictive browser CSP",async()=>{
  const assets={fetch:async r=>{
    assert.equal(new URL(r.url).pathname,"/viewer.html");
    return new Response("<html><title>Viewer</title></html>",{headers:{"content-type":"text/html"}});
  }};
  const response=await worker.fetch(new Request(origin+"/s/"+id),env({ASSETS:assets}),ctx);
  assert.equal(response.status,200);
  const schemes=response.headers.get("content-security-policy").split(";").map(s=>s.trim());
  assert.ok(schemes.includes("connect-src 'self'"));
  assert.ok(schemes.includes("img-src 'self' data: https://mapy.geoportal.gov.pl/wss/service/PZGIK/ORTO/WMS/StandardResolution"));
  assert.match(response.headers.get("x-frame-options"),/DENY/);
});

test("orthophoto accepts only optional supported numeric CRS; legacy remains unchanged",()=>{
  assert.doesNotThrow(()=>testInternals.validateSnapshot(snapshot()));
  for(const epsg of [2180,2176,2177,2178,2179])
    assert.doesNotThrow(()=>testInternals.validateSnapshot({...snapshot(),orthoEpsg:epsg}));
  for(const epsg of [null,"2180",false,4326,0,2180.5])
    assert.throws(()=>testInternals.validateSnapshot({...snapshot(),orthoEpsg:epsg}),e=>e.status===400);
  for(const bounds of [[0,0,0,1],[10,10,1,1],[0,0,1e9,1]])
    assert.throws(()=>testInternals.validateSnapshot({...snapshot(),orthoEpsg:2180,bounds}),e=>e.status===400);
  assert.throws(()=>testInternals.validateSnapshot({...snapshot(),orthoEpsg:2180,
    wmsUrl:"https://random.example/WMS"}),e=>e.status===400);
});
