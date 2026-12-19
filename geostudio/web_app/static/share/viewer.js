(() => {
"use strict";
const $=id=>document.getElementById(id);
const shareId=/^\/s\/([A-Za-z0-9_-]{20,64})$/.exec(location.pathname)?.[1];
const canvas=$("canvas"),ctx=canvas.getContext("2d");
let data=null,features=[],visible=new Set(),scale=1,ox=0,oy=0,selected=null;
let canvasWidth=0,canvasHeight=0,fitScale=1;
const selection=new Set();let pins=[],pinMode=false,notesEnabled=false,focusPin=null,guestThread=null,guestAnchor=null,accessCode="";
const accessSlot=()=> "geostudio-access:"+shareId;
const accessHeaders=()=>accessCode?{"X-GeoStudio-Access-Code":accessCode}:{};

const threadPattern=/^([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})\.([A-Za-z0-9_-]{43})$/;
const guestSlot=()=> "geostudio-thread:"+shareId;
const fmt=(n,d=2)=>Number(n).toLocaleString("pl-PL",{maximumFractionDigits:d});
// Editor layer labels and colors (data.py CODES and map.js colorForLayer).
// Shared maps have no layer metadata; derive the same forest split only from
// the published A1/A2 fields. Without those fields, keep both codes as Użytki.
const layerCatalog=Object.freeze({
 "Działki":"#83a5ca",
 "Linia obrębu":"#8ea4b7",
 "Numery oddziałów":"#8ea4b7",
 "Użytki":"#78ab89",
 "Użytki Leśne":"#57b69d",
 "Wydzielenie":"#cf947b",
});
const layerByCode=Object.freeze({
 "5214":"Linia obrębu","5216":"Działki","5220":"Użytki","5230":"Użytki",
 "5310":"Wydzielenie","6900":"Numery oddziałów",
});
function layerForFeature(code,fields){
 const name=layerByCode[code];
 if(name==="Użytki"&&["A2","A1"].some(key=>typeof fields[key]==="string"&&
    /^Ls(?:[IVX]+[a-d]?)?$/i.test(fields[key].replace(/\s+/g,""))))return "Użytki Leśne";
 return name;
}
// A GEO-MAP 6900 with TX is text; its points are placement geometry, not an outline.
function compartmentCaption(code,fields,geometry){
 if(code!=="6900"||typeof fields.TX!=="string")return null;
 const text=fields.TX.trim().slice(0,40);
 if(!text)return null;
 let x=0,y=0,n=0;
 for(const part of geometry)for(const p of part){x+=p[0];y+=p[1];n++;}
 return n?{text,anchor:[x/n,y/n]}:null;
}
function validate(input){
 if(!input||input.format!=="geostudio-share-v1"||!Array.isArray(input.features)||input.features.length>100000||!Array.isArray(input.bounds)||input.bounds.length!==4)throw Error("Nieprawidłowy plik GeoStudio Share.");
 const safe=[];
 for(const raw of input.features){
  if(typeof raw?.code!=="string"||!Object.hasOwn(layerByCode,raw.code)||!Array.isArray(raw.geometry)||raw.geometry.length>128||!raw.geometry.every(r=>Array.isArray(r)&&r.length<=100000&&r.every(p=>Array.isArray(p)&&p.length===2&&p.every(Number.isFinite))))throw Error("Nieprawidłowa geometria.");
  const s=raw.style||{},fields=raw.fields&&typeof raw.fields==="object"?raw.fields:{};
  safe.push({code:raw.code,closed:raw.closed===true,geometry:raw.geometry,fields,caption:compartmentCaption(raw.code,fields,raw.geometry),layer:layerForFeature(raw.code,fields),registry:raw.registry&&typeof raw.registry==="object"?raw.registry:null,style:{stroke:/^#[0-9a-f]{6}$/i.test(s.stroke)?s.stroke:"#586b7f",fill:/^#[0-9a-f]{6}$/i.test(s.fill)?s.fill:null,opacity:Number.isFinite(s.opacity)?Math.max(0,Math.min(1,s.opacity)):0,strokeWidth:Number.isFinite(s.strokeWidth)?Math.max(.5,Math.min(8,s.strokeWidth)):1,dash:Array.isArray(s.dash)?s.dash.slice(0,8).filter(x=>Number.isFinite(x)&&x>0):[]},areaM2:Number.isFinite(raw.areaM2)?raw.areaM2:null});
 }
 if(!input.bounds.every(Number.isFinite))throw Error("Nieprawidłowy obszar mapy.");
 return safe;
}
function resize(){
 const {width,height}=canvas.getBoundingClientRect(),dpr=Math.min(2,window.devicePixelRatio||1);
 if(data&&canvasWidth&&canvasHeight&&width&&height){ox+=(width-canvasWidth)/2;oy+=(height-canvasHeight)/2;}
 canvasWidth=width;canvasHeight=height;
 canvas.width=Math.max(1,Math.floor(width*dpr));canvas.height=Math.max(1,Math.floor(height*dpr));
 ctx.setTransform(dpr,0,0,dpr,0,0);draw();
}
function point(p){return [p[0]*scale+ox,p[1]*scale+oy];}
const mobileLayout=matchMedia("(max-width:760px), (max-width:1000px) and (max-height:540px) and (pointer:coarse)");
const mobileSheet=$("mobile-sheet"),sheetBody=$("mobile-sheet-body");
const layersPanel=$("layers-panel"),inspectPanel=$("inspect-panel");
const panelHome=layersPanel.parentNode,mapColumn=layersPanel.nextElementSibling;
let sheetOpener=null,backdropPress=false;
function restoreMobilePanels(){
 if(mobileSheet.open)return;
 if(layersPanel.parentNode===sheetBody)panelHome.insertBefore(layersPanel,mapColumn);
 if(inspectPanel.parentNode===sheetBody)panelHome.append(inspectPanel);
 if(mobileLayout.matches&&sheetOpener?.isConnected)sheetOpener.focus({preventScroll:true});
 sheetOpener=null;
}
function closeMobilePanel(){
 if(mobileSheet.open)mobileSheet.close();
 restoreMobilePanels();
}
function openMobilePanel(mode){
 if(!mobileLayout.matches)return;
 closeMobilePanel();
 const sections={layers:["Warstwy i wyszukiwanie",layersPanel],inspect:["Szczegóły mapy",inspectPanel],notes:["Uwagi do mapy",inspectPanel]};
 const [title,panel]=sections[mode];
 sheetOpener=$("mobile-"+mode);
 $("mobile-sheet-title").textContent=title;
 sheetBody.append(panel);
 backdropPress=false;mobileSheet.showModal();
 mobileSheet.scrollTop=0;
 if(mode==="notes"){
   const notes=$("notes-section");notes.open=true;
   // Position the composer without triggering a phone keyboard.
   notes.querySelector("summary").focus({preventScroll:true});
   const header=$("mobile-sheet-title").parentNode;
   mobileSheet.scrollTop=notes.getBoundingClientRect().top-mobileSheet.getBoundingClientRect().top-header.offsetHeight;
 }
}
for(const mode of ["layers","inspect","notes"])$("mobile-"+mode).addEventListener("click",()=>openMobilePanel(mode));
$("mobile-sheet-close").addEventListener("click",closeMobilePanel);
mobileSheet.addEventListener("close",restoreMobilePanels);
// Do not dismiss a sheet on the trailing click of the map tap that opened it.
mobileSheet.addEventListener("pointerdown",e=>{backdropPress=e.target===mobileSheet;});
mobileSheet.addEventListener("click",e=>{
 if(backdropPress&&e.target===mobileSheet)closeMobilePanel();
 backdropPress=false;
});
mobileLayout.addEventListener("change",()=>{if(!mobileLayout.matches)closeMobilePanel();});
function fit(){if(!data)return;const [w,s,e,n]=data.bounds,width=canvas.clientWidth,height=canvas.clientHeight;if(!width||!height)return;scale=Math.min((width-80)/Math.max(e-w,.001),(height-80)/Math.max(n-s,.001));scale=Math.max(.0000001,scale);fitScale=scale;ox=width/2-(w+e)/2*scale;oy=height/2-(s+n)/2*scale;draw();}
// Allow only the official GUGiK standard orthophoto (no configurable proxy).
const ORTHO_ENDPOINT="https://mapy.geoportal.gov.pl/wss/service/PZGIK/ORTO/WMS/StandardResolution";
const ORTHO_EPSG=new Set([2180,2176,2177,2178,2179]);
const ortho={enabled:false,timer:null,pending:null,key:null,frame:null};
function orthoRequest(bounds,epsg,{width,height,scale,ox,oy}){
 if(!ORTHO_EPSG.has(epsg)||!Array.isArray(bounds)||bounds.length!==4||
    !bounds.every(value=>Number.isFinite(value)&&Math.abs(value)<=1e8)||
    ![width,height,scale,ox,oy].every(Number.isFinite)||width<=0||height<=0||scale<=0)return null;
 // GEO-MAP/Viewer coordinates are easting and *negative* northing.
 // WMS 1.1.1 BBOX is west, south, east, north, including for PL-2000.
 const pad=(v,lower)=>Math[lower?"ceil":"floor"](v*10000)/10000;
 const l=pad(Math.max(bounds[0],-ox/scale),true),t=pad(Math.max(bounds[1],-oy/scale),true);
 const r=pad(Math.min(bounds[2],(width-ox)/scale),false),b=pad(Math.min(bounds[3],(height-oy)/scale),false);
 const dx=r-l,dy=b-t;
 if(dx<.10||dy<.10||dx>250000||dy>250000)return null;
 const pixelsWide=dx*scale,pixelsTall=dy*scale;
 if(Math.min(pixelsWide,pixelsTall)<2)return null;
 const density=Math.min(1,1280/Math.max(pixelsWide,pixelsTall));
 const w=Math.max(64,Math.round(pixelsWide*density)),h=Math.max(64,Math.round(pixelsTall*density));
 const url=new URL(ORTHO_ENDPOINT);
 url.search=new URLSearchParams({SERVICE:"WMS",VERSION:"1.1.1",REQUEST:"GetMap",
   LAYERS:"Raster",STYLES:"",SRS:"EPSG:"+epsg,BBOX:[l,-b,r,-t].join(","),
   WIDTH:String(w),HEIGHT:String(h),FORMAT:"image/jpeg",TRANSPARENT:"FALSE"});
 return {href:url.href,bounds:[l,t,r,b]};
}
function clearOrthoPending(){
 if(!ortho.pending)return;
 const {image,deadline}=ortho.pending;
 clearTimeout(deadline);
 image.onload=null;image.onerror=null;image.removeAttribute("src");
 ortho.pending=null;
}
function resetOrthophoto(){
 clearTimeout(ortho.timer);clearOrthoPending();
 Object.assign(ortho,{enabled:false,timer:null,key:null,frame:null});
 const flag=$("orthophoto-enabled");
 flag.checked=false;flag.disabled=!ORTHO_EPSG.has(data?.orthoEpsg);
 $("orthophoto-panel").hidden=!data;
 $("orthophoto-status").hidden=true;
 $("orthophoto-info").textContent=flag.disabled
   ?"Ortofotomapa jest niedostępna. To udostępnienie nie zawiera potwierdzonego układu współrzędnych dla podkładu."
   :"Po włączeniu przeglądarka wysyła do GUGiK współrzędne widocznego fragmentu tej mapy. Nie wysyła linku, kodu dostępu, geometrii ani uwag.";
}
function reportOrthophoto(message){
 const status=$("orthophoto-status");
 if(status.textContent!==message)status.textContent=message;
}
function loadOrthoFrame(request){
 if(!ortho.enabled||ortho.key!==request.href)return;
 clearOrthoPending();
 const image=new Image();
 // This is a credential-free, referrer-free image request. No Share fields
 // are sent; only the bounds of the visible intersection with the snapshot.
 image.crossOrigin="anonymous";image.referrerPolicy="no-referrer";
 function finish(success) {
   if(!ortho.enabled||ortho.pending?.image!==image)return;
   clearTimeout(ortho.pending.deadline);
   ortho.pending=null;image.onload=null;image.onerror=null;
   if(!success)image.removeAttribute("src");
   if(ortho.key!==request.href)return;
   if(success)ortho.frame={image,bounds:request.bounds};
   reportOrthophoto(success?"Ortofotomapa: Geoportal · GUGiK":
     ortho.frame?"Brak nowego zdjęcia · Geoportal GUGiK":"Ortofotomapa niedostępna · Geoportal");
   draw();
 }
 const deadline=setTimeout(()=>finish(false),12000);
 ortho.pending={image,deadline};
 image.onload=()=>finish(true);image.onerror=()=>finish(false);
 image.src=request.href;
}
function drawOrthophoto(){
 if(!ortho.enabled)return false;
 const request=orthoRequest(data?.bounds,data?.orthoEpsg,{width:canvas.clientWidth,height:canvas.clientHeight,scale,ox,oy});
 const key=request?.href??null;
 if(key!==ortho.key){
   ortho.key=key;clearTimeout(ortho.timer);
   clearOrthoPending();
   // Retry a failed viewport only after the visitor changes the view or
   // re-enables; do not loop when an unavailable WMS redraws the vectors.
   if(request){
     reportOrthophoto("Pobieranie ortofotomapy · Geoportal");
     ortho.timer=setTimeout(()=>loadOrthoFrame(request),250);
   }else{
     reportOrthophoto("Przybliż lub wróć nad obszar udostępnionej mapy");
   }
 }
 if(!request||!ortho.frame)return false;
 const {image,bounds:[l,t,r,b]}=ortho.frame;
 const [x,y]=point([l,t]),[x2,y2]=point([r,b]);
 if(x2<=0||y2<=0||x>=canvas.clientWidth||y>=canvas.clientHeight)return false;
 ctx.drawImage(image,x,y,x2-x,y2-y);
 return true;
}
$("orthophoto-enabled").addEventListener("change",event=>{
 const checked=event.currentTarget.checked;
 resetOrthophoto();
 if(checked&&ORTHO_EPSG.has(data?.orthoEpsg)){
   ortho.enabled=true;event.currentTarget.checked=true;
   $("orthophoto-status").hidden=false;
   reportOrthophoto("Przybliż lub wróć nad obszar udostępnionej mapy");
 }
 draw();
});
function path(feature){ctx.beginPath();for(const ring of feature.geometry){ring.forEach((p,i)=>{const [x,y]=point(p);if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);});if(feature.closed)ctx.closePath();}}
// Same world-height calibration and default sizes as the GeoStudio editor.
const labelMeterPerPixel=2500*.0254/96;
function labelPixels(base){
 return Math.min(96,base*labelMeterPerPixel*scale);
}
function compartmentMetrics(){
 const size=labelPixels(24);
 return {size,font:"bold "+size+"px Times New Roman, serif",maxWidth:size*8};
}
// Labels compete in screen space, independent of geometry drawing order.
function captionGrid(){
 const cells=new Map(),cell=48;
 function visit(box,fn){
   for(let y=Math.floor(box[1]/cell);y<=Math.floor(box[3]/cell);y++)
    for(let x=Math.floor(box[0]/cell);x<=Math.floor(box[2]/cell);x++)
     if(fn(x+":"+y))return true;
   return false;
 }
 return {
   add(box){visit(box,key=>{if(!cells.has(key))cells.set(key,[]);cells.get(key).push(box);});},
   intersects(box){return visit(box,key=>(cells.get(key)||[]).some(b=>
     box[0]<b[2]&&box[2]>b[0]&&box[1]<b[3]&&box[3]>b[1]));},
 };
}
function captionBox(x,y,width,size,pad=size*.22){
 return [x-width/2-pad,y-size*.62-pad,x+width/2+pad,y+size*.62+pad];
}
function labelPointInParcel(x,y,rings){
 let inside=false;
 for(const ring of rings)for(let i=0,j=ring.length-1;i<ring.length;j=i++){
   const [ax,ay]=ring[j],[bx,by]=ring[i];
   if((ay>y)!==(by>y)&&x<(bx-ax)*(y-ay)/(by-ay)+ax)inside=!inside;
 }
 return inside;
}
function parcelCrossSection(rings,alongY,constant,near){
 const axis=alongY?1:0,cross=1-axis,hits=[];
 for(const ring of rings)for(let i=0,j=ring.length-1;i<ring.length;j=i++){
   const a=ring[j],b=ring[i];
   if((a[axis]>constant)===(b[axis]>constant))continue;
   hits.push(a[cross]+(b[cross]-a[cross])*(constant-a[axis])/(b[axis]-a[axis]));
 }
 hits.sort((a,b)=>a-b);
 let result=null,dist=Infinity;
 for(let i=0;i+1<hits.length;i+=2){
   if(hits[i]===hits[i+1])continue;
   const mid=(hits[i]+hits[i+1])/2,d=Math.abs(mid-near);
   if(d<dist){dist=d;result=mid;}
 }
 return result;
}
function drawParcelNumbers(parcels,occupied){
 if(!parcels.length)return;
 const size=labelPixels(12);
 ctx.save();
 ctx.font="400 "+size+"px Segoe UI, sans-serif";ctx.textAlign="center";ctx.textBaseline="middle";
 ctx.lineWidth=size*.14;ctx.strokeStyle="#fff";ctx.fillStyle="#4a5056";
 for(const selectedPass of [true,false])for(const {idx,text,box,geometry} of parcels){
   if(selection.has(idx)!==selectedPass)continue;
   const [l,t,r,b]=box,w=ctx.measureText(text).width;
   const margin=w/2+size*.22;
   const xmin=Math.max(l,margin),xmax=Math.min(r,canvas.clientWidth-margin);
   const ymin=Math.max(t,size),ymax=Math.min(b,canvas.clientHeight-size);
   if(xmin>xmax||ymin>ymax)continue;
   const x0=Math.max(xmin,Math.min(xmax,(l+r)/2)),y0=Math.max(ymin,Math.min(ymax,(t+b)/2));
   const alongY=(b-t)>=(r-l);
   // Stagger narrow neighboring parcels along their length. Hide any label
   // that cannot still point to its own polygon without touching another.
   for(const axis of [alongY,!alongY]){
     const step=axis?size*1.72:w+size*.5;
     let placed=false;
     for(const offset of [0,1,-1,2,-2,3,-3,4,-4,5,-5]){
       let x=x0+(axis?0:offset*step),y=y0+(axis?offset*step:0);
       if(x<xmin||x>xmax||y<ymin||y>ymax)continue;
       let candidate=captionBox(x,y,w,size);
       if(occupied.intersects(candidate)||!labelPointInParcel((x-ox)/scale,(y-oy)/scale,geometry)){
         // Follow slanted parcels by finding an interior interval at this offset.
         const cross=parcelCrossSection(geometry,axis,axis?(y-oy)/scale:(x-ox)/scale,
             axis?(x-ox)/scale:(y-oy)/scale);
         if(cross===null)continue;
         if(axis)x=cross*scale+ox;else y=cross*scale+oy;
         candidate=captionBox(x,y,w,size);
         if(x<xmin||x>xmax||y<ymin||y>ymax||occupied.intersects(candidate))continue;
       }
       occupied.add(candidate);
       ctx.strokeText(text,x,y);ctx.fillText(text,x,y);placed=true;break;
     }
     if(placed)break;
   }
 }
 ctx.restore();
}
function drawCompartmentCaptions(captions,occupied){
 const {size,font,maxWidth}=compartmentMetrics();
 if(!captions.length||size<4)return;
 ctx.save();
 ctx.font=font;ctx.textAlign="center";ctx.textBaseline="middle";
 ctx.lineJoin="round";ctx.lineWidth=size*.21;ctx.strokeStyle="#fff";
 for(const [idx,caption] of captions){
   const [x,y]=point(caption.anchor);
   if(x<-maxWidth/2||x>canvas.clientWidth+maxWidth/2||
      y<-size||y>canvas.clientHeight+size)continue;
   ctx.fillStyle=selection.has(idx)?"#a84c00":"#111111";
   ctx.strokeText(caption.text,x,y,maxWidth);
   ctx.fillText(caption.text,x,y,maxWidth);
   occupied.add(captionBox(x,y,Math.min(maxWidth,ctx.measureText(caption.text).width),size));
 }
 ctx.restore();
}
function draw(){
 if(!canvas.width)return;ctx.clearRect(0,0,canvas.clientWidth,canvas.clientHeight);ctx.fillStyle="#f8fafc";ctx.fillRect(0,0,canvas.clientWidth,canvas.clientHeight);
 const underlay=drawOrthophoto();
 const search=$("search").value.trim().toLocaleLowerCase("pl-PL"),captions=[],parcelCaptions=[],otherCaptions=[];
 // Snapshot stroke widths are CSS pixels at the initial fit. Thin both the
 // stroke and dashes when zooming out, but cap growth on extreme zoom-in.
 const strokeZoom=Math.min(1.75,scale/fitScale);
 const captionSize={division:labelPixels(16),parcel:labelPixels(12),landUse:labelPixels(11)};
 ctx.lineJoin="round";ctx.lineCap="round";
 for(const [idx,f] of features.entries()){
  if(!visible.has(f.layer))continue;
  const match=!search||Object.values(f.fields).some(v=>String(v).toLocaleLowerCase("pl-PL").includes(search));
  if(f.caption){if(match)captions.push([idx,f.caption]);continue;}
  ctx.globalAlpha=search&&!match?.16:1;path(f);
  if(f.closed&&f.style.fill&&f.style.opacity>0){ctx.fillStyle=f.style.fill;ctx.globalAlpha=(search&&!match?.12:1)*(underlay?Math.min(.4,f.style.opacity):f.style.opacity);ctx.fill("evenodd");ctx.globalAlpha=search&&!match?.16:1;}
  const width=f.style.strokeWidth*strokeZoom;
  if(width>=.12){
   ctx.strokeStyle=f.style.stroke;ctx.lineWidth=width;
   ctx.setLineDash(f.style.dash.map(d=>d*strokeZoom));ctx.stroke();ctx.setLineDash([]);
  }
  const label=String(f.fields[f.code==="5310"?"A1":f.code==="6900"?"TX":"A2"]||"").slice(0,40);
  const isDivision=f.code==="5310";
  const size=isDivision?captionSize.division:f.code==="5216"?captionSize.parcel:captionSize.landUse;
  if(match&&label&&size>=4&&f.closed&&f.geometry[0]?.length>2){
    let left=Infinity,right=-Infinity,bottom=Infinity,top=-Infinity;
    for(const [x,y] of f.geometry[0]){
      left=Math.min(left,x);right=Math.max(right,x);bottom=Math.min(bottom,y);top=Math.max(top,y);
    }
    const [l,t]=point([left,bottom]),[r,b]=point([right,top]);
    const widthPx=r-l,heightPx=b-t;
    if(f.code==="5216"){
      if(r>=0&&b>=0&&l<=canvas.clientWidth&&t<=canvas.clientHeight&&
         Math.max(widthPx,heightPx)>=size*1.8&&Math.min(widthPx,heightPx)>=1){
        parcelCaptions.push({idx,text:label,box:[l,t,r,b],geometry:f.geometry});
      }
    }else if(widthPx>=size*2&&heightPx>=size*1.15){
      const x=(l+r)/2,y=(t+b)/2,maxWidth=Math.min(widthPx*.9,size*10);
      if(x<-maxWidth/2||x>canvas.clientWidth+maxWidth/2||y<-size||y>canvas.clientHeight+size)continue;
      otherCaptions.push({text:label,x,y,size,maxWidth,isDivision});
    }
  }
 }
 ctx.globalAlpha=1;
 for(const index of selection){
  const f=features[index];if(!f||!visible.has(f.layer)||f.caption)continue;path(f);ctx.setLineDash([]);
  if(f.closed){ctx.fillStyle="rgba(255,183,0,.24)";ctx.fill("evenodd");}
  ctx.strokeStyle="#e78a17";ctx.lineWidth=Math.max(.75,3*strokeZoom);ctx.stroke();
 }
 const occupied=captionGrid();
 ctx.save();ctx.textAlign="center";ctx.textBaseline="middle";ctx.strokeStyle="#fff";
 for(const {text,x,y,size,maxWidth,isDivision} of otherCaptions){
   ctx.font=(isDivision?"700 ":"600 ")+size+"px Segoe UI, sans-serif";ctx.lineWidth=size*.22;
   ctx.fillStyle=isDivision?"#b91c1c":"#173150";
   ctx.strokeText(text,x,y,maxWidth);ctx.fillText(text,x,y,maxWidth);
   occupied.add(captionBox(x,y,Math.min(maxWidth,ctx.measureText(text).width),size));
 }
 ctx.restore();
 drawCompartmentCaptions(captions,occupied);
 if(focusPin)occupied.add(captionBox(...point(focusPin),22,20,2));
 for(const pin of pins)occupied.add(captionBox(...point(pin),18,16,2));
 drawParcelNumbers(parcelCaptions,occupied);
 if(focusPin){
   const [x,y]=point(focusPin);ctx.beginPath();ctx.arc(x,y,11,0,Math.PI*2);
   ctx.fillStyle="#a21caf";ctx.fill();ctx.strokeStyle="#fff";ctx.lineWidth=2;ctx.stroke();
 }
 for(const [i,p] of pins.entries()){const [x,y]=point(p);ctx.beginPath();ctx.arc(x,y,9,0,Math.PI*2);ctx.fillStyle="#2563eb";ctx.fill();ctx.strokeStyle="#fff";ctx.lineWidth=2;ctx.stroke();ctx.fillStyle="#fff";ctx.font="bold 10px sans-serif";ctx.textAlign="center";ctx.textBaseline="middle";ctx.fillText(String(i+1),x,y);}
}
function renderLayers(){
 const list=$("layers");list.replaceChildren();
 const counts=new Map();
 for(const f of features)counts.set(f.layer,(counts.get(f.layer)||0)+1);
 for(const [layer,color] of Object.entries(layerCatalog)){
   if(!counts.has(layer))continue;
   const label=document.createElement("label"),check=document.createElement("input");
   const swatch=document.createElement("span"),name=document.createElement("span"),count=document.createElement("span");
   check.type="checkbox";check.checked=visible.has(layer);
   check.addEventListener("change",()=>{
     if(check.checked)visible.add(layer);else visible.delete(layer);
     for(const i of selection)if(!visible.has(features[i].layer))selection.delete(i);
     inspect([...selection].at(-1)??null,true);
   });
   swatch.className="viewer-layer-swatch";swatch.style.backgroundColor=color;swatch.setAttribute("aria-hidden","true");
   name.className="viewer-layer-name";name.textContent=layer;
   count.className="viewer-layer-count";count.textContent=fmt(counts.get(layer),0);
   label.append(check,swatch,name,count);list.append(label);
 }
}
function hitTest(x,y){
 // Prefer nearby outlines, then the smallest containing polygon. This makes
 // nested parcels and land-use areas independently selectable.
 let edge=null, distance=7, inside=null, area=Infinity;
 let compartment;
 for(let i=features.length-1;i>=0;i--){
  const f=features[i];if(!visible.has(f.layer))continue;
  if(f.caption){
    const search=$("search").value.trim().toLocaleLowerCase("pl-PL");
    if(search&&!Object.values(f.fields).some(v=>String(v).toLocaleLowerCase("pl-PL").includes(search)))continue;
    const {size,font,maxWidth}=compartment??=compartmentMetrics();
    if(size<4)continue; // No hit target for a caption not drawn at this zoom.
    const [lx,ly]=point(f.caption.anchor);
    if(Math.abs(y-ly)>size*.65+3||Math.abs(x-lx)>maxWidth/2+3)continue;
    ctx.save();ctx.font=font;
    const half=Math.min(maxWidth,ctx.measureText(f.caption.text).width)/2+3;
    ctx.restore();
    if(Math.abs(x-lx)<=half)return i;
    continue;
  }
  let contains=false;
  for(const ring of f.geometry){
   for(let j=0;j<ring.length;j++){
    if(!f.closed&&j===0)continue;
    const [ax,ay]=point(ring[(j+ring.length-1)%ring.length]),[bx,by]=point(ring[j]);
    const dx=bx-ax,dy=by-ay,len=dx*dx+dy*dy;
    const t=len?Math.max(0,Math.min(1,((x-ax)*dx+(y-ay)*dy)/len)):0;
    const d=Math.hypot(x-ax-t*dx,y-ay-t*dy);
    if(d<distance){distance=d;edge=i;}
    if(f.closed&&(ay>y)!==(by>y)&&x<(bx-ax)*(y-ay)/(by-ay)+ax)contains=!contains;
   }
  }
  if(contains&&(f.areaM2??Infinity)<area){area=f.areaM2??Infinity;inside=i;}
  else if(contains&&inside===null)inside=i;
 }
 return edge??inside;
}
function locationNote(note){
 const card=$("located-note-card");
 card.hidden=typeof note?.text!=="string";
 $("located-note-meta").textContent=card.hidden?"":[note.author,note.date,note.status].filter(Boolean).join(" · ");
 $("located-note-text").textContent=card.hidden?"":note.text;
}
function inspect(index,preserve=false){
 if(!preserve){selection.clear();if(index!==null)selection.add(index);locationNote(null);}
 selected=index;$("mobile-inspect").classList.toggle("has-selection",index!==null);updateGroup();const target=$("details");target.replaceChildren();
 if(index===null){
   const empty=document.createElement("p");empty.className="empty-detail";
   empty.textContent=focusPin?"Wskazano miejsce uwagi.":"Kliknij obiekt na mapie, aby zobaczyć jego dane.";
   target.append(empty);draw();return;
 }
 const f=features[index],h=document.createElement("h3");
 h.textContent=f.layer==="Użytki Leśne"?"Użytek leśny":
   ({"5216":"Działka","5214":"Linia obrębu","5220":"Użytek","5230":"Użytek","5310":"Wydzielenie","6900":"Numer oddziału"})[f.code];
 const badge=document.createElement("span");badge.className="object-code";badge.textContent=f.code;
 const heading=document.createElement("div");heading.className="object-heading";heading.append(h,badge);target.append(heading);
 const fields=document.createElement("dl");fields.className="object-fields";
 const row=(key,value,list=fields)=>{
   const k=document.createElement("dt"),v=document.createElement("dd");
   k.textContent=key;v.textContent=value;list.append(k,v);
 };
 if(f.areaM2!==null)row("Powierzchnia na mapie",fmt(f.areaM2/10000,4)+" ha");
 for(const [key,value] of Object.entries(f.fields)){
   if(["A1","A2","A3","A4","A5","A6","TX"].includes(key)&&typeof value==="string"&&value.trim())row(key==="TX"?"Opis":key,value);
 }
 if(fields.childElementCount)target.append(fields);
 if(f.registry){
   const inventory=document.createElement("dl");inventory.className="object-fields";
   for(const [key,name] of [["fieldM2","Powierzchnia"],["lsM2","Las"]]){
     const n=f.registry[key];if(Number.isFinite(n))row(name,fmt(n/10000,4)+" ha",inventory);
   }
   if(inventory.childElementCount){
     const label=document.createElement("h4");label.textContent="Ewidencja";target.append(label,inventory);
   }
 }
 draw();
}
function updateGroup(){
 updateNoteAnchors(selection.size>0&&selection.size<=20?"features":undefined);
 const count=selection.size;
 $("clear-selection").disabled=!count&&!focusPin;
 const summary=$("group-summary");summary.hidden=count<2;
 const total=[...selection].reduce((sum,i)=>sum+(features[i]?.areaM2??0),0);
 summary.textContent=count+" obiektów · "+fmt(total/10000,4)+" ha łącznie (bez odjęcia nakładek)";
}
function renderPins(){updateNoteAnchors();const list=$("pins");list.replaceChildren();$("clear-pins").hidden=!pins.length;pins.forEach((p,i)=>{const b=document.createElement("button");b.type="button";b.textContent="Usuń pinezkę "+(i+1);b.addEventListener("click",()=>{const prior=$("note-anchor").value;pins.splice(i,1);renderPins();if(prior.startsWith("pin:")){const index=Number(prior.slice(4));updateNoteAnchors(index===i?"":("pin:"+(index>i?index-1:index)));}draw();});list.append(b);});}
function focusNote(anchor){
 if(!data||!anchor)return false;
 const width=canvas.clientWidth,height=canvas.clientHeight;
 if(width<60||height<60)return false;
 const indices=anchor.kind==="features"&&Array.isArray(anchor.items)
   ? anchor.items.slice(0,20).map(item=>item.index).filter(i=>Number.isSafeInteger(i)&&i>=0&&features[i]) : [];
 const pin=anchor.kind==="pin"&&Array.isArray(anchor.point)&&anchor.point.length===2&&anchor.point.every(Number.isFinite)?anchor.point:null;
 if(!pin&&!indices.length)return false;
 let left=Infinity,top=Infinity,right=-Infinity,bottom=-Infinity;
 if(pin){left=right=pin[0];top=bottom=pin[1];}
 for(const i of indices){
   for(const ring of features[i].geometry)for(const [x,y] of ring){
     left=Math.min(left,x);top=Math.min(top,y);right=Math.max(right,x);bottom=Math.max(bottom,y);
   }
 }
 if(![left,right,top,bottom].every(Number.isFinite))return false;
 const pad=Math.min(60,width/5,height/5);
 const before=scale;
 const zoom=Math.min((width-2*pad)/Math.max(right-left,.01),(height-2*pad)/Math.max(bottom-top,.01));
 scale=Math.min(1e8,Math.max(1e-8,pin?Math.max(before,Math.min(zoom,before*3)):zoom));
 ox=width/2-(left+right)/2*scale;oy=height/2-(top+bottom)/2*scale;
 focusPin=pin;selection.clear();
 for(const i of indices){selection.add(i);visible.add(features[i].layer);}
 renderLayers();
 inspect(indices.at(-1)??null,true);return true;
}
async function guestRequest(method,payload){
 const thread=guestThread;
 if(!thread)return null;
 const [id,key]=thread;
 const options={method,credentials:"omit",cache:"no-store",headers:{"X-GeoStudio-Thread-Key":key,...accessHeaders()}};
 if(payload){options.headers["Content-Type"]="application/json";options.body=JSON.stringify(payload);}
 const r=await fetch("/api/public/"+encodeURIComponent(shareId)+"/notes/"+id,options);
 const body=await r.json().catch(()=>({}));
 if(!r.ok)throw Error(body.detail||"Prywatny wątek jest niedostępny.");
 return thread===guestThread?body:null;
}
async function refreshGuestThread(){
 if(!guestThread)return;
 const status=$("guest-thread-feedback"), messages=$("guest-thread-messages");
 const button=$("guest-thread-refresh");
 button.disabled=true;
 try{
   const data=await guestRequest("GET");
   if(!data)return;
   messages.replaceChildren();
   const add=(author,text,role)=>{
     const entry=document.createElement("article"), title=document.createElement("strong"), body=document.createElement("p");
     entry.className=role==="owner"?"thread-message thread-owner":"thread-message";
     title.textContent=author;body.textContent=text;entry.append(title,body);messages.append(entry);
   };
   add(data.note.author,data.note.text);
   for(const r of data.replies||[])add(r.role==="owner"?"Właściciel mapy":"Ty",r.text,r.role);
   guestAnchor=data.note.anchor;
   $("guest-thread-locate").disabled=false;
   $("guest-reply-form").hidden=!data.canReply;
   status.textContent="";
 }catch(e){status.textContent=e.message;$("guest-reply-form").hidden=true;}
 finally{button.disabled=false;}
}
function setGuestThread(pair,open=false){
 const match=threadPattern.exec(pair);
 if(!shareId||!match)return;
 guestThread=match.slice(1);
 const url=new URL(location.href);
 url.hash="watek="+match[0];
 $("guest-thread-link").value=url.href;
 $("guest-thread-open").hidden=false;
 if(open&&!$("guest-thread").open)$("guest-thread").showModal();
 try{
   sessionStorage.setItem(guestSlot(),match[0]);
   if(location.hash.startsWith("#watek="))history.replaceState(null,"",location.pathname+location.search);
 }catch(_){}
 void refreshGuestThread();
}
$("guest-thread-open").addEventListener("click",()=>{
 if(!guestThread)return;
 $("guest-thread").showModal();void refreshGuestThread();
});
$("guest-thread-close").addEventListener("click",()=>$("guest-thread").close());
$("guest-thread-refresh").addEventListener("click",()=>refreshGuestThread());
$("guest-thread-copy").addEventListener("click",async()=>{
 const link=$("guest-thread-link"),feedback=$("guest-thread-feedback");
 try{await navigator.clipboard.writeText(link.value);feedback.textContent="Prywatny link skopiowany.";}
 catch(_){link.focus();link.select();feedback.textContent="Skopiuj zaznaczony link.";}
});
$("guest-thread-locate").addEventListener("click",()=>{
 if(guestAnchor){$("guest-thread").close();requestAnimationFrame(()=>focusNote(guestAnchor));}
});
$("guest-reply-form").addEventListener("submit",async e=>{
 e.preventDefault();
 const input=$("guest-reply-text"),button=$("guest-reply-submit"),text=input.value.trim(),status=$("guest-thread-feedback");
 if(!text||button.disabled)return;
 button.disabled=true;
 try{
   if(await guestRequest("POST",{text})){input.value="";await refreshGuestThread();}
 }catch(err){status.textContent=err.message;}
 finally{button.disabled=false;}
});
function updateNoteAnchors(preferred){
 if(!notesEnabled)return;
 const target=$("note-anchor"),value=preferred??target.value;
 target.replaceChildren();
 const add=(key,label)=>{const option=document.createElement("option");option.value=key;option.textContent=label;target.append(option);};
 add("",selection.size>20?"Zaznacz najwyżej 20 obiektów":"Wybierz miejsce na mapie");
 if(selection.size>0&&selection.size<=20)add("features","Zaznaczenie: "+selection.size+" obiektów");
 pins.forEach((p,i)=>add("pin:"+i,"Pinezka "+(i+1)));

 if([...target.options].some(o=>o.value===value))target.value=value;
}
$("note-form").addEventListener("submit",async event=>{
 event.preventDefault();
 if(!notesEnabled||!shareId)return;
 const selectedAnchor=$("note-anchor").value;
 const anchor=selectedAnchor==="features"?{kind:"features",indices:[...selection]}:
   selectedAnchor.startsWith("pin:")?{kind:"pin",point:pins[Number(selectedAnchor.slice(4))]}:null;
 if(!anchor)return;
 const submit=$("note-submit"),feedback=$("note-feedback"),input=$("note-text");
 if(submit.disabled)return;
 const text=input.value,author=$("note-author").value;
 submit.disabled=true;
 feedback.textContent="Wysyłanie uwagi…";
 try{
   const response=await fetch("/api/public/"+encodeURIComponent(shareId)+"/notes",{
     method:"POST",credentials:"omit",cache:"no-store",headers:{"Content-Type":"application/json",...accessHeaders()},
     body:JSON.stringify({author,text,anchor})
   });
   const result=await response.json().catch(()=>({}));
   if(!response.ok)throw Error(result.detail||"Nie udało się zapisać uwagi.");
   if(input.value===text)input.value="";
   feedback.textContent="Uwaga została zapisana i jest dostępna dla autora mapy.";
   if(result.guestKey){
     setGuestThread(result.id+"."+result.guestKey);
     feedback.textContent+=" Odpowiedzi znajdziesz u góry w „Prywatnym wątku”.";
   }
 }catch(e){feedback.textContent=e.message||"Nie udało się wysłać uwagi.";}
 finally{submit.disabled=false;}
});
function setPinMode(value){pinMode=value;$("pin-mode").setAttribute("aria-pressed",String(value));canvas.style.cursor=value?"crosshair":"grab";$("mobile-pin-hint").hidden=!value;}
function load(input,displayName){const clean=validate(input);data=input;resetOrthophoto();features=clean;visible=new Set(features.map(f=>f.layer));selected=null;selection.clear();focusPin=null;pins=[];renderPins();setPinMode(false);$("search").value="";renderLayers();$("summary").textContent=features.length+" obiektów";const title=(displayName||(typeof data.name==="string"?data.name:"Mapa")).slice(0,100);document.title=title+" · GeoStudio Viewer";$("status").textContent=title+" · "+features.length+" obiektów";fit();inspect(null);}
$("open").addEventListener("click",()=>$("file").click());
$("file").addEventListener("change",async()=>{const file=$("file").files[0];if(!file)return;try{if(file.size>50*1024*1024)throw Error("Plik przekracza 50 MB.");load(JSON.parse(await file.text()));}catch(e){alert(e.message);}finally{$("file").value="";}});
$("pin-mode").addEventListener("click",()=>{setPinMode(!pinMode);if(pinMode&&mobileLayout.matches)closeMobilePanel();});
$("mobile-pin-hint").addEventListener("click",()=>setPinMode(false));
$("clear-pins").addEventListener("click",()=>{pins=[];renderPins();draw();});
$("clear-selection").addEventListener("click",()=>{focusPin=null;inspect(null);});
$("search").addEventListener("input",draw);$("fit").addEventListener("click",fit);
function zoomAt(mult,x,y){const old=scale;scale=Math.min(1e8,Math.max(1e-8,scale*mult));ox=x-(x-ox)*scale/old;oy=y-(y-oy)*scale/old;draw();}
$("zoom-in").addEventListener("click",()=>zoomAt(1.3,canvas.clientWidth/2,canvas.clientHeight/2));
$("zoom-out").addEventListener("click",()=>zoomAt(1/1.3,canvas.clientWidth/2,canvas.clientHeight/2));
canvas.addEventListener("wheel",e=>{e.preventDefault();const r=canvas.getBoundingClientRect();zoomAt(e.deltaY<0?1.12:1/1.12,e.clientX-r.left,e.clientY-r.top);},{passive:false});
$("mobile-fit").addEventListener("click",fit);
$("mobile-zoom-in").addEventListener("click",()=>$("zoom-in").click());
$("mobile-zoom-out").addEventListener("click",()=>$("zoom-out").click());
const pointers=new Map();
let gesture=null;
function canvasPoint(event){
 const rect=canvas.getBoundingClientRect();
 return {x:event.clientX-rect.left,y:event.clientY-rect.top};
}
function beginGesture(tap=false){
 const active=[...pointers.values()];
 if(active.length>=2){
   const [a,b]=active;
   const x=(a.x+b.x)/2,y=(a.y+b.y)/2;
   gesture={kind:"pinch",distance:Math.max(1,Math.hypot(a.x-b.x,a.y-b.y)),
      anchorX:(x-ox)/scale,anchorY:(y-oy)/scale,scale};
 }else if(active.length){
   gesture={kind:"pan",...active[0],ox,oy,tap};
 }else gesture=null;
}
canvas.addEventListener("pointerdown",e=>{
 if(e.pointerType==="mouse"&&e.button!==0)return;
 canvas.setPointerCapture(e.pointerId);
 pointers.set(e.pointerId,canvasPoint(e));beginGesture(pointers.size===1);
});
canvas.addEventListener("pointermove",e=>{
 if(!pointers.has(e.pointerId)||!gesture)return;
 const p=canvasPoint(e);pointers.set(e.pointerId,p);
 if(gesture.kind==="pinch"){
   const [a,b]=pointers.values();
   const x=(a.x+b.x)/2,y=(a.y+b.y)/2;
   scale=Math.min(1e8,Math.max(1e-8,gesture.scale*Math.max(1,Math.hypot(a.x-b.x,a.y-b.y))/gesture.distance));
   ox=x-gesture.anchorX*scale;oy=y-gesture.anchorY*scale;
 }else{
   const dx=p.x-gesture.x,dy=p.y-gesture.y;
   if(gesture.tap&&Math.hypot(dx,dy)<=4)return;
   gesture.tap=false;ox=gesture.ox+dx;oy=gesture.oy+dy;
 }
 draw();
});
function endPointer(e,allowTap){
 if(!pointers.has(e.pointerId))return;
 const {x,y}=canvasPoint(e);
 const tap=allowTap&&pointers.size===1&&gesture?.kind==="pan"&&gesture.tap&&
   Math.hypot(x-gesture.x,y-gesture.y)<=4;
 pointers.delete(e.pointerId);beginGesture();
 if(!tap)return;
 if(pinMode&&data){
   if(pins.length<100){
     pins.push([(x-ox)/scale,(y-oy)/scale]);
     renderPins();updateNoteAnchors("pin:"+(pins.length-1));
   }
   setPinMode(false);draw();return;
 }
 const index=hitTest(x,y);
 if(e.ctrlKey||e.metaKey||$("group-mode").checked){
   if(index!==null){if(selection.has(index))selection.delete(index);else selection.add(index);}
   inspect([...selection].at(-1)??null,true);
 }else{
   inspect(index);
   if(index!==null&&mobileLayout.matches)openMobilePanel("inspect");
 }
}
canvas.addEventListener("pointerup",e=>endPointer(e,true));
canvas.addEventListener("pointercancel",e=>endPointer(e,false));
canvas.addEventListener("lostpointercapture",e=>endPointer(e,false));
window.addEventListener("keydown",e=>{if(e.key==="Escape"&&!mobileSheet.open&&!$("guest-thread").open){setPinMode(false);focusPin=null;inspect(null);}});

window.addEventListener("message",event=>{
  // The local preview frame has an opaque sandbox origin. Only the GeoStudio
  // parent on loopback may supply its in-memory snapshot; the public viewer
  // accepts only the Cloudflare /api/public/{id} response.
  if(shareId||event.source!==window.parent||
     !["127.0.0.1","localhost"].includes(location.hostname)||
     !/^http:\/\/(?:127\.0\.0\.1|localhost):\d+$/.test(event.origin)||
     event.data?.type!=="geostudio-local-share-preview")return;
  try{
    load(event.data.snapshot);
    if(event.data.anchor&&!focusNote(event.data.anchor))
      $("status").textContent="Podgląd mapy otwarty, ale miejsca uwagi nie można wskazać.";
    locationNote(event.data.note);
  }catch(e){$("status").textContent=e.message;}
});
window.addEventListener("hashchange",()=>{
 if(shareId&&notesEnabled&&location.hash.startsWith("#watek="))setGuestThread(location.hash.slice(7),true);
});
window.addEventListener("resize",resize);new ResizeObserver(resize).observe(canvas);resize();
async function loadSharedMap(enteringCode=false){
 const feedback=$("map-access-feedback"),form=$("map-access-form"),button=$("map-access-submit");
 button.disabled=true;
 try{
   const response=await fetch("/api/public/"+encodeURIComponent(shareId),
     {credentials:"omit",cache:"no-store",headers:accessHeaders()});
   if(response.status===403){
     form.hidden=false;$("notes-section").hidden=true;$("mobile-notes").hidden=true;
     feedback.textContent=enteringCode?"Kod jest nieprawidłowy lub został zmieniony.":"Poproś właściciela mapy o kod.";
     $("map-access-input").focus();return;
   }
   if(!response.ok)throw Error(response.status===410?"Link wygasł lub został usunięty.":"Mapa jest niedostępna.");
   notesEnabled=response.headers.get("X-GeoStudio-Notes")==="1";
   let displayName="";
   try{displayName=decodeURIComponent(response.headers.get("X-GeoStudio-Map-Name")||"");}catch(_){}
   load(await response.json(),displayName);
   form.hidden=true;$("map-access-input").value="";feedback.textContent="";
   $("notes-section").hidden=!notesEnabled;$("mobile-notes").hidden=!notesEnabled;
   if(accessCode)try{sessionStorage.setItem(accessSlot(),accessCode);}catch(_){}
   if(notesEnabled){
     let pair=location.hash.startsWith("#watek=")?location.hash.slice(7):"";
     if(!pair)try{pair=sessionStorage.getItem(guestSlot())||"";}catch(_){}
     if(pair)setGuestThread(pair,location.hash.startsWith("#watek="));
   }
 }catch(e){$("status").textContent=e.message;$("summary").textContent=e.message;feedback.textContent=e.message;}
 finally{button.disabled=false;}
}
$("map-access-form").addEventListener("submit",e=>{
 e.preventDefault();
 if(!shareId||$("map-access-submit").disabled)return;
 const code=$("map-access-input").value.trim().toLowerCase();
 if(!/^[a-f0-9]{32}$/.test(code)){
   $("map-access-feedback").textContent="Wklej pełny kod otrzymany od właściciela.";return;
 }
 accessCode=code;void loadSharedMap(true);
});
if(shareId){
 $("open").hidden=true;try{accessCode=sessionStorage.getItem(accessSlot())||"";}catch(_){}
 void loadSharedMap();
}
})();
