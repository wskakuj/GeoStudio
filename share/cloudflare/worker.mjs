// GeoStudio Share: standalone server. Never proxy the local GeoStudio editor.
// Private R2 objects, D1 metadata, verified Firebase ID tokens, scoped owner ops.
const MAX_UPLOAD = 5 * 1024 * 1024;
const USER_BYTES = 500 * 1024 * 1024;
const GLOBAL_BYTES = 8 * 1024 * 1024 * 1024;
const MAX_ACTIVE = 20;
const ALLOWED_CODES = new Set(["5216","5214","5220","5230","5310","6900"]);
const ALLOWED_FIELDS = new Set(["A1","A2","A3","A4","A5","A6","TX"]);
const HEX = /^#[a-fA-F0-9]{6}$/;
const ID = /^[a-zA-Z0-9_-]{20,64}$/;
const MAX_NOTES=100, MAX_NOTE_BYTES=8192, MAX_ANCHORS=20;
const NOTE_ID="[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", MAX_REPLIES=30;
const NOTE_WINDOW_MS=600000, NOTES_PER_WINDOW=10, REPLIES_PER_WINDOW=40, ARCHIVE_PAGE=100;
const PAGES_ORIGIN="https://geostudio-share.pages.dev";
const activeShare=(row,now=Date.now())=>row&&row.status==="active"&&(row.expires_at===null||row.expires_at>now);
let keysCache = null, keysUntil = 0;

class ApiError extends Error {
  constructor(status, message){super(message);this.status=status;}
}
const json=(value,status=200)=>new Response(JSON.stringify(value),{
  status,headers:{"Content-Type":"application/json; charset=utf-8","Cache-Control":"no-store",
  "X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer",
  "X-Frame-Options":"DENY"}
});
const denied=(status,message)=>{throw new ApiError(status,message);};
const decode=part=>JSON.parse(new TextDecoder().decode(Uint8Array.from(
  atob(part.replace(/-/g,"+").replace(/_/g,"/").padEnd(Math.ceil(part.length/4)*4,"=")),c=>c.charCodeAt(0))));
const bytes=part=>Uint8Array.from(
  atob(part.replace(/-/g,"+").replace(/_/g,"/").padEnd(Math.ceil(part.length/4)*4,"=")),c=>c.charCodeAt(0));
async function firebaseKeys(){
  if(keysCache && Date.now()<keysUntil)return keysCache;
  const response=await fetch("https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com");
  if(!response.ok)denied(503,"Nie można sprawdzić kluczy Firebase.");
  const content=await response.json();
  if(!Array.isArray(content.keys))denied(503,"Błąd kluczy Firebase.");
  keysCache=content.keys;
  const match=/max-age=(\d+)/.exec(response.headers.get("cache-control")||"");
  keysUntil=Date.now()+1000*Math.min(3600,Math.max(60,Number(match?.[1]||300)));
  return keysCache;
}
async function authenticate(request,env){
  const auth=request.headers.get("Authorization")||"";
  if(!/^Bearer [A-Za-z0-9._-]{100,6000}$/.test(auth))denied(401,"Wymagane zalogowanie Firebase.");
  const token=auth.slice(7),parts=token.split(".");
  if(parts.length!==3)denied(401,"Nieprawidłowa sesja.");
  let header,claims;
  try{header=decode(parts[0]);claims=decode(parts[1]);}catch(_){denied(401,"Nieprawidłowa sesja.");}
  const now=Math.floor(Date.now()/1000);
  const project=env.FIREBASE_PROJECT_ID;
  if(!/^[a-z][a-z0-9-]{4,28}[a-z0-9]$/.test(project||""))denied(503,"Brak konfiguracji Firebase.");
  if(header.alg!=="RS256"||typeof header.kid!=="string"||
     claims.aud!==project||claims.iss!=="https://securetoken.google.com/"+project||
     !claims.sub||typeof claims.sub!=="string"||claims.sub.length>128||
     !Number.isInteger(claims.exp)||claims.exp<=now||
     !Number.isInteger(claims.iat)||claims.iat>now||
     !Number.isInteger(claims.auth_time)||claims.auth_time>now)denied(401,"Sesja Firebase jest nieważna.");
  const key=(await firebaseKeys()).find(k=>k.kid===header.kid&&k.kty==="RSA");
  if(!key)denied(401,"Nieznany klucz sesji Firebase.");
  let valid=false;
  try{
    const cryptoKey=await crypto.subtle.importKey("jwk",key,{name:"RSASSA-PKCS1-v1_5",hash:"SHA-256"},false,["verify"]);
    valid=await crypto.subtle.verify("RSASSA-PKCS1-v1_5",cryptoKey,bytes(parts[2]),
      new TextEncoder().encode(parts[0]+"."+parts[1]));
  }catch(_){}
  if(!valid)denied(401,"Nieprawidłowy podpis sesji Firebase.");
  // Firestore rules verify the account is currently active, not merely that the
  // Firebase signature is valid. The JWT never travels to the public viewer.
  const path="https://firestore.googleapis.com/v1/projects/"+encodeURIComponent(project)+
    "/databases/(default)/documents/geostudio_access/"+encodeURIComponent(claims.sub);
  const checked=await fetch(path,{headers:{Authorization:"Bearer "+token}});
  if(!checked.ok)denied(403,"Konto GeoStudio nie ma aktywnego dostępu.");
  const doc=await checked.json();
  if(doc?.fields?.active?.booleanValue!==true)denied(403,"Konto jest nieaktywne.");
  return claims.sub;
}
const ORTHO_EPSG=new Set([2180,2176,2177,2178,2179]);
function validateSnapshot(payload){
  // Never store or serve unrecognized keys (especially accidental PII).
  const isExact=(o,keys)=>Object.keys(o).every(k=>keys.has(k));
  if(!payload||typeof payload!=="object"||!isExact(payload,new Set(["format","name","bounds","features","createdAt","options","orthoEpsg"])))denied(400,"Dodatkowe pola publikacji są zabronione.");
  if(!payload.options||typeof payload.options!=="object"||!isExact(payload.options,new Set(["attributes","inventory"])))denied(400,"Nieznane opcje publikacji.");
  if(payload.createdAt!==undefined&&(typeof payload.createdAt!=="string"||payload.createdAt.length>50))denied(400,"Nieprawidłowa data publikacji.");
  if(!payload||payload.format!=="geostudio-share-v1"||
     typeof payload.name!=="string"||payload.name.length>100||
     !Array.isArray(payload.bounds)||payload.bounds.length!==4||
     !payload.bounds.every(x=>Number.isFinite(x))||
     !Array.isArray(payload.features)||payload.features.length>100000)denied(400,"Nieprawidłowy podgląd mapy.");
  if(Object.hasOwn(payload,"orthoEpsg")&&(
    !ORTHO_EPSG.has(payload.orthoEpsg)||!payload.bounds.every(x=>Math.abs(x)<=1e8)||
    payload.bounds[0]>=payload.bounds[2]||payload.bounds[1]>=payload.bounds[3]))
    denied(400,"Ortofotomapa wymaga poprawnego zakresu i obsługiwanego układu EPSG.");
  if(!payload.options||typeof payload.options.attributes!=="boolean")denied(400,"Brak ustawień podglądu.");
  let totalPoints=0;
  for(const f of payload.features){
    if(!f||typeof f!=="object"||!isExact(f,new Set(["code","closed","geometry","style","areaM2","fields","registry"])))denied(400,"Nieznane pole obiektu.");
    if(!f||!ALLOWED_CODES.has(f.code)||typeof f.closed!=="boolean"||
       !Array.isArray(f.geometry)||f.geometry.length>128||
       !f.style||typeof f.style!=="object"||!f.fields||typeof f.fields!=="object")denied(400,"Nieprawidłowy obiekt podglądu.");
    for(const ring of f.geometry){
      if(!Array.isArray(ring)||ring.length>100000)denied(400,"Nieprawidłowy obrys.");
      totalPoints+=ring.length;
      if(totalPoints>400000)denied(400,"Zbyt wiele wierzchołków.");
      for(const pair of ring)if(!Array.isArray(pair)||pair.length!==2||
          !pair.every(n=>Number.isFinite(n)))denied(400,"Nieprawidłowe współrzędne.");
    }
    const s=f.style;
    if(!isExact(s,new Set(["stroke","strokeWidth","fill","opacity","dash"])))denied(400,"Nieznany parametr stylu.");
    if(!HEX.test(s.stroke)||!(s.fill===null||HEX.test(s.fill))||
       !Number.isFinite(s.strokeWidth)||s.strokeWidth<.5||s.strokeWidth>8||
       !Number.isFinite(s.opacity)||s.opacity<0||s.opacity>1||
       !Array.isArray(s.dash)||s.dash.length>8||!s.dash.every(n=>Number.isFinite(n)&&n>0))denied(400,"Nieprawidłowy styl.");
    if(!Number.isFinite(f.areaM2)&&f.areaM2!==null)denied(400,"Nieprawidłowa powierzchnia.");
    if(Object.keys(f.fields).some(k=>!ALLOWED_FIELDS.has(k))||
       Object.values(f.fields).some(v=>typeof v!=="string"||v.length>160)||
       (!payload.options.attributes&&Object.keys(f.fields).length))denied(400,"Niedozwolone atrybuty.");
    if(f.registry!==undefined){
      if(payload.options.inventory!==true||f.code!=="5216"||
         !f.registry||typeof f.registry!=="object"||
         Object.keys(f.registry).some(k=>!["fieldM2","lsM2"].includes(k))||
         Object.values(f.registry).some(v=>v!==null&&(!Number.isFinite(v)||v<0)))denied(400,"Nieprawidłowe dane ewidencji.");
    }
  }
  if(payload.options.inventory!==undefined&&typeof payload.options.inventory!=="boolean")
    denied(400,"Nieprawidłowe ustawienia ewidencji.");
}
async function usage(env,uid){
  const own=await env.DB.prepare("SELECT COUNT(*) AS count, COALESCE(SUM(size_bytes),0) AS bytes, COALESCE(SUM(CASE WHEN status = 'active' AND (expires_at IS NULL OR expires_at > ?) THEN 1 ELSE 0 END),0) AS active FROM shares WHERE owner_uid = ?")
    .bind(Date.now(),uid).first();
  const total=await env.DB.prepare("SELECT COALESCE(SUM(size_bytes),0) AS bytes FROM shares").first();
  return {count:Number(own.count),usedBytes:Number(own.bytes),activeCount:Number(own.active),
          quotaBytes:USER_BYTES,maxActive:MAX_ACTIVE,globalBytes:Number(total.bytes),
          globalLimitBytes:GLOBAL_BYTES};
}
async function list(env,uid){
  const {results}=await env.DB.prepare(
    "SELECT s.id,s.name,s.created_at,s.expires_at,s.size_bytes,s.view_count,s.status,s.attributes,s.inventory, "+
    "EXISTS(SELECT 1 FROM share_access_codes ac WHERE ac.share_id=s.id) AS protected, "+
    "(SELECT COUNT(*) FROM share_notes n WHERE n.share_id=s.id) AS notes_count, "+
    "(SELECT COUNT(*) FROM share_notes n LEFT JOIN share_note_seen seen ON seen.note_id=n.id "+
      "WHERE n.share_id=s.id AND "+unreadClause+") AS unread_count "+
    "FROM shares s WHERE s.owner_uid=? ORDER BY s.created_at DESC LIMIT 200"
  ).bind(uid).all();
  return json({notesSupported:true,codesSupported:true,archivesSupported:true,shares:results.map(r=>({id:r.id,name:r.name,createdAt:r.created_at,expiresAt:r.expires_at,bytes:r.size_bytes,views:r.view_count,status:r.status,attributes:!!r.attributes,inventory:!!r.inventory,protected:!!r.protected,notes:Number(r.notes_count),unread:Number(r.unread_count)})),usage:await usage(env,uid)});
}
async function publish(request,env,uid){
  const declared=Number(request.headers.get("content-length")||0);
  if(declared>MAX_UPLOAD+2048)denied(413,"Podgląd przekracza 5 MB.");
  const raw=await request.text();
  if(new TextEncoder().encode(raw).length>MAX_UPLOAD+2048)denied(413,"Podgląd przekracza 5 MB.");
  let input;
  try{input=JSON.parse(raw);}catch(_){denied(400,"Nieprawidłowe dane publikacji.");}
  if(input?.allowNotes!==undefined&&typeof input.allowNotes!=="boolean")denied(400,"Nieprawidłowe ustawienie uwag.");
  if(input?.protectShare!==undefined&&typeof input.protectShare!=="boolean")denied(400,"Nieprawidłowe ustawienie kodu dostępu.");
  if(!input||!input.snapshot||![1,7,30,0].includes(input.days))denied(400,"Wybierz ważność udostępnienia.");
  validateSnapshot(input.snapshot);
  const snapshot=JSON.stringify(input.snapshot),size=new TextEncoder().encode(snapshot).length;
  if(size>MAX_UPLOAD)denied(413,"Mapa przekracza limit 5 MB na publikację.");
  const stat=await usage(env,uid);
  if(stat.activeCount>=MAX_ACTIVE||stat.usedBytes+size>USER_BYTES||
     stat.globalBytes+size>GLOBAL_BYTES)denied(409,"Brak miejsca na publikację. Usuń niepotrzebne udostępnienia.");
  const random=crypto.getRandomValues(new Uint8Array(18));
  const id=btoa(String.fromCharCode(...random)).replace(/\+/g,"-").replace(/\//g,"_").replace(/=/g,"");
  const key="shares/"+uid+"/"+id+".json";
  const now=Date.now(),expiry=input.days?now+input.days*86400000:null;
  const accessCode=input.protectShare===true?randomAccessCode():null;
  await env.MAPS.put(key,snapshot,{httpMetadata:{contentType:"application/json"}});
  try{
    // Atomic quota checks in the INSERT avoid concurrent uploads bypassing
    // limits even if several desktop clients publish at the same time.
    const insert=env.DB.prepare(
      "INSERT INTO shares (id,owner_uid,name,created_at,expires_at,size_bytes,status,attributes,inventory) "+
      "SELECT ?,?,?,?,?,?,'active',?,? WHERE "+
      "(SELECT COALESCE(SUM(size_bytes),0) FROM shares WHERE owner_uid=?) + ? <= ? AND "+
      "(SELECT COUNT(*) FROM shares WHERE owner_uid=? AND status='active' AND (expires_at IS NULL OR expires_at>?)) < ? AND "+
      "(SELECT COALESCE(SUM(size_bytes),0) FROM shares) + ? <= ?")
      .bind(id,uid,input.snapshot.name,now,expiry,size,
        input.snapshot.options.attributes?1:0,input.snapshot.options.inventory?1:0,
        uid,size,USER_BYTES,uid,now,MAX_ACTIVE,size,GLOBAL_BYTES);
    const batch=[insert];
    if(input.allowNotes===true)batch.push(env.DB.prepare(
      "INSERT INTO share_note_settings (share_id) SELECT id FROM shares WHERE id=? AND owner_uid=?"
    ).bind(id,uid));
    if(accessCode)batch.push(env.DB.prepare(
      "INSERT INTO share_access_codes (share_id,code_hash) SELECT id,? FROM shares WHERE id=? AND owner_uid=?"
    ).bind(await hashGuest(accessCode),id,uid));
    const committed=batch.length>1?(await env.DB.batch(batch))[0]:await insert.run();
    if(committed.meta?.changes!==1){
      await env.MAPS.delete(key);
      denied(409,"Brak miejsca na publikację. Usuń niepotrzebne udostępnienia.");
    }
  }catch(e){await env.MAPS.delete(key);throw e;}
  return json({id,allowNotes:input.allowNotes===true,...(accessCode?{accessCode}:{}),url:new URL("/s/"+id,request.url).href,bytes:size,expiresAt:expiry},201);
}
async function change(request,env,uid,id){
  const row=await env.DB.prepare("SELECT id,status,expires_at FROM shares WHERE id=? AND owner_uid=?").bind(id,uid).first();
  if(!row)denied(404,"Nie znaleziono udostępnienia.");
  if(request.method==="DELETE"){
    await env.DB.prepare("UPDATE shares SET status='deleting' WHERE id=? AND owner_uid=?").bind(id,uid).run();
    await env.MAPS.delete("shares/"+uid+"/"+id+".json");
    await env.DB.prepare("DELETE FROM shares WHERE id=? AND owner_uid=?").bind(id,uid).run();
    return json({deleted:true,id});
  }
  const body=await noteBody(request);
  const mode=body?.action;
  if(mode==="rename"){
    const name=typeof body.name==="string"?body.name.trim():"";
    if(!name||name.length>100||/[\u0000-\u001F]/.test(name))denied(400,"Nazwa powinna mieć od 1 do 100 znaków.");
    const r=await env.DB.prepare("UPDATE shares SET name=? WHERE id=? AND owner_uid=? AND status!='deleting'")
      .bind(name,id,uid).run();
    if(r.meta?.changes!==1)denied(409,"Udostępnienie jest usuwane.");
    return json({id,name});
  }
  if(mode==="rotate-code"){
    if(!activeShare(row))denied(409,"Najpierw wznów aktywny link.");
    const accessCode=randomAccessCode();
    const res=await env.DB.prepare("INSERT INTO share_access_codes (share_id,code_hash) "+
      "SELECT id,? FROM shares WHERE id=? AND owner_uid=? AND status='active' "+
      "AND (expires_at IS NULL OR expires_at>?) ON CONFLICT(share_id) DO UPDATE SET code_hash=excluded.code_hash")
      .bind(await hashGuest(accessCode),id,uid,Date.now()).run();
    if(res.meta?.changes!==1)denied(409,"Udostępnienie jest nieaktywne.");
    return json({id,accessCode});
  }
  if(!["pause","resume"].includes(mode))denied(400,"Nieprawidłowa operacja.");
  if(row.status==="deleting"||mode==="resume"&&row.expires_at!==null&&row.expires_at<=Date.now())denied(409,"Link wygasł lub jest usuwany.");
  const changed=await env.DB.prepare("UPDATE shares SET status=? WHERE id=? AND owner_uid=? AND status!='deleting'").bind(mode==="pause"?"paused":"active",id,uid).run();
  if(changed.meta?.changes!==1)denied(409,"Udostępnienie jest usuwane.");
  return json({id,status:mode==="pause"?"paused":"active"});
}
async function publicMap(request,env,id,ctx){
  const row=await publicShare(env,id);
  if(!activeShare(row))denied(410,"Link wygasł lub został usunięty.");
  await verifyAccessCode(request,row);
  const object=await env.MAPS.get("shares/"+row.owner_uid+"/"+id+".json");
  if(!object)denied(410,"Mapa jest niedostępna.");
  ctx.waitUntil(env.DB.prepare("UPDATE shares SET view_count=view_count+1 WHERE id=?").bind(id).run().catch(()=>{}));
  return new Response(object.body,{headers:{"Content-Type":"application/json; charset=utf-8",
    "Cache-Control":"no-store, private","X-Content-Type-Options":"nosniff",
    "X-GeoStudio-Notes":row.notes_enabled===1?"1":"0",
    "X-GeoStudio-Map-Name":encodeURIComponent(String(row.name||"").toWellFormed()),
    "Referrer-Policy":"no-referrer","X-Frame-Options":"DENY"}});
}
async function publicShare(env,id){
  return env.DB.prepare("SELECT owner_uid,name,expires_at,status,EXISTS(SELECT 1 FROM share_note_settings WHERE share_id=shares.id) AS notes_enabled, "+
    "(SELECT code_hash FROM share_access_codes WHERE share_id=shares.id) AS access_hash FROM shares WHERE id=?").bind(id).first();
}

async function noteBody(request){
  if((request.headers.get("content-type")||"").split(";")[0].trim().toLowerCase()!=="application/json")
    denied(415,"Wymagany JSON.");
  if(!request.body||Number(request.headers.get("content-length"))>MAX_NOTE_BYTES)
    denied(413,"Uwagi są za długie.");
  const reader=request.body.getReader(), chunks=[];
  let size=0;
  try{
    while(true){
      const {done,value}=await reader.read();
      if(done)break;
      size+=value.length;
      if(size>MAX_NOTE_BYTES){await reader.cancel();denied(413,"Uwagi są za długie.");}
      chunks.push(value);
    }
  }finally{reader.releaseLock();}
  const raw=new Uint8Array(size);
  let offset=0;
  for(const chunk of chunks){raw.set(chunk,offset);offset+=chunk.length;}
  try{return JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(raw));}
  catch(_){denied(400,"Nieprawidłowa treść uwagi.");}
}

function normalizeNote(input){
  if(!input||Array.isArray(input)||typeof input!=="object"||
     Object.keys(input).some(k=>!["author","text","anchor"].includes(k)))
    denied(400,"Nieprawidłowa uwaga.");
  const author=typeof input.author==="string"?input.author.trim():"";
  const text=typeof input.text==="string"?input.text.trim():"";
  if(!author||author.length>60||/[\u0000-\u001F\u007F]/.test(author)||
     !text||text.length>1500||/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/.test(text))
    denied(400,"Wpisz podpis (do 60 znaków) i treść (do 1500 znaków).");
  const a=input.anchor;
  if(!a||Array.isArray(a)||typeof a!=="object"||Object.keys(a).length!==2)
    denied(400,"Wybierz obiekt, grupę obiektów albo pinezkę.");
  if(a.kind==="features"&&Array.isArray(a.indices)&&a.indices.length>0&&a.indices.length<=MAX_ANCHORS&&
     a.indices.every(i=>Number.isSafeInteger(i)&&i>=0&&i<100000)&&new Set(a.indices).size===a.indices.length)
    return {author,text,anchor:{kind:a.kind,indices:[...a.indices].sort((a,b)=>a-b)}};
  if(a.kind==="pin"&&Array.isArray(a.point)&&a.point.length===2&&a.point.every(Number.isFinite))
    return {author,text,anchor:{kind:a.kind,point:a.point}};
  denied(400,"Nieprawidłowe wskazanie na mapie.");
}

function requirePublicOrigin(request){
  const origin=request.headers.get("Origin");
  if(origin!==new URL(request.url).origin&&origin!==PAGES_ORIGIN)denied(403,"Nieprawidłowe źródło uwagi.");
}
const hashGuest=async token=>Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(token))),
  n=>n.toString(16).padStart(2,"0")).join("");
function randomAccessCode(){return Array.from(crypto.getRandomValues(new Uint8Array(16)),
  n=>n.toString(16).padStart(2,"0")).join("");}
async function verifyAccessCode(request,row){
  if(!row.access_hash)return;
  const code=request.headers.get("X-GeoStudio-Access-Code")||"";
  if(!/^[a-f0-9]{32}$/.test(code)||await hashGuest(code)!==row.access_hash)
    denied(403,"Wymagany poprawny kod dostępu do mapy.");
}
function randomGuestToken(){
  return btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32)))).replace(/\+/g,"-").replace(/\//g,"_").replace(/=/g,"");
}
async function addNote(request,env,id){
  requirePublicOrigin(request);
  const note=normalizeNote(await noteBody(request));
  const row=await publicShare(env,id);
  if(!activeShare(row))denied(410,"Link wygasł lub został wyłączony.");
  await verifyAccessCode(request,row);
  if(row.notes_enabled!==1)denied(403,"Autor mapy nie włączył uwag.");
  const baseline=Date.now()-NOTE_WINDOW_MS;
  const recent=await env.DB.prepare("SELECT COUNT(*) AS count FROM share_notes WHERE share_id=? AND created_at>=?").bind(id,baseline).first();
  if(Number(recent.count)>=NOTES_PER_WINDOW)denied(429,"Limit nowych uwag na 10 minut osiągnięty. Spróbuj później.");
  const count=await env.DB.prepare("SELECT COUNT(*) AS count FROM share_notes WHERE share_id=?").bind(id).first();
  if(Number(count?.count)>=MAX_NOTES)denied(409,"Osiągnięto limit uwag dla tej mapy.");
  const object=await env.MAPS.get("shares/"+row.owner_uid+"/"+id+".json");
  if(!object)denied(410,"Mapa jest niedostępna.");
  const snapshot=await object.json();
  let anchor=note.anchor;
  // Indices are stable within this immutable publication, never across publications.
  if(anchor.kind==="features"){
    if(anchor.indices.some(i=>!snapshot.features[i]))denied(400,"Obiekt nie należy do tej mapy.");
    anchor={kind:"features",items:anchor.indices.map(index=>{
      const f=snapshot.features[index];return {index,code:f.code,label:f.fields.A1||f.fields.A2||""};
    })};
  }else{
    const [x,y]=anchor.point,[left,bottom,right,top]=snapshot.bounds;
    if(x<left||x>right||y<bottom||y>top)denied(400,"Pinezka musi leżeć w obszarze udostępnionej mapy.");
  }
  const createdAt=Date.now(), noteId=crypto.randomUUID();
  const insert=env.DB.prepare(
    "INSERT INTO share_notes (id,share_id,author,note_text,anchor_json,created_at) "+
    "SELECT ?,s.id,?,?,?,? FROM shares s JOIN share_note_settings cfg ON cfg.share_id=s.id "+
    "WHERE s.id=? AND s.status='active' AND (s.expires_at IS NULL OR s.expires_at>?) "+
    "AND (SELECT COUNT(*) FROM share_notes WHERE share_id=s.id) < ? "+
    "AND (SELECT COUNT(*) FROM share_notes WHERE share_id=s.id AND created_at>=?) < ?"
  ).bind(noteId,note.author,note.text,JSON.stringify(anchor),createdAt,id,createdAt,MAX_NOTES,baseline,NOTES_PER_WINDOW);
  const guestKey=randomGuestToken();
  const [result]=await env.DB.batch([insert,env.DB.prepare(
    "INSERT INTO share_note_guest (note_id,token_hash) SELECT id,? FROM share_notes WHERE id=? AND share_id=?"
  ).bind(await hashGuest(guestKey),noteId,id)]);
  if(result.meta?.changes!==1)denied(409,"Mapa przestała przyjmować uwagi lub osiągnęła ich limit.");
  return json({id:noteId,createdAt,guestKey},201);
}
async function ownerNotes(env,uid,id){
  const own=await env.DB.prepare("SELECT id FROM shares WHERE id=? AND owner_uid=? AND status!='deleting'").bind(id,uid).first();
  if(!own)denied(404,"Nie znaleziono udostępnienia.");
  const {results}=await env.DB.prepare(
    "SELECT n.id,n.author,n.note_text,n.anchor_json,n.created_at FROM share_notes n "+
    "JOIN shares s ON s.id=n.share_id WHERE s.id=? AND s.owner_uid=? AND s.status!='deleting' "+
    "ORDER BY n.created_at DESC,n.id LIMIT ?"
  ).bind(id,uid,MAX_NOTES).all();
  return json({notes:results.map(n=>({id:n.id,author:n.author,text:n.note_text,
    anchor:JSON.parse(n.anchor_json),createdAt:n.created_at}))});
}

const guestRevision="COALESCE((SELECT MAX(r.seq) FROM share_note_replies r WHERE r.note_id=n.id AND r.role='guest'),0)";
const unreadClause=guestRevision+">COALESCE(seen.guest_seq,-1)";
function noteView(n){
  return {id:n.id,author:n.author,text:n.note_text,anchor:JSON.parse(n.anchor_json),createdAt:n.created_at};
}

async function ownerInbox(env,uid,url){
  const filter=url.searchParams.get("filter")??"all";
  const cursor=url.searchParams.get("cursor")??"";
  const match=cursor?new RegExp("^(\\d{1,15}):("+NOTE_ID+")$").exec(cursor):null;
  const filters={all:"1=1",pending:"review.note_id IS NULL",reviewed:"review.note_id IS NOT NULL",unread:unreadClause};
  if(!Object.hasOwn(filters,filter)||(cursor&&!match))denied(400,"Nieprawidłowy filtr listy uwag.");
  const anchor=match?" AND (n.created_at < ? OR (n.created_at = ? AND n.id < ?))":"";
  const args=match?[uid,Number(match[1]),Number(match[1]),match[2]]:[uid];
  const {results}=await env.DB.prepare(
    "SELECT n.id,n.share_id,s.name,n.author,n.created_at,substr(n.note_text,1,160) AS preview,"+
    "review.reviewed_at,("+unreadClause+") AS unread FROM share_notes n JOIN shares s ON s.id=n.share_id "+
    "LEFT JOIN share_note_seen seen ON seen.note_id=n.id LEFT JOIN share_note_review review ON review.note_id=n.id "+
    "WHERE s.owner_uid=? AND s.status!='deleting' AND ("+filters[filter]+")"+anchor+
    " ORDER BY n.created_at DESC,n.id DESC LIMIT 41"
  ).bind(...args).all();
  const rows=results.slice(0,40);
  return json({items:rows.map(r=>({noteId:r.id,shareId:r.share_id,mapName:r.name,author:r.author,
    createdAt:r.created_at,preview:r.preview,reviewed:r.reviewed_at!==null,unread:!!r.unread})),
    next:results.length>40?rows.at(-1).created_at+":"+rows.at(-1).id:null});
}
async function notifications(env,uid){
  const join=" FROM share_notes n JOIN shares s ON s.id=n.share_id LEFT JOIN share_note_seen seen ON seen.note_id=n.id "+
    "WHERE s.owner_uid=? AND s.status!='deleting' AND "+unreadClause;
  const count=await env.DB.prepare("SELECT COUNT(*) AS count"+join).bind(uid).first();
  const {results}=await env.DB.prepare(
    "SELECT n.id,n.share_id,s.name,n.author,n.created_at,"+guestRevision+" AS guest_seq, "+
    "COALESCE((SELECT created_at FROM share_note_replies WHERE seq="+guestRevision+"),n.created_at) AS event_at"+
    join+" ORDER BY event_at DESC,n.id LIMIT 40"
  ).bind(uid).all();
  return json({unread:Number(count.count),items:results.map(r=>({noteId:r.id,shareId:r.share_id,
    mapName:r.name,author:r.author,createdAt:r.event_at,kind:r.guest_seq?"reply":"note"}))});
}
async function threadIdentity(request,env,shareId,noteId,role,uid){
  if(role==="owner"){
    const row=await env.DB.prepare("SELECT n.*,s.owner_uid,s.expires_at,s.status,"+guestRevision+" AS guest_seq "+
      "FROM share_notes n JOIN shares s ON s.id=n.share_id WHERE s.id=? AND n.id=? AND s.owner_uid=? AND s.status!='deleting'")
      .bind(shareId,noteId,uid).first();
    if(!row)denied(404,"Nie znaleziono uwagi.");
    return row;
  }
  const key=request.headers.get("X-GeoStudio-Thread-Key")||"";
  if(!/^[A-Za-z0-9_-]{43}$/.test(key))denied(404,"Nie znaleziono wątku.");
  const row=await env.DB.prepare(
    "SELECT n.*,s.expires_at,s.status,(SELECT code_hash FROM share_access_codes WHERE share_id=s.id) AS access_hash "+
    "FROM share_notes n JOIN shares s ON s.id=n.share_id "+
    "JOIN share_note_guest g ON g.note_id=n.id WHERE s.id=? AND n.id=? AND g.token_hash=? AND s.status!='deleting'"
  ).bind(shareId,noteId,await hashGuest(key)).first();
  if(!row)denied(404,"Nie znaleziono wątku.");
  if(!activeShare(row))denied(410,"Link jest wstrzymany, wygasł lub został usunięty.");
  await verifyAccessCode(request,row);
  return row;
}
async function threadRoute(request,env,shareId,noteId,role,uid,operation){
  if(role==="guest"&&request.method==="POST")requirePublicOrigin(request);
  const row=await threadIdentity(request,env,shareId,noteId,role,uid);
  if(operation==="locate"){
    const object=await env.MAPS.get("shares/"+row.owner_uid+"/"+shareId+".json");
    if(!object)denied(410,"Opublikowana mapa nie jest dostępna.");
    return json({snapshot:await object.json(),anchor:JSON.parse(row.anchor_json)});
  }

  if(operation==="review"){
    const input=await noteBody(request);
    if(!input||Object.keys(input).length!==1||typeof input.reviewed!=="boolean")
      denied(400,"Podaj poprawny status rozpatrzenia.");
    // Repeat ownership in the write as well as in threadIdentity.
    if(input.reviewed){
      const res=await env.DB.prepare(
        "INSERT INTO share_note_review(note_id,reviewed_at) SELECT n.id,? FROM share_notes n "+
        "JOIN shares s ON s.id=n.share_id WHERE n.id=? AND s.id=? AND s.owner_uid=? AND s.status!='deleting' "+
        "ON CONFLICT(note_id) DO UPDATE SET reviewed_at=excluded.reviewed_at"
      ).bind(Date.now(),noteId,shareId,uid).run();
      if(res.meta?.changes!==1)denied(404,"Nie znaleziono uwagi.");
    }else{
      await env.DB.prepare(
        "DELETE FROM share_note_review WHERE note_id IN (SELECT n.id FROM share_notes n JOIN shares s ON s.id=n.share_id "+
        "WHERE n.id=? AND s.id=? AND s.owner_uid=? AND s.status!='deleting')"
      ).bind(noteId,shareId,uid).run();
    }
    return json({reviewed:input.reviewed});
  }
  if(operation==="seen"){
    const input=await noteBody(request);
    if(!input||Object.keys(input).length!==1||!Number.isSafeInteger(input.guestSeq)||input.guestSeq<0||
       input.guestSeq>row.guest_seq)denied(400,"Nieprawidłowa wersja powiadomienia.");
    // Accept only sequence numbers from this thread (or the initial note).
    if(input.guestSeq!==0&&!await env.DB.prepare("SELECT seq FROM share_note_replies WHERE note_id=? AND role='guest' AND seq=?")
       .bind(noteId,input.guestSeq).first())denied(400,"Nieprawidłowa wersja powiadomienia.");
    await env.DB.prepare("INSERT INTO share_note_seen (note_id,guest_seq) SELECT id,? FROM share_notes WHERE id=? "+
      "ON CONFLICT(note_id) DO UPDATE SET guest_seq=MAX(share_note_seen.guest_seq,excluded.guest_seq)")
      .bind(input.guestSeq,noteId).run();
    return json({read:true});
  }
  if(request.method==="POST"){
    if(!activeShare(row))denied(410,"Wstrzymana lub wygasła publikacja nie przyjmuje odpowiedzi.");
    if(role==="owner"&&!await env.DB.prepare("SELECT note_id FROM share_note_guest WHERE note_id=?").bind(noteId).first())
      denied(409,"Ta uwaga powstała bez prywatnego linku do odpowiedzi.");
    const input=await noteBody(request),reply=typeof input?.text==="string"?input.text.trim():"";
    if(!input||Object.keys(input).length!==1||!reply||reply.length>1500||
       /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/.test(reply))denied(400,"Wpisz odpowiedź (do 1500 znaków).");
    const now=Date.now();
    const result=await env.DB.prepare(
      "INSERT INTO share_note_replies (note_id,role,reply_text,created_at) "+
      "SELECT n.id,?,?,? FROM share_notes n JOIN shares s ON s.id=n.share_id "+
      "WHERE n.id=? AND s.id=? AND s.status='active' AND (s.expires_at IS NULL OR s.expires_at>?) "+
      "AND (SELECT COUNT(*) FROM share_note_replies WHERE note_id=n.id) < ? "+
      "AND (SELECT COUNT(*) FROM share_note_replies r JOIN share_notes n2 ON r.note_id=n2.id "+
      "WHERE n2.share_id=s.id AND r.created_at>=?) < ?"
    ).bind(role,reply,now,noteId,shareId,now,MAX_REPLIES,now-NOTE_WINDOW_MS,REPLIES_PER_WINDOW).run();
    if(result.meta?.changes!==1)denied(409,"Nie można dodać odpowiedzi: limit wątku albo link stał się nieaktywny.");
    return json({sent:true},201);
  }
  const {results}=await env.DB.prepare("SELECT seq,role,reply_text,created_at FROM share_note_replies WHERE note_id=? ORDER BY seq LIMIT ?")
    .bind(noteId,MAX_REPLIES).all();
  // Derive the revision from what this response actually contains.
  const guestSeq=results.reduce((n,r)=>r.role==="guest"?Math.max(n,r.seq):n,0);
  const hasGuest=role==="guest"||!!await env.DB.prepare("SELECT note_id FROM share_note_guest WHERE note_id=?").bind(noteId).first();
  const review=role==="owner"?await env.DB.prepare(
    "SELECT reviewed_at FROM share_note_review WHERE note_id=?").bind(noteId).first():null;
  return json({note:noteView(row),guestSeq,...(role==="owner"?{reviewed:!!review}:{}),canReply:hasGuest&&!!activeShare(row)&&results.length<MAX_REPLIES,
    replies:results.map(r=>({role:r.role,text:r.reply_text,createdAt:r.created_at}))});
}

async function archiveShare(env,uid,id,url){
  const parse=(key,fallback)=>{
    const value=url.searchParams.get(key);
    if(value===null)return fallback;
    if(!/^(0|[1-9][0-9]{0,15})$/.test(value)||!Number.isSafeInteger(Number(value)))denied(400,"Nieprawidłowa strona eksportu.");
    return Number(value);
  };
  if([...url.searchParams.keys()].some(k=>!["after","until"].includes(k)))denied(400,"Nieprawidłowa strona eksportu.");
  const now=Date.now(),after=parse("after",0),until=parse("until",now-1);
  if(until>now||until<now-900000||after>0&&!url.searchParams.has("until"))
    denied(400,"Sesja eksportu wygasła. Zacznij ponownie.");
  const row=await env.DB.prepare("SELECT id,name,status,created_at,expires_at FROM shares WHERE id=? AND owner_uid=? AND status!='deleting'")
    .bind(id,uid).first();
  if(!row)denied(404,"Nie znaleziono udostępnienia.");
  const notes=after===0?(await env.DB.prepare(
    "SELECT n.* FROM share_notes n JOIN shares s ON s.id=n.share_id WHERE s.id=? AND s.owner_uid=? "+
    "AND s.status!='deleting' AND n.created_at<=? ORDER BY n.created_at,n.id LIMIT ?"
  ).bind(id,uid,until,MAX_NOTES).all()).results.map(noteView):[];
  const {results}=await env.DB.prepare(
    "SELECT r.seq,r.note_id,r.role,r.reply_text,r.created_at FROM share_note_replies r "+
    "JOIN share_notes n ON n.id=r.note_id JOIN shares s ON s.id=n.share_id WHERE s.id=? AND s.owner_uid=? "+
    "AND s.status!='deleting' AND n.created_at<=? AND r.created_at<=? AND r.seq>? ORDER BY r.seq LIMIT ?"
  ).bind(id,uid,until,until,after,ARCHIVE_PAGE+1).all();
  const replies=results.slice(0,ARCHIVE_PAGE).map(r=>({sequence:r.seq,noteId:r.note_id,role:r.role,text:r.reply_text,createdAt:r.created_at}));
  return json({share:{id:row.id,name:row.name,status:row.status,createdAt:row.created_at,expiresAt:row.expires_at},
    asOf:until,notes,replies,next:results.length>ARCHIVE_PAGE?replies.at(-1).sequence:null});
}
const browserHeaders=new Headers({"Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data: https://mapy.geoportal.gov.pl/wss/service/PZGIK/ORTO/WMS/StandardResolution; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
 "X-Frame-Options":"DENY","X-Content-Type-Options":"nosniff",
 "Referrer-Policy":"no-referrer","Cache-Control":"no-store"});
async function htmlAsset(request,env){
  if(!env.ASSETS)denied(503,"Nie skonfigurowano zasobów podglądu.");
  const assetUrl=new URL("/viewer.html",request.url);
  const r=await env.ASSETS.fetch(new Request(assetUrl));
  if(!r.ok)denied(503,"Podgląd jest niedostępny.");
  const headers=new Headers(r.headers);
  for(const [k,v] of browserHeaders)headers.set(k,v);
  return new Response(r.body,{status:200,headers});
}
async function cleanup(env){
  const {results}=await env.DB.prepare("SELECT id,owner_uid FROM shares WHERE status='deleting' OR expires_at IS NOT NULL AND expires_at <= ? LIMIT 20").bind(Date.now()).all();
  for(const row of results){
    try{
      await env.DB.prepare("UPDATE shares SET status='deleting' WHERE id=?").bind(row.id).run();
      await env.MAPS.delete("shares/"+row.owner_uid+"/"+row.id+".json");
      await env.DB.prepare("DELETE FROM shares WHERE id=? AND status='deleting'").bind(row.id).run();
    }catch(e){console.error("Cleanup failed",row.id,e?.name||"error");}
  }
}
export default {
  async fetch(request,env,ctx){
    try{
      if(!env.DB||!env.MAPS)denied(503,"Brak konfiguracji bazy i magazynu map.");
      const url=new URL(request.url),path=url.pathname,method=request.method;
      if(method==="GET"&&/^\/s\/[a-zA-Z0-9_-]{20,64}$/.test(path))return await htmlAsset(request,env);

      if(path==="/api/shares/inbox"&&method==="GET")
        return await ownerInbox(env,await authenticate(request,env),url);
      if(path==="/api/shares/notifications"&&method==="GET")
        return await notifications(env,await authenticate(request,env));
      const thread=new RegExp("^/api/(public|shares)/([A-Za-z0-9_-]{20,64})/notes/("+NOTE_ID+")(?:/(seen|locate|review))?$").exec(path);
      if(thread){
        const [,scope,shareId,noteId,operation]=thread;
        if(scope==="shares"&&((!operation&&["GET","POST"].includes(method))||
            (operation==="locate"&&method==="GET")||(["seen","review"].includes(operation)&&method==="POST")))
          return await threadRoute(request,env,shareId,noteId,"owner",await authenticate(request,env),operation);
        if(scope==="public"&&!operation&&["GET","POST"].includes(method))
          return await threadRoute(request,env,shareId,noteId,"guest",null,null);
        denied(404,"Nie znaleziono strony.");
      }
      const publicNote=/^\/api\/public\/([A-Za-z0-9_-]{20,64})\/notes$/.exec(path);
      if(publicNote&&method==="POST")return await addNote(request,env,publicNote[1]);
      const archive=/^\/api\/shares\/([A-Za-z0-9_-]{20,64})\/archive$/.exec(path);
      if(archive&&method==="GET")return await archiveShare(env,await authenticate(request,env),archive[1],url);
      const ownerNote=/^\/api\/shares\/([A-Za-z0-9_-]{20,64})\/notes$/.exec(path);
      if(ownerNote&&method==="GET")return await ownerNotes(env,await authenticate(request,env),ownerNote[1]);
      if(method==="GET"&&path.startsWith("/api/public/")){
        const id=path.slice("/api/public/".length);
        if(!ID.test(id))denied(404,"Nie znaleziono mapy.");
        return await publicMap(request,env,id,ctx);
      }
      if(path==="/api/shares"&&(method==="GET"||method==="POST")){
        const uid=await authenticate(request,env);
        return await (method==="GET"?list(env,uid):publish(request,env,uid));
      }
      const match=/^\/api\/shares\/([a-zA-Z0-9_-]{20,64})$/.exec(path);
      if(match&&["DELETE","PATCH"].includes(method)){
        const uid=await authenticate(request,env);
        return await change(request,env,uid,match[1]);
      }
      if(method==="GET"&&path==="/health")return json({ready:true,service:"GeoStudio Share"});
      if(method==="GET"&&["/viewer.js","/viewer.css","/s/viewer.js","/s/viewer.css"].includes(path)){
        const assetName=path.endsWith("viewer.js")?"/viewer.js":"/viewer.css";
        return env.ASSETS.fetch(new Request(new URL(assetName,request.url)));
      }
      denied(404,"Nie znaleziono strony.");
    }catch(error){
      if(error instanceof ApiError)return json({detail:error.message},error.status);
      console.error("Share request failed",error?.name||"Error");
      return json({detail:"Usługa jest chwilowo niedostępna."},503);
    }
  },
  async scheduled(_event,env,_ctx){await cleanup(env);}
};

// Unit-test access only; never exposed as an HTTP route.
export const testInternals = Object.freeze({validateSnapshot});
