import test from "node:test";
import assert from "node:assert/strict";
import {DatabaseSync} from "node:sqlite";
import {readFileSync} from "node:fs";
import worker from "./worker.mjs";
import {onRequest} from "../pages/functions/[[path]].js";

const origin="https://geostudio-share.nie-pyszcz.workers.dev";
const pages="https://geostudio-share.pages.dev";
const project="geostudio-test";
const snapshot={
  format:"geostudio-share-v1",name:"Mapa testowa",bounds:[0,0,10,10],
  options:{attributes:true,inventory:false},
  features:[{code:"5216",closed:true,geometry:[[[0,0],[10,0],[10,10],[0,10]]],
    fields:{A2:"101"},areaM2:100,style:{stroke:"#334455",strokeWidth:1,fill:null,opacity:0,dash:[]}}]
};
const comment={author:" Podpis ",text:"<strong>Tekst, nie HTML</strong>",anchor:{kind:"features",indices:[0]}};
const pin={...comment,anchor:{kind:"pin",point:[9,7]}};
const ctx={waitUntil:p=>{Promise.resolve(p).catch(()=>{});}};

test("S5–S8: opt-in, private replies, unread state, exact snapshot, lifecycle and limits",async t=>{
  const db=new DatabaseSync(":memory:");
  t.after(()=>db.close());
  const ddl=readFileSync(new URL("./schema.sql",import.meta.url),"utf8");
  db.exec(ddl);db.exec(ddl); // Migration is repeatable.
  const statements=new Map();
  const DB={
    prepare(sql){
      return {first:async()=>db.prepare(sql).get()??null,bind(...args){
        const stmt=db.prepare(sql);
        const run=()=>({meta:{changes:Number(stmt.run(...args).changes)}});
        const query={first:async()=>stmt.get(...args)??null,
          all:async()=>({results:stmt.all(...args)}),run:async()=>run()};
        statements.set(query,run);
        return query;
      }};
    },
    async batch(batch){
      db.exec("BEGIN");
      try {const out=batch.map(s=>statements.get(s)());db.exec("COMMIT");return out;}
      catch(e){db.exec("ROLLBACK");throw e;}
    }
  };
  const maps=new Map();
  const MAPS={
    put:async(k,v)=>{maps.set(k,v);},delete:async k=>{maps.delete(k);},
    get:async k=>maps.has(k)?new Response(maps.get(k)):null
  };
  const env={DB,MAPS,FIREBASE_PROJECT_ID:project};
  const key=await crypto.subtle.generateKey({name:"RSASSA-PKCS1-v1_5",modulusLength:2048,
    publicExponent:new Uint8Array([1,0,1]),hash:"SHA-256"},true,["sign","verify"]);
  const jwk=await crypto.subtle.exportKey("jwk",key.publicKey);
  jwk.kid="test-key";
  const enc=o=>Buffer.from(JSON.stringify(o)).toString("base64url");
  async function jwt(uid){
    const now=Math.floor(Date.now()/1000);
    const claims=enc({aud:project,iss:"https://securetoken.google.com/"+project,
      sub:uid,exp:now+600,iat:now,auth_time:now});
    const body=enc({alg:"RS256",kid:jwk.kid})+"."+claims;
    const sig=await crypto.subtle.sign("RSASSA-PKCS1-v1_5",key.privateKey,new TextEncoder().encode(body));
    return "Bearer "+body+"."+Buffer.from(sig).toString("base64url");
  }
  const owner=await jwt("owner"),other=await jwt("other");
  t.mock.method(globalThis,"fetch",async (url,init)=>{
    if(url.startsWith("https://www.googleapis.com/"))return Response.json({keys:[jwk]});
    if(url.startsWith("https://firestore.googleapis.com/"))
      return Response.json({fields:{active:{booleanValue:true}}});
    assert.ok(url.startsWith(origin+"/api/public/"),url);
    assert.equal(init.redirect,"manual");
    assert.equal(new Headers(init.headers).get("authorization"),null);
    assert.equal(new Headers(init.headers).get("cookie"),null);
    return worker.fetch(new Request(url,init),env,ctx);
  });
  const call=(path,method="GET",body,auth,requestOrigin=origin)=>worker.fetch(
    new Request(origin+path,{method,headers:{"Content-Type":"application/json",
      "Origin":requestOrigin,...(auth?{Authorization:auth}:{})},
      body:body===undefined?undefined:JSON.stringify(body)}),env,ctx);
  const old=await call("/api/shares","POST",{snapshot,days:0},owner);
  assert.equal(old.status,201);
  const oldId=(await old.json()).id;
  const oldPath="/api/public/"+oldId;
  assert.equal((await call(oldPath)).headers.get("X-GeoStudio-Notes"),"0");
  assert.equal((await call(oldPath+"/notes","POST",comment)).status,403);
  const created=await call("/api/shares","POST",{snapshot,days:0,allowNotes:true},owner);
  assert.equal(created.status,201);
  const {id}=await created.json(), publicPath="/api/public/"+id, ownPath="/api/shares/"+id;
  assert.equal((await call(publicPath)).headers.get("X-GeoStudio-Notes"),"1");
  assert.equal((await call(publicPath+"/notes","POST",comment,undefined,"https://wrong.example")).status,403);
  assert.equal((await call(publicPath+"/notes","POST",{...pin,anchor:{kind:"pin",point:[90,7]}})).status,400);
  assert.equal((await call(publicPath+"/notes","POST",{...comment,anchor:{kind:"features",indices:[1]}})).status,400);
  assert.equal((await call(publicPath+"/notes","POST",{...comment,anchor:{kind:"features",indices:[0,0]}})).status,400);
  assert.equal((await call(publicPath+"/notes","POST",{...comment,text:"x".repeat(9000)})).status,413);
  const gatewayRequest=(path,from=pages)=>new Request(pages+path,{method:"POST",
    headers:{Origin:from,"Content-Type":"application/json",Authorization:"private",Cookie:"private=1"},
    body:JSON.stringify(comment)});
  assert.equal((await onRequest({request:gatewayRequest(publicPath+"/notes","https://wrong.example")})).status,403);
  assert.equal((await onRequest({request:gatewayRequest(ownPath+"/notes")})).status,405);
  const sent=await onRequest({request:gatewayRequest(publicPath+"/notes")});
  assert.equal(sent.status,201);
  const receipt=await sent.json();
  assert.deepEqual(Object.keys(receipt).sort(),["createdAt","guestKey","id"]);
  assert.match(receipt.guestKey,/^[A-Za-z0-9_-]{43}$/);
  assert.equal((await call(publicPath+"/notes","POST",pin)).status,201);
  assert.equal((await call(publicPath+"/notes")).status,404);
  assert.equal((await call(ownPath+"/notes")).status,401);
  assert.equal((await call(ownPath+"/notes","GET",undefined,other)).status,404);
  const result=await call(ownPath+"/notes","GET",undefined,owner);
  assert.equal(result.status,200);
  assert.equal(result.headers.get("Cache-Control"),"no-store");
  const {notes}=await result.json();
  assert.equal(notes.length,2);
  assert.deepEqual(notes.find(n=>n.id===receipt.id),{
    id:receipt.id,createdAt:receipt.createdAt,author:"Podpis",text:comment.text,
    anchor:{kind:"features",items:[{index:0,code:"5216",label:"101"}]}
  });
  assert.deepEqual(notes.find(n=>n.anchor.kind==="pin").anchor,pin.anchor);
  const ownerThread=ownPath+"/notes/"+receipt.id;
  const guestThread=publicPath+"/notes/"+receipt.id;
  const inbox="/api/shares/notifications";
  const guest=async (key,method="GET",body) => onRequest({request:new Request(pages+guestThread,{
    method,headers:{Origin:pages,"X-GeoStudio-Thread-Key":key,"Content-Type":"application/json",
      Authorization:"private",Cookie:"private=1"},body:body===undefined?undefined:JSON.stringify(body)
  })});
  assert.equal((await guest("z".repeat(43))).status,404);
  assert.equal((await call(ownerThread,"GET",undefined,other)).status,404);
  assert.equal((await call(ownerThread+"/locate","GET",undefined,other)).status,404);
  assert.equal((await call(inbox)).status,401);
  assert.equal((await (await call(inbox,"GET",undefined,other)).json()).unread,0);
  assert.equal((await (await call(inbox,"GET",undefined,owner)).json()).unread,2);
  assert.equal((await (await call(ownerThread,"GET",undefined,owner)).json()).guestSeq,0);
  const witness=await (await call(ownerThread+"/locate","GET",undefined,owner)).json();
  assert.deepEqual(witness.snapshot,snapshot);
  assert.deepEqual(witness.anchor,notes.find(n=>n.id===receipt.id).anchor);
  assert.equal((await call(ownerThread+"/seen","POST",{guestSeq:0},owner)).status,200);
  assert.equal((await (await call(inbox,"GET",undefined,owner)).json()).unread,1);
  assert.equal((await call(ownerThread,"POST",{text:"Odpowiedź właściciela"},owner)).status,201);
  assert.equal((await guest(receipt.guestKey)).status,200);
  const forGuest=await (await guest(receipt.guestKey)).json();
  assert.equal(forGuest.replies[0].role,"owner");
  assert.doesNotMatch(JSON.stringify(forGuest),new RegExp(receipt.guestKey));
  assert.equal((await guest(receipt.guestKey,"POST",{text:"Uzupełnienie odbiorcy"})).status,201);
  const beforeRead=await (await call(ownerThread,"GET",undefined,owner)).json();
  assert.equal(beforeRead.replies[1].role,"guest");
  assert.equal((await (await call(inbox,"GET",undefined,owner)).json()).unread,2);
  assert.equal((await guest(receipt.guestKey,"POST",{text:"Jeszcze jedna odpowiedź"})).status,201);
  // Mark the displayed revision, not a reply that arrived concurrently.
  assert.equal((await call(ownerThread+"/seen","POST",{guestSeq:beforeRead.guestSeq},owner)).status,200);
  assert.equal((await (await call(inbox,"GET",undefined,owner)).json()).unread,2);
  const newest=await (await call(ownerThread,"GET",undefined,owner)).json();
  assert.equal((await call(ownerThread+"/seen","POST",{guestSeq:newest.guestSeq},owner)).status,200);
  assert.equal((await (await call(inbox,"GET",undefined,owner)).json()).unread,1);
  const stored=db.prepare("SELECT token_hash FROM share_note_guest WHERE note_id=?").get(receipt.id);
  assert.equal(stored.token_hash.length,64);
  assert.notEqual(stored.token_hash,receipt.guestKey);

  assert.equal((await call(ownPath,"PATCH",{action:"pause"},owner)).status,200);
  assert.equal((await call(publicPath+"/notes","POST",pin)).status,410);
  assert.equal((await guest(receipt.guestKey)).status,410);
  assert.equal((await call(ownerThread,"POST",{text:"Paused"},owner)).status,410);
  assert.equal((await call(ownerThread+"/locate","GET",undefined,owner)).status,200);
  assert.equal((await call(ownPath+"/notes","GET",undefined,owner)).status,200);
  assert.equal((await call(ownPath,"PATCH",{action:"resume"},owner)).status,200);
  const insert=db.prepare("INSERT INTO share_notes VALUES(?,?,?,?,?,?)");
  for(let n=0;n<97;n++)insert.run(String(n),id,"a","b","{}",n);
  const race=await Promise.all([call(publicPath+"/notes","POST",pin),call(publicPath+"/notes","POST",pin)]);
  assert.deepEqual(race.map(r=>r.status).sort(),[201,409]);
  db.prepare("UPDATE shares SET expires_at=? WHERE id=?").run(Date.now()-1000,id);
  assert.equal((await call(publicPath+"/notes","POST",pin)).status,410);
  assert.equal((await call(ownPath,"DELETE",undefined,owner)).status,200);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_notes").get().n,0);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_note_settings").get().n,0);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_note_guest").get().n,0);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_note_replies").get().n,0);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_note_seen").get().n,0);
  assert.equal(maps.size,1);
});
