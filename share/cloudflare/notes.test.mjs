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

test("S1–S12: notes, private replies, unread state, code rotation, rate limit, archive and revocation",async t=>{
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
  assert.equal((await call("/api/shares/inbox")).status,401);
  assert.equal((await call("/api/shares/inbox?filter=bad","GET",undefined,owner)).status,400);
  assert.equal((await (await call("/api/shares/inbox","GET",undefined,other)).json()).items.length,0);
  assert.equal((await call(ownerThread+"/review","POST",{reviewed:true},other)).status,404);
  assert.equal((await call(ownerThread+"/review","POST",{reviewed:"yes"},owner)).status,400);
  const review=await call(ownerThread+"/review","POST",{reviewed:true},owner);
  assert.equal(review.status,200);
  assert.equal((await review.json()).reviewed,true);
  const reviewed=await (await call("/api/shares/inbox?filter=reviewed","GET",undefined,owner)).json();
  assert.equal(reviewed.items.length,1);
  assert.equal(reviewed.items[0].noteId,receipt.id);
  assert.equal(reviewed.items[0].unread,true);
  assert.equal((await (await call(ownerThread,"GET",undefined,owner)).json()).reviewed,true);
  assert.equal((await (await guest(receipt.guestKey)).json()).reviewed,undefined);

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
  const readButStillListed=await (await call("/api/shares/inbox","GET",undefined,owner)).json();
  assert.equal(readButStillListed.items.find(n=>n.noteId===receipt.id).unread,false);
  assert.equal(readButStillListed.items.find(n=>n.noteId===receipt.id).reviewed,true);
  assert.equal((await call(ownerThread+"/review","POST",{reviewed:false},owner)).status,200);
  const reopened=await (await call("/api/shares/inbox?filter=pending","GET",undefined,owner)).json();
  assert.equal(reopened.items.length,2);
  assert.equal(reopened.items.find(n=>n.noteId===receipt.id).unread,false);
  assert.equal((await call(ownerThread+"/review","POST",{reviewed:true},owner)).status,200);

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
  for(let n=0;n<97;n++)insert.run(crypto.randomUUID(),id,"a","b","{}",n);
  const race=await Promise.all([call(publicPath+"/notes","POST",pin),call(publicPath+"/notes","POST",pin)]);
  assert.deepEqual(race.map(r=>r.status).sort(),[201,409]);
  const listFirst=await (await call("/api/shares/inbox","GET",undefined,owner)).json();
  assert.equal(listFirst.items.length,40);
  assert.ok(listFirst.next);
  const listSecond=await (await call("/api/shares/inbox?cursor="+encodeURIComponent(listFirst.next),"GET",undefined,owner)).json();
  assert.equal(listSecond.items.length,40);
  assert.equal(listFirst.items.filter(n=>listSecond.items.some(m=>m.noteId===n.noteId)).length,0);

  db.prepare("UPDATE shares SET expires_at=? WHERE id=?").run(Date.now()-1000,id);
  assert.equal((await call(publicPath+"/notes","POST",pin)).status,410);
  assert.equal((await call(ownPath,"DELETE",undefined,owner)).status,200);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_notes").get().n,0);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_note_settings").get().n,0);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_note_guest").get().n,0);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_note_replies").get().n,0);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_note_seen").get().n,0);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_note_review").get().n,0);
  assert.equal(maps.size,1);
  // S9–S12: one protected production-shaped publication and paginated export.
  const protectedShare=await call("/api/shares","POST",{snapshot,days:7,allowNotes:true,protectShare:true},owner);
  assert.equal(protectedShare.status,201);
  const locked=await protectedShare.json();
  assert.match(locked.accessCode,/^[a-f0-9]{32}$/);
  const lockedPublic="/api/public/"+locked.id, lockedOwn="/api/shares/"+locked.id;
  const throughPages=async(path,{method="GET",body,code,key}={})=>
    onRequest({request:new Request(pages+path,{method,headers:{Origin:pages,"Content-Type":"application/json",
      ...(code?{"X-GeoStudio-Access-Code":code}:{}),...(key?{"X-GeoStudio-Thread-Key":key}:{})},
      body:body===undefined?undefined:JSON.stringify(body)})});
  assert.equal((await throughPages(lockedPublic)).status,403);
  assert.equal((await throughPages(lockedPublic,{code:"a".repeat(32)})).status,403);
  assert.equal((await throughPages(lockedPublic,{code:locked.accessCode})).status,200);
  assert.equal((await throughPages(lockedPublic+"/notes",{method:"POST",body:comment})).status,403);
  const protectedNotes=[];
  for(let n=0;n<10;n++){
    const response=await throughPages(lockedPublic+"/notes",{method:"POST",body:comment,code:locked.accessCode});
    assert.equal(response.status,201);
    protectedNotes.push(await response.json());
  }
  assert.equal((await throughPages(lockedPublic+"/notes",{method:"POST",body:comment,code:locked.accessCode})).status,429);
  const privatePath=lockedPublic+"/notes/"+protectedNotes[0].id;
  assert.equal((await throughPages(privatePath,{key:protectedNotes[0].guestKey})).status,403);
  assert.equal((await throughPages(privatePath,{key:protectedNotes[0].guestKey,code:locked.accessCode})).status,200);
  const newName="PÓŁNOC – Łąki";
  assert.equal((await call(lockedOwn,"PATCH",{action:"rename",name:newName},owner)).status,200);
  const renamed=await throughPages(lockedPublic,{code:locked.accessCode});
  assert.equal(decodeURIComponent(renamed.headers.get("X-GeoStudio-Map-Name")),newName);
  assert.notEqual((await renamed.json()).name,newName); // The note anchors still reference the immutable snapshot.
  assert.equal((await throughPages(lockedPublic)).headers.get("X-GeoStudio-Map-Name"),null);
  assert.equal((await call(lockedOwn,"PATCH",{action:"rotate-code"},other)).status,404);
  const rotated=await (await call(lockedOwn,"PATCH",{action:"rotate-code"},owner)).json();
  assert.notEqual(rotated.accessCode,locked.accessCode);
  assert.equal((await throughPages(lockedPublic,{code:locked.accessCode})).status,403);
  assert.equal((await throughPages(privatePath,{key:protectedNotes[0].guestKey,code:locked.accessCode})).status,403);
  assert.equal((await throughPages(privatePath,{key:protectedNotes[0].guestKey,code:rotated.accessCode})).status,200);
  const listed=(await (await call("/api/shares","GET",undefined,owner)).json()).shares.find(r=>r.id===locked.id);
  assert.equal(listed.name,newName);
  assert.equal(listed.notes,10);
  assert.equal(listed.unread,10);
  assert.equal(listed.protected,true);
  assert.equal("accessCode" in listed,false);
  assert.equal((await call(lockedOwn+"/archive","GET",undefined,other)).status,404);
  assert.equal((await throughPages(lockedOwn+"/archive")).status,404);
  const ins=db.prepare("INSERT INTO share_note_replies (note_id,role,reply_text,created_at) VALUES(?,?,?,?)");
  for(let n=0;n<130;n++)ins.run(protectedNotes[n%10].id,"guest","Odpowiedź "+n,Date.now()-1);
  const first=await (await call(lockedOwn+"/archive")).json().catch(()=>({}));
  // Owner authentication is mandatory even when the publication is active.
  assert.match(first.detail,/Firebase/);
  const page1=await (await call(lockedOwn+"/archive","GET",undefined,owner)).json();
  assert.equal(page1.notes.length,10);
  assert.equal(page1.replies.length,100);
  const page2=await (await call(lockedOwn+"/archive?after="+page1.next+"&until="+page1.asOf,"GET",undefined,owner)).json();
  assert.equal(page2.notes.length,0);
  assert.equal(page2.replies.length,30);
  assert.equal(page2.next,null);
  assert.ok(page1.replies.at(-1).sequence<page2.replies[0].sequence);
  for(const secret of [rotated.accessCode,locked.accessCode,protectedNotes[0].guestKey])
    assert.equal(JSON.stringify(page1).includes(secret),false);
  assert.equal((await call(lockedOwn,"DELETE",undefined,owner)).status,200);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_access_codes").get().n,0);
  assert.equal((await throughPages(lockedPublic,{code:rotated.accessCode})).status,410);

});

test("S12: additive migration preserves existing S5 publications and notes", () => {
  const id="a".repeat(24);
  const db=new DatabaseSync(":memory:");
  try{
    const ddl=readFileSync(new URL("./schema.sql",import.meta.url),"utf8");
    db.exec(ddl.split("-- S6–S8")[0]);
    db.prepare("INSERT INTO shares (id,owner_uid,name,created_at,size_bytes) VALUES(?,?,?,?,?)")
      .run(id,"owner","S5 pre-existing",1,100);
    db.prepare("INSERT INTO share_note_settings (share_id) VALUES(?)").run(id);
    db.prepare("INSERT INTO share_notes VALUES(?,?,?,?,?,?)")
      .run("legacy",id,"Guest","Legacy note","{}",1);
    db.exec(ddl);db.exec(ddl);
    assert.equal(db.prepare("SELECT note_text FROM share_notes WHERE id='legacy'").get().note_text,"Legacy note");
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_access_codes").get().n,0);
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_note_guest").get().n,0);
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_note_settings").get().n,1);
    db.prepare("DELETE FROM shares WHERE id=?").run(id);
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM share_notes").get().n,0);
  }finally{db.close();}
});
