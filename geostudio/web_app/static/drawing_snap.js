/* Precise, opt-in/out snapping for NEW drawing gestures.
   Coordinates are Canvas world units [easting Y, -northing X].
   Pure helper: no edits to stationary GEO-MAP P records.
   Exported for both Windows WebView2 and offline Node regression tests. */
(function (root, factory) {
  "use strict";
  const api=factory();
  if(typeof module==="object"&&module.exports) module.exports=api;
  else root.GeoStudioDrawingSnap=api;
})(typeof window==="object"?window:globalThis,function () {
  "use strict";
  function closestPointOnSegment(point,a,b) {
    const dx=b[0]-a[0],dy=b[1]-a[1],length=dx*dx+dy*dy;
    const t=length?Math.max(0,Math.min(1,
      ((point.x-a[0])*dx+(point.y-a[1])*dy)/length)):0;
    return {x:a[0]+t*dx,y:a[1]+t*dy};
  }
  // Finite segment crossing (including T junctions); collinear overlap
  // has no single intersection to snap to. Use local deltas for precision.
  function segmentIntersection(a,b,c,d) {
    const rx=b[0]-a[0],ry=b[1]-a[1],sx=d[0]-c[0],sy=d[1]-c[1];
    const det=rx*sy-ry*sx;
    if(!Number.isFinite(det)||Math.abs(det)<=1e-12*Math.hypot(rx,ry)*Math.hypot(sx,sy))return null;
    const dx=c[0]-a[0],dy=c[1]-a[1];
    const t=(dx*sy-dy*sx)/det,u=(dx*ry-dy*rx)/det;
    if(t< -1e-10||t>1+1e-10||u< -1e-10||u>1+1e-10)return null;
    return {x:a[0]+Math.max(0,Math.min(1,t))*rx,y:a[1]+Math.max(0,Math.min(1,t))*ry};
  }
  function snapPoint(world,features,options={}) {
    const scale=Number(options.scale);
    const noMatch={point:world,kind:null,code:null,targetId:null,distancePx:null};
    if(options.enabled===false||options.bypass||!Number.isFinite(scale)||
       scale<=0||!Number.isFinite(world?.x)||!Number.isFinite(world?.y))
      return noMatch;
    // Distances are *screen pixels*, not metres. A narrow capture radius
    // lets users digitize parallel lines just outside the target boundary.
    // Węzły łapią z większego promienia niż krawędzie: przy wkreślaniu
    // poligonu mysz łatwo uciekała z punktu zaczepienia.
    const vRadius=Math.max(1,Math.min(options.preferVertices?40:20,options.vertexPixels??14));
    const eRadius=Math.max(1,Math.min(12,options.edgePixels??7));
    const previous=options.previous?.kind==="węzeł"?options.previous:null;
    const releaseRadius=previous?Math.max(vRadius,Math.min(48,options.releasePixels??vRadius)):vRadius;
    const iRadius=options.intersections?Math.max(1,Math.min(32,options.intersectionPixels??20)):0;
    const search=Math.max(releaseRadius,eRadius,iRadius)/scale;
    let vertex=null,edge=null,sticky=null,intersection=null,featureCount=0,segments=0;
    const nearbySegments=[];
    const featureLimit=iRadius?512:120,segmentLimit=iRadius?30000:12000;
    for(const feature of features||[]) {
      if(feature.visible===false||!feature.geometry?.length)continue;
      const bbox=feature.bbox;
      if(bbox&&(world.x<bbox[0]-search||world.x>bbox[2]+search||
                world.y<bbox[1]-search||world.y>bbox[3]+search))continue;
      // Work is capped even on >100k-point MAP at very low zoom.
      if(++featureCount>featureLimit)break;
      for(const part of feature.geometry) {
        if(!Array.isArray(part)||!part.length)continue;
        const closes=feature.closed&&part.length>2&&
          (part[0][0]!==part.at(-1)[0]||part[0][1]!==part.at(-1)[1]);
        for(let i=0;i<part.length+(closes?1:0);i++) {
          if(++segments>segmentLimit)break;
          const p=part[i%part.length];
          if(!Array.isArray(p)||p.length<2||
             !Number.isFinite(p[0])||!Number.isFinite(p[1]))continue;
          const dist=Math.hypot(world.x-p[0],world.y-p[1])*scale;
          if(dist<=vRadius&&(!vertex||dist<vertex.distancePx))
            vertex={point:{x:p[0],y:p[1]},kind:"węzeł",code:feature.code,
                    targetId:feature.id,distancePx:dist};
          if(previous&&dist<=releaseRadius&&previous.point?.x===p[0]&&previous.point?.y===p[1])
            sticky={point:{x:p[0],y:p[1]},kind:"węzeł",code:feature.code,
                    targetId:feature.id,distancePx:dist};
          if(i===0)continue;
          const a=part[i-1];
          if(!Array.isArray(a)||a.length<2||!Number.isFinite(a[0])||!Number.isFinite(a[1]))continue;
          const q=closestPointOnSegment(world,a,p);
          const eDist=Math.hypot(world.x-q.x,world.y-q.y)*scale;
          if(iRadius&&eDist<=iRadius&&Math.hypot(p[0]-a[0],p[1]-a[1])>1e-9)
            nearbySegments.push({a,b:p,code:feature.code,id:feature.id,distancePx:eDist});
          if(eDist<=eRadius&&(!edge||eDist<edge.distancePx))
            edge={point:q,kind:"krawędź",code:feature.code,
                  targetId:feature.id,distancePx:eDist};
        }
        if(segments>segmentLimit)break;
      }
      if(segments>segmentLimit)break;
    }
    // Limit pair comparisons to the nearest 192 segments at crowded zooms.
    // Intersections are independent of GEO-MAP code and of existing P nodes.
    if(iRadius){
      nearbySegments.sort((a,b)=>a.distancePx-b.distancePx);
      const local=nearbySegments.slice(0,192);
      for(let i=0;i<local.length;i++)for(let j=i+1;j<local.length;j++){
        const a=local[i],b=local[j],point=segmentIntersection(a.a,a.b,b.a,b.b);
        if(!point)continue;
        const distancePx=Math.hypot(world.x-point.x,world.y-point.y)*scale;
        if(distancePx<=iRadius&&(!intersection||distancePx<intersection.distancePx)){
          intersection={point,kind:"przecięcie",code:[...new Set([a.code,b.code])].join(" / "),
                        targetId:a.id,distancePx};
        }
      }
      // A true vertex at the same location keeps its ordinary vertex marker.
      if(intersection&&(!vertex||intersection.distancePx+1.2<vertex.distancePx))return intersection;
    }
    // Auto tracing favours a nearby exact corner over an edge projection.
    // Keep it captured through small hand movements, but allow a clearly
    // closer node to take over. Free drawing retains the narrower old policy.
    if(options.preferVertices){
      if(sticky&&(!vertex||vertex.distancePx+6>=sticky.distancePx))return sticky;
      if(vertex)return vertex;
    }
    // Prefer an exact node only when similarly close to an edge. Otherwise
    // the drawn point would jump several pixels along the neighbor line.
    if(vertex&&(!edge||vertex.distancePx<=edge.distancePx+1.2))
      return vertex;
    return edge||vertex||noMatch;
  }
  // Work only with exact local 5310 boundary connections; endpoint
  // tolerance accommodates rounding of draft points, not joining gaps.
  const GRID_TOL=.0015, JOIN_TOL=1e-7;
  const length=(a,b)=>Math.hypot(a[0]-b[0],a[1]-b[1]);
  const xy=p=>({x:p[0],y:p[1]});
  const tuple=p=>[p.x,p.y];
  const bboxHits=(box,view)=>!box||(box[0]<=view[2]&&box[2]>=view[0]&&box[1]<=view[3]&&box[3]>=view[1]);
  const segmentBox=(a,b,pad=0)=>[Math.min(a[0],b[0])-pad,Math.min(a[1],b[1])-pad,
    Math.max(a[0],b[0])+pad,Math.max(a[1],b[1])+pad];
  const geometry=f=>f.nativeGeometry||f.geometry||[];
  function *ringEdges(part,closed) {
    for(let i=1;i<part.length;i++)if(length(part[i-1],part[i])>1e-9)yield [part[i-1],part[i]];
    if(closed&&part.length>2&&length(part[0],part.at(-1))>1e-9)yield [part.at(-1),part[0]];
  }
  function projection(p,a,b){return tuple(closestPointOnSegment(xy(p),a,b));}
  function follow5310(start,end,features,options={}) {
    const direct=length(start,end);
    if(!Number.isFinite(direct)||direct<=.003)return null;
    // Do not guess a long detour around a closed polygon. Explicit
    // Podążaj remains available for a deliberately chosen long path.
    const maxLength=direct*2.5;
    const search=segmentBox(start,end,direct*.8+GRID_TOL);
    const segments=[];
    for(const f of features||[]) {
      if(f.code!=="5310"||f.visible===false||!f.closed||
          (f.reversibleCutout&&!f.nativeGeometry)||!bboxHits(f.bbox,search))continue;
      for(const ring of geometry(f))for(const [a,b] of ringEdges(ring,true)){
        const box=segmentBox(a,b,JOIN_TOL);
        if(!bboxHits(box,search))continue;
        if(segments.length>=384)return null;
        segments.push({a,b,box,cuts:[a,b]});
      }
    }
    const nearest=p=>{
      let best=null,dist=Infinity;
      for(const s of segments){
        const q=projection(p,s.a,s.b),d=length(p,q);
        if(d<dist){best=q;dist=d;}
      }
      return dist<=GRID_TOL?best:null;
    };
    const from=nearest(start),to=nearest(end);
    if(!from||!to||length(from,to)<=JOIN_TOL)return null;
    function cut(s,p){
      if(bboxHits(s.box,[p[0],p[1],p[0],p[1]])&&length(p,projection(p,s.a,s.b))<=JOIN_TOL)
        s.cuts.push(p);
    }
    for(let i=0;i<segments.length;i++){
      const s=segments[i];cut(s,from);cut(s,to);
      for(let j=0;j<i;j++){
        const t=segments[j];
        if(!bboxHits(s.box,t.box))continue;
        const cross=segmentIntersection(s.a,s.b,t.a,t.b);
        if(cross){const p=tuple(cross);cut(s,p);cut(t,p);}
        cut(s,t.a);cut(s,t.b);cut(t,s.a);cut(t,s.b);
      }
    }
    const key=p=>p[0].toFixed(7)+","+p[1].toFixed(7);
    const nodes=new Map();
    function node(p){
      const k=key(p);
      if(!nodes.has(k))nodes.set(k,{key:k,p,edges:new Map(),dist:Infinity,prev:null});
      return nodes.get(k);
    }
    for(const s of segments){
      const cuts=s.cuts.sort((p,q)=>length(s.a,p)-length(s.a,q));
      for(let i=1;i<cuts.length;i++){
        const a=node(cuts[i-1]),b=node(cuts[i]),d=length(a.p,b.p);
        if(a===b||d<=JOIN_TOL)continue;
        a.edges.set(b.key,d);b.edges.set(a.key,d);
      }
    }
    const first=nodes.get(key(from)),last=nodes.get(key(to));
    if(!first||!last||first===last)return null;
    const heap=[];
    function push(n,d){
      let i=heap.length;const entry={n,d};heap.push(entry);
      while(i>0){const parent=(i-1)>>1;if(heap[parent].d<=d)break;
        heap[i]=heap[parent];i=parent;}
      heap[i]=entry;
    }
    function pop(){
      const top=heap[0],end=heap.pop();
      if(heap.length){let i=0;
        while(i*2+1<heap.length){let j=i*2+1;
          if(j+1<heap.length&&heap[j+1].d<heap[j].d)j++;
          if(heap[j].d>=end.d)break;
          heap[i]=heap[j];i=j;}
        heap[i]=end;
      }
      return top;
    }
    first.dist=0;push(first,0);
    while(heap.length){
      const {n,d}=pop();
      if(d!==n.dist)continue;
      if(d>maxLength)break;
      if(n===last)break;
      for(const [k,w] of n.edges){
        const next=nodes.get(k),nd=d+w;
        if(nd<next.dist&&nd<=maxLength){next.dist=nd;next.prev=n;push(next,nd);}
      }
    }
    if(!Number.isFinite(last.dist))return null;
    const route=[];
    for(let n=last;n;n=n.prev){
      route.push(n.p);
      if(route.length>500)return null;
    }
    route.reverse();
    if(route.length<2||route[0]!==first.p)return null;
    // Preserve clicked endpoints; intermediate native vertices are rounded
    // to the existing MAP grid only when transferred to the draft.
    route[0]=start;route[route.length-1]=end;
    const rounded=[];
    for(const p of route){
      const q=p.map(v=>Math.round(v*1000)/1000);
      if(!rounded.length||length(rounded.at(-1),q)>.0005)rounded.push(q);
    }
    if(rounded.length<2||rounded.length>(options.maxPoints??500))return null;
    return rounded;
  }

  // Even/odd ring parity supports holes and islands. The small boundary
  // tolerance avoids warning about millimetre-rounded shared edges.
  function pointLocation(p,rings){
    let inside=false;
    for(const ring of rings)for(const [a,b] of ringEdges(ring,true)){
      if(length(p,projection(p,a,b))<=GRID_TOL)return 0;
      if((a[1]>p[1])!==(b[1]>p[1])&&p[0]<(b[0]-a[0])*(p[1]-a[1])/(b[1]-a[1])+a[0])
        inside=!inside;
    }
    return inside?1:-1;
  }
  function segmentInterior(a,b,rings){
    const len=length(a,b);
    if(len<=GRID_TOL)return {inside:false,strict:false};
    const cuts=[0,1],box=segmentBox(a,b,GRID_TOL);
    let touches=false;
    for(const ring of rings)for(const [c,d] of ringEdges(ring,true)){
      if(!bboxHits(box,segmentBox(c,d)))continue;
      const hit=segmentIntersection(a,b,c,d);
      if(hit){
        cuts.push(Math.max(0,Math.min(1,((hit.x-a[0])*(b[0]-a[0])+(hit.y-a[1])*(b[1]-a[1]))/(len*len))));
        touches=true;
      }
    }
    cuts.sort((x,y)=>x-y);
    let inside=false,strict=!touches&&pointLocation(a,rings)===1&&pointLocation(b,rings)===1;
    for(let i=1;i<cuts.length;i++){
      if((cuts[i]-cuts[i-1])*len<=GRID_TOL)continue;
      const t=(cuts[i]+cuts[i-1])/2;
      const loc=pointLocation([a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1])],rings);
      if(loc===1){inside=true;if(!strict)return {inside:true,strict:false};}
      else strict=false;
    }
    return {inside,strict:strict&&inside};
  }
  function pathCollision(draft,tail,features){
    if(!draft.length||!tail.length)return false;
    const path=[draft.at(-1),...tail];
    const box=[Math.min(...path.map(p=>p[0])),Math.min(...path.map(p=>p[1])),
      Math.max(...path.map(p=>p[0])),Math.max(...path.map(p=>p[1]))];
    for(const f of features||[]){
      if(f.code!=="5310"||!f.closed||!bboxHits(f.bbox,box))continue;
      const rings=geometry(f);
      if(!rings.length)continue;
      let hit=false,strict=true;
      for(let i=1;i<path.length;i++){
        const info=segmentInterior(path[i-1],path[i],rings);
        hit=hit||info.inside;strict=strict&&info.strict;
      }
      if(!hit)continue;
      // A wholly contained sketch may intentionally create an enclave.
      if(strict&&draft.every(p=>pointLocation(p,rings)===1)){
        let contained=true;
        for(let i=1;i<draft.length;i++)if(!segmentInterior(draft[i-1],draft[i],rings).strict){
          contained=false;break;
        }
        if(contained)continue;
      }
      return true;
    }
    return false;
  }
  // Classify each committed edge exactly as the live preview would have
  // classified it with its preceding draft. Scan candidate features once
  // per changed draft, not once for every pointer move.
  function draftCollisionSegments(draft,features){
    const flags=Array(Math.max(0,draft.length-1)).fill(false);
    if(!flags.length)return flags;
    const box=[Math.min(...draft.map(p=>p[0])),Math.min(...draft.map(p=>p[1])),
      Math.max(...draft.map(p=>p[0])),Math.max(...draft.map(p=>p[1]))];
    const boxes=draft.slice(1).map((p,i)=>segmentBox(draft[i],p));
    for(const f of features||[]){
      if(f.code!=="5310"||!f.closed||!bboxHits(f.bbox,box))continue;
      const rings=geometry(f);
      if(!rings.length)continue;
      let contained=pointLocation(draft[0],rings)===1;
      for(let i=0;i<flags.length;i++){
        if(!bboxHits(f.bbox,boxes[i])){
          contained=false;
          continue;
        }
        const info=segmentInterior(draft[i],draft[i+1],rings);
        // An entirely internal prefix may be an intentional enclave.
        if(info.inside&&!(contained&&info.strict))flags[i]=true;
        contained=contained&&info.strict;
      }
    }
    return flags;
  }
  return {closestPointOnSegment,segmentIntersection,snapPoint,follow5310,pathCollision,draftCollisionSegments};
});
