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
function validateSnapshot(payload){
  // Never store or serve unrecognized keys (especially accidental PII).
  const isExact=(o,keys)=>Object.keys(o).every(k=>keys.has(k));
  if(!payload||typeof payload!=="object"||!isExact(payload,new Set(["format","name","bounds","features","createdAt","options"])))denied(400,"Dodatkowe pola publikacji są zabronione.");
  if(!payload.options||typeof payload.options!=="object"||!isExact(payload.options,new Set(["attributes","inventory"])))denied(400,"Nieznane opcje publikacji.");
  if(payload.createdAt!==undefined&&(typeof payload.createdAt!=="string"||payload.createdAt.length>50))denied(400,"Nieprawidłowa data publikacji.");
  if(!payload||payload.format!=="geostudio-share-v1"||
     typeof payload.name!=="string"||payload.name.length>100||
     !Array.isArray(payload.bounds)||payload.bounds.length!==4||
     !payload.bounds.every(x=>Number.isFinite(x))||
     !Array.isArray(payload.features)||payload.features.length>100000)denied(400,"Nieprawidłowy podgląd mapy.");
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
  const {results}=await env.DB.prepare("SELECT id,name,created_at,expires_at,size_bytes,view_count,status,attributes,inventory FROM shares WHERE owner_uid=? ORDER BY created_at DESC LIMIT 200").bind(uid).all();
  return json({shares:results.map(r=>({id:r.id,name:r.name,createdAt:r.created_at,expiresAt:r.expires_at,bytes:r.size_bytes,views:r.view_count,status:r.status,attributes:!!r.attributes,inventory:!!r.inventory})),usage:await usage(env,uid)});
}
async function publish(request,env,uid){
  const declared=Number(request.headers.get("content-length")||0);
  if(declared>MAX_UPLOAD+2048)denied(413,"Podgląd przekracza 5 MB.");
  const raw=await request.text();
  if(new TextEncoder().encode(raw).length>MAX_UPLOAD+2048)denied(413,"Podgląd przekracza 5 MB.");
  let input;
  try{input=JSON.parse(raw);}catch(_){denied(400,"Nieprawidłowe dane publikacji.");}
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
  await env.MAPS.put(key,snapshot,{httpMetadata:{contentType:"application/json"}});
  try{
    // Atomic quota checks in the INSERT avoid concurrent uploads bypassing
    // limits even if several desktop clients publish at the same time.
    const committed=await env.DB.prepare(
      "INSERT INTO shares (id,owner_uid,name,created_at,expires_at,size_bytes,status,attributes,inventory) "+
      "SELECT ?,?,?,?,?,?,'active',?,? WHERE "+
      "(SELECT COALESCE(SUM(size_bytes),0) FROM shares WHERE owner_uid=?) + ? <= ? AND "+
      "(SELECT COUNT(*) FROM shares WHERE owner_uid=? AND status='active' AND (expires_at IS NULL OR expires_at>?)) < ? AND "+
      "(SELECT COALESCE(SUM(size_bytes),0) FROM shares) + ? <= ?")
      .bind(id,uid,input.snapshot.name,now,expiry,size,
        input.snapshot.options.attributes?1:0,input.snapshot.options.inventory?1:0,
        uid,size,USER_BYTES,uid,now,MAX_ACTIVE,size,GLOBAL_BYTES).run();
    if(committed.meta?.changes!==1){
      await env.MAPS.delete(key);
      denied(409,"Brak miejsca na publikację. Usuń niepotrzebne udostępnienia.");
    }
  }catch(e){await env.MAPS.delete(key);throw e;}
  return json({id,url:new URL("/s/"+id,request.url).href,bytes:size,expiresAt:expiry},201);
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
  let body;try{body=await request.json();}catch(_){denied(400,"Nieprawidłowa operacja.");}
  const mode=body?.action;
  if(!["pause","resume"].includes(mode))denied(400,"Nieprawidłowa operacja.");
  if(row.status==="deleting"||mode==="resume"&&row.expires_at!==null&&row.expires_at<=Date.now())denied(409,"Link wygasł lub jest usuwany.");
  await env.DB.prepare("UPDATE shares SET status=? WHERE id=? AND owner_uid=?").bind(mode==="pause"?"paused":"active",id,uid).run();
  return json({id,status:mode==="pause"?"paused":"active"});
}
async function publicMap(env,id,ctx){
  const row=await env.DB.prepare("SELECT owner_uid,expires_at,status FROM shares WHERE id=?").bind(id).first();
  if(!row||row.status!=="active"||row.expires_at!==null&&row.expires_at<=Date.now())denied(410,"Link wygasł lub został usunięty.");
  const object=await env.MAPS.get("shares/"+row.owner_uid+"/"+id+".json");
  if(!object)denied(410,"Mapa jest niedostępna.");
  ctx.waitUntil(env.DB.prepare("UPDATE shares SET view_count=view_count+1 WHERE id=?").bind(id).run().catch(()=>{}));
  return new Response(object.body,{headers:{"Content-Type":"application/json; charset=utf-8",
    "Cache-Control":"no-store, private","X-Content-Type-Options":"nosniff",
    "Referrer-Policy":"no-referrer","X-Frame-Options":"DENY"}});
}
const browserHeaders=new Headers({"Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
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
  const {results}=await env.DB.prepare("SELECT id,owner_uid FROM shares WHERE status='deleting' OR expires_at IS NOT NULL AND expires_at <= ? LIMIT 200").bind(Date.now()).all();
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
      if(method==="GET"&&path.startsWith("/api/public/")){
        const id=path.slice("/api/public/".length);
        if(!ID.test(id))denied(404,"Nie znaleziono mapy.");
        return await publicMap(env,id,ctx);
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
