"""Conservative whole-sheet registration of native parcel outlines to raster ink."""
from __future__ import annotations

from time import monotonic


def _contour_supported(forward, backward, *, proposals=False):
    """Distinguish a confident outline from one with extra raster linework.

    A long attached line can severely reduce raster-to-MAP agreement while
    nearly every MAP boundary lies on the raster. This is only an entry gate
    for explicit review; independent full-resolution checks still follow.
    """
    if forward >= .7 and backward >= .7:
        return True
    return proposals and ((forward >= .72 and backward >= .20) or
                          (forward >= .55 and backward >= .35))


def estimate_calibration(image, rings, source_size, *, timeout=60, progress=None, proposals=False):
    """Return one strict proposal, or a ranked list of review-only placements.

    In proposals mode genuine alternative orientations/placements can be
    reviewed even when there is no unique winner. Never manufacture offsets.
    Scores measure line agreement, not independent GCP RMS.
    """
    import cv2 as cv
    import numpy as np
    from scipy.ndimage import map_coordinates
    from scipy.optimize import minimize
    from scipy.spatial import cKDTree
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    deadline = monotonic() + timeout
    class CalibrationTimeout(ValueError):
        pass
    def report(stage):
        if progress is not None:
            progress(stage)
    report("geometry")
    def check_time():
        if monotonic() > deadline:
            raise CalibrationTimeout("Automatyczna kalibracja trwa za długo. Użyj kalibracji ręcznej.")
    fail = "Nie znaleziono pewnego dopasowania obrysu działek 5216. Użyj kalibracji ręcznej."
    if image.ndim != 2 or min(image.shape) < 100 or image.size > 14_000_000:
        raise ValueError("Raster ma nieobsługiwany rozmiar do automatycznej kalibracji.")
    if not 3 <= len(rings) <= 5000 or sum(map(len, rings)) > 50000:
        raise ValueError("Potrzeba od 3 do 5000 obrysów działek i maksymalnie 50 000 węzłów.")
    # Normalize native north/east to east/-north for stable optimization.
    raw = [np.asarray(r, dtype=float)[:, ::-1] * [1, -1] for r in rings]
    allp = np.vstack(raw)
    if not np.isfinite(allp).all():
        raise ValueError("Nieprawidłowe współrzędne działek.")
    origin = (allp.min(0) + allp.max(0)) / 2
    extent = float(np.ptp(allp, axis=0).max())
    if not np.isfinite(extent) or extent <= 0:
        raise ValueError(fail)
    raw = [(r-origin)/extent for r in raw]
    polys = [Polygon(r) for r in raw]
    repaired = 0
    for i, poly in enumerate(polys):
        if poly.is_valid and poly.area > 0:
            continue
        fixed = poly.buffer(0)
        if fixed.is_empty or poly.area <= 0 or abs(fixed.area-poly.area) > .01*poly.area:
            raise ValueError("Nieprawidłowe obrysy działek. Sprawdź topologię 5216.")
        polys[i] = fixed
        repaired += 1
    if repaired > max(1, len(polys)//20):
        raise ValueError("Zbyt wiele nieprawidłowych obrysów działek 5216.")
    # Ignore tiny numerical slivers between adjacent parcels.
    footprint = unary_union(polys).buffer(.00003).buffer(-.00003)
    if footprint.is_empty:
        raise ValueError(fail)
    parts = list(footprint.geoms) if footprint.geom_type == "MultiPolygon" else [footprint]
    if max(p.area for p in parts) < .85*footprint.area:
        raise ValueError("Automatyczna kalibracja wymaga zwartego obszaru działek.")
    outer = [np.asarray(p.exterior.coords) for p in parts if p.area > footprint.area*.001]

    def sample(rs):
        segs = np.concatenate([np.stack([r[:-1], r[1:]], axis=1) for r in rs])
        lengths = np.linalg.norm(segs[:, 1]-segs[:, 0], axis=1)
        step = max(.002, float(lengths.sum()) / 12000)
        counts = np.maximum(1, np.ceil(lengths/step).astype(int))
        if counts.sum() > 24000:
            raise ValueError("Zbyt złożona geometria działek do automatycznej kalibracji.")
        result = np.concatenate([a+(b-a)*np.arange(n)[:,None]/n for (a,b),n in zip(segs,counts)])
        _, indices = np.unique(np.round(result/step).astype(int), axis=0, return_index=True)
        return result[indices]

    bp = sample(outer)
    internal = sample(raw)
    pts = np.vstack([internal, bp, bp])

    def evidence(limit, *, line_filter, raster=image):
        h0,w0 = raster.shape
        s = min(1., limit/max(h0,w0))
        w,h = max(1,round(w0*s)),max(1,round(h0*s))
        g = cv.resize(raster, (w,h), interpolation=cv.INTER_AREA)
        bg = cv.GaussianBlur(g,(0,0),2.6)
        ink = ((g.astype('float32') < bg.astype('float32')-8) & (g < 248)).astype('uint8')
        if not line_filter:
            return np.array([w/w0,h/h0]), ink
        lines = np.zeros_like(ink)
        for a in range(0,180,15):
            kernel = np.zeros((7,7),np.uint8)
            v = np.array([np.cos(np.deg2rad(a)),np.sin(np.deg2rad(a))])*3
            cv.line(kernel,tuple(np.rint([3,3]-v).astype(int)),tuple(np.rint([3,3]+v).astype(int)),1,1)
            lines |= cv.morphologyEx(ink,cv.MORPH_OPEN,kernel)
        return np.array([w/w0,h/h0]),cv.distanceTransform(1-lines,cv.DIST_L2,5)

    report("outline")
    s,ink = evidence(1000,line_filter=False)
    h,w=ink.shape
    cs=[]
    clip_hulls=[]
    for k in (1,3):
        mask=cv.morphologyEx(ink,cv.MORPH_CLOSE,np.ones((k,k),np.uint8))
        num,l,stats,_=cv.connectedComponentsWithStats(mask,8)
        # Independently retain the largest connected linework component,
        # including one that meets the image edge. Full-contour candidates
        # below keep their original, stricter selection.
        if num > 1:
            i = 1+int(np.argmax(stats[1:,4]))
            x,y,ww,hh,_ = stats[i]
            if ww > w*.15 and hh > h*.15:
                cc = (l==i).astype('uint8')
                contours,_ = cv.findContours(cc,cv.RETR_EXTERNAL,cv.CHAIN_APPROX_NONE)
                if contours:
                    hull = cv.convexHull(max(contours,key=cv.contourArea)).reshape(-1,2).astype(float)
                    clip_hulls.append(hull)
        ids=sorted((i for i,(x,y,ww,hh,a) in enumerate(stats) if i and x>1 and y>1
                    and x+ww<w-1 and y+hh<h-1 and ww>w*.15 and hh>h*.15),
                   key=lambda i:stats[i,4],reverse=True)[:3]
        for i in ids:
            cc=(l==i).astype('uint8')
            contours,_=cv.findContours(cc,cv.RETR_EXTERNAL,cv.CHAIN_APPROX_NONE)
            c=max(contours,key=cv.contourArea).reshape(-1,2).astype(float)
            if cv.contourArea(c.astype('float32'))>h*w*.03:
                cs.append(c)
    def distance(dmap, xy):
        return map_coordinates(dmap,[xy[:,1],xy[:,0]],order=1,mode='constant',cval=100)

    def fit(v0, delta, objective):
        def bounded(v):
            check_time()
            if np.linalg.det(v[:4].reshape(2,2)) <= 0:
                return 1e6
            return objective(v)
        a=bounded(v0)
        opt=minimize(bounded,v0,method='Powell',bounds=list(zip(v0-delta,v0+delta)),
                     options={'maxiter':45,'xtol':.02,'ftol':1e-6})
        return (opt.fun,opt.x) if opt.fun<a else (a,v0)

    def refine_contours(contours):
        initial=[]
        for ci,c in enumerate(contours):
            check_time()
            tree=cKDTree(c);lo=c.min(0);hi=c.max(0);center=(lo+hi)/2
            for angle in range(-180,180,5):
                check_time()
                a=np.deg2rad(angle)
                R=np.array([[np.cos(a),-np.sin(a)],[np.sin(a),np.cos(a)]])
                q=bp@R.T;ql=q.min(0);qh=q.max(0)
                scale=np.sqrt(np.prod((hi-lo)/(qh-ql)))
                M=R*scale;t=center-scale*(ql+qh)/2
                d=tree.query(bp@M.T+t)[0]
                initial.append((np.mean(np.minimum(d,40)**2),ci,M,t))
        initial.sort(key=lambda x:x[0])
        refined=[]

        seen=[]
        for loss,ci,M,t in initial:
            v0=np.r_[M.ravel(),t]
            # Do not let an attached scanner line on one contour suppress a
            # cleaner contour with almost the same initial placement.
            if any((not proposals or old_ci==ci) and np.linalg.norm(v0-v)<20
                   for old_ci,v in seen):
                continue
            seen.append((ci,v0))
            c=contours[ci];mask=np.zeros((h,w),np.uint8)
            cv.polylines(mask,[np.rint(c).astype(np.int32)],True,1,1)
            dmap=cv.distanceTransform(1-mask,cv.DIST_L2,5)
            def objective(v):
                xy=bp@v[:4].reshape(2,2).T+v[4:]
                return np.mean(np.minimum(distance(dmap,xy),30)**2)
            a,v=fit(v0,np.r_[np.full(4,40),np.full(2,50)],objective)
            xy=bp@v[:4].reshape(2,2).T+v[4:]
            forward=float(np.mean(distance(dmap,xy)<=5))
            backward=float(np.mean(cKDTree(xy).query(c)[0]<=5))
            if _contour_supported(forward,backward,proposals=proposals):
                refined.append((a,v,forward,backward))
            if len(seen)>=(12 if proposals else 8):
                break
        return refined

    def format_result(M,t,agreement,outline):
        h,w=image.shape
        sw,sh=source_size
        if not all(isinstance(a,int) and a>0 for a in source_size):
            raise ValueError("Nieprawidłowe wymiary źródła rastra.")
        # OpenCV pixel centres to original image pixel corners; separate x/y scales.
        source_scale=np.array([sw/w,sh/h])
        overlay=[((r@M.T+t+.5)*source_scale).tolist() for r in raw]
        # Derived helper points encode the fit in the existing store. NOT observed GCPs.
        corners=np.array([[0,0],[sw,0],[sw,sh],[0,sh]],dtype=float)
        world=((corners/source_scale-.5-t)@np.linalg.inv(M).T)*extent+origin
        points=[dict(u=float(u),v=float(v),x=float(-n),y=float(e))
                for (u,v),(e,n) in zip(corners,world)]
        return {"points":points,"overlay":overlay,"agreement":agreement,
                "outlineAgreement":outline,"parcels":len(rings),"repaired":repaired,
                "rotationDegrees":float(np.rad2deg(np.arctan2(M[1,0],M[0,0])))}

    def detail_result():
        # Keep the existing shared deadline and geometry validation. This
        # independent fallback can recover a dense fragment of a larger MAP
        # without requiring its full outline. Never bypass known ambiguity.
        from .auto_calibration_detail import fit_detail
        report("detail")
        check_time()
        detail = fit_detail(image,raw,bp,evidence,distance,fit,check_time)
        if detail is None:
            raise ValueError(fail)
        M,t,metrics = detail
        return {**format_result(M,t,metrics["agreement"],metrics["outlineAgreement"]),
                **metrics}

    coarse_scale=s.copy()
    # Candidate anchors use the same normalized source-pixel coordinates
    # regardless of original JPG resolution or the registration method.
    pool = []
    preview_scale = np.array(image.shape[::-1],dtype=float)/np.array(source_size,dtype=float)*coarse_scale
    def add_candidate(result):
        if result is None:
            return
        coords = np.vstack(result["overlay"])*preview_scale
        anchors = coords[::max(1,len(coords)//512)]
        fine = result.get("fineAgreement",result["agreement"])
        outline = result.get("fineOutlineAgreement",result["outlineAgreement"])
        coverage = result.get("visibleFraction",1.)
        rank = (.48*fine+.42*outline+.10*result["agreement"])*(.75+.25*coverage)
        if result.get("approximateProposal") or result.get("approximate"):
            rank -= .04
        for i,(old_rank,old_anchors,_) in enumerate(pool):
            movement = np.linalg.norm(anchors-old_anchors,axis=1)
            if np.median(movement)<=3 and np.quantile(movement,.90)<=6:
                if rank>old_rank:
                    pool[i]=(rank,anchors,result)
                return
        pool.append((rank,anchors,result))

    def strong_count():
        return sum(not item[2].get("approximateProposal",False) and
                   min(item[2].get("fineAgreement",0),item[2].get("fineOutlineAgreement",0))>=.90
                   for item in pool)

    def selected_proposals():
        if not pool:
            raise ValueError(fail)
        report("verify")
        return [r for _,_,r in sorted(pool,key=lambda p:p[0],reverse=True)[:4]]

    # Reuse expensive full-resolution distance maps across alternative fits.
    # This cache is local to one invocation; no raster data is persisted.
    full_maps = {}
    def full_evidence(limit):
        if limit not in full_maps:
            full_maps[limit] = evidence(limit,line_filter=True)
        return full_maps[limit]

    def full_result(refined, *, dark=False):
        if not refined:
            return None
        _,dmap=full_evidence(1000)
        report("contrast_refine" if dark else "refine")
        def line_loss(v):
            d=distance(dmap,pts@v[:4].reshape(2,2).T+v[4:])
            return float(np.mean(1-np.exp(-d*d/18)))
        scored=[]
        for _,v,forward,backward in refined:
            a,fit_v=fit(v,np.full(6,12),line_loss)
            scored.append((a,fit_v,forward,backward))
        scored.sort(key=lambda r:r[0])
        loss,best,forward,backward=scored[0]
        if proposals:
            # Keep separately supported hypotheses, not random perturbations.
            # The relaxed gate only applies to explicit user-reviewed proposals.
            seen=[]
            for loss,v,forward,backward in scored:
                if loss>.48 or len(seen)>=6:
                    break
                # Only a successfully validated placement may suppress a
                # similar one. A rejected contour is not evidence against it.
                support=min(forward,backward)
                if any(np.linalg.norm(v-old)<10 and old_support>=support
                       for old,old_support in seen):
                    continue
                candidate=finish_full(v,forward,backward,loss,dark=dark)
                if candidate is not None:
                    seen.append((v,support))
                    add_candidate(candidate)
                if strong_count()>=4:
                    break
            return None
        if loss>.28:
            return None
        if any(a<loss+.035 and np.linalg.norm(v-best)>18 for a,v,_,_ in scored[1:]):
            if dark:
                return None  # Do not let a new heuristic suppress the established partial-sheet checks.
            raise ValueError("Dopasowanie rastra jest niepewne lub niejednoznaczne. Użyj kalibracji ręcznej.")
        return finish_full(best,forward,backward,loss,dark=dark)

    def finish_full(best,forward,backward,loss,*,dark):
        report("contrast_fine" if dark else "fine")
        M=best[:4].reshape(2,2);t=best[4:]
        s=coarse_scale.copy()
        # A usable initial placement is already a legitimate proposal. Keep
        # it if optional refinement fails or reaches its time budget.
        initial=None
        if proposals:
            initial=validate_full(M/s[:,None],t/s,forward,backward,loss,dark=dark)
        try:
            return refine_full(M,t,s,forward,backward,loss,dark=dark) or initial
        except CalibrationTimeout:
            if proposals:
                add_candidate(initial)
            raise

    def refine_full(M,t,s,forward,backward,loss,*,dark):
        for limit,delta in [(2000,4),(4200,2)]:
            s2,dmap=full_evidence(limit)
            ratio=s2/s;M=M*ratio[:,None];t=t*ratio;s=s2
            v0=np.r_[M.ravel(),t]
            def objective(v):
                d=distance(dmap,pts@v[:4].reshape(2,2).T+v[4:])
                return float(np.mean(1-np.exp(-d*d/8)))
            a,v=fit(v0,np.full(6,delta*max(s)/.24),objective)
            if a<.28 and a<objective(v0):
                M=v[:4].reshape(2,2);t=v[4:]
        return validate_full(M/s[:,None],t/s,forward,backward,loss,dark=dark)

    def validate_full(M,t,forward,backward,loss,*,dark):
        singular=np.linalg.svd(M,compute_uv=False)
        if singular[0]/singular[-1]>1.35 or np.linalg.det(M)<=0:
            if dark or proposals:
                return None
            raise ValueError(fail)
        xy=((allp-origin)/extent)@M.T+t
        h,w=image.shape
        if np.any(xy.min(0)<-2) or np.any(xy.max(0)>[w+1,h+1]):
            return None
        s3,dist=full_evidence(1000)
        d=distance(dist,(internal@M.T+t)*s3)
        agreement=float(np.mean(d<=4))
        if agreement<(.60 if proposals else .75):
            return None
        result = format_result(M,t,agreement,min(forward,backward))
        if dark or proposals:
            # A dense set of nearly parallel strips can agree by chance.
            # Independently validate the outside and inside at the finest
            # useful raster resolution, with evidence in separated quadrants.
            scale_fine,dist=full_evidence(4200)
            scores=[]
            # A lower quality review-only candidate must still contain real
            # line evidence across the sheet, not merely match random dense
            # ink. Compare weak scores with the local near-ink background.
            minimum=.55 if proposals else .90
            quadrant_minimum=.35 if proposals else .80
            for points in (internal,bp):
                q=(points@M.T+t)*scale_fine
                ds=distance(dist,q)
                near=float(np.mean(ds<=4))
                if near<minimum:
                    return None
                mid=(q.min(0)+q.max(0))/2
                for x in (False,True):
                    for y in (False,True):
                        subset=((q[:,0]>=mid[0])==x)&((q[:,1]>=mid[1])==y)
                        if subset.sum()>=20 and np.mean(ds[subset]<=4)<quadrant_minimum:
                            return None
                scores.append(near)
            if proposals and min(scores)<.75:
                corners=(xy*scale_fine)
                lo=np.maximum(0,np.floor(corners.min(0)).astype(int))
                hi=np.minimum(np.array(dist.shape[::-1]),np.ceil(corners.max(0)).astype(int)+1)
                region=dist[lo[1]:hi[1],lo[0]:hi[0]]
                if not region.size or min(scores)<float(np.mean(region<=4))+.08:
                    return None
            result.update(fineAgreement=scores[0],fineOutlineAgreement=scores[1])
            if dark:
                result["darkOutline"]=True
            if proposals:
                result["approximateProposal"]=(min(scores)<.90 or agreement<.90 or
                                                min(forward,backward)<.80 or loss>.28)
                # The UI must distinguish a weak bidirectional contour
                # from the finer agreement of actual parcel boundaries.
                result["contourForward"]=forward
                result["contourBackward"]=backward
        return result

    def search():
        refined=refine_contours(cs)
        result=full_result(refined)
        if result is not None:
            report("verify")
            return result

        # Faint external ink can join the true map to the paper border.
        # Search independently at multiple contrast thresholds. In review
        # mode run this even if the ordinary method found a candidate.
        if not proposals or strong_count()<4:
            report("contrast")
            check_time()
            dark_contours=_contrast_contours(image,ink,absolute=proposals)
            if dark_contours:
                dark_refined=refine_contours(dark_contours)
                result=full_result(dark_refined,dark=True)
                if result is not None:
                    report("verify")
                    return result

        if proposals and any(min(item[2].get("fineAgreement",0),
                                 item[2].get("fineOutlineAgreement",0))>=.90
                             for item in pool):
            return selected_proposals()

        # Keep the original partial-sheet validation. Also try this when
        # review mode found only weaker whole-sheet candidates.
        if not refined or proposals:
            report("partial")
            _,dmap=full_evidence(1000)
            clipped=_fit_clipped(clip_hulls,footprint,bp,internal,dmap,evidence,distance,fit,check_time)
            paper_edge=False
            if clipped is None:
                clipped=_fit_paper_edge(image,footprint,bp,internal,evidence,distance,fit,check_time)
                paper_edge=clipped is not None
            if clipped is not None:
                M,t,agreement,outline,visible_fraction,visible_outline,side=clipped
                result={**format_result(M,t,agreement,outline),"clippedSide":side,
                        "visibleFraction":visible_fraction,"visibleOutlineFraction":visible_outline,
                        **({"paperEdge":True} if paper_edge else {})}
                if not proposals:
                    return result
                add_candidate(result)
                return selected_proposals()
        try:
            result=detail_result()
        except ValueError as exc:
            if proposals and pool and str(exc)==fail:
                return selected_proposals()
            raise
        if not proposals:
            return result
        add_candidate(result)
        return selected_proposals()

    try:
        return search()
    except CalibrationTimeout:
        # A time budget for optional alternatives must not discard an
        # already validated candidate. The normal mode still fails closed.
        if proposals and pool:
            return selected_proposals()
        raise


def _contrast_contours(image, ink, *, absolute=False):
    """Additional whole-map candidates with faint external ink suppressed."""
    import cv2 as cv
    import numpy as np

    h,w=ink.shape
    gray=cv.resize(image,(w,h),interpolation=cv.INTER_AREA)
    candidates=[]
    signatures=set()
    hypotheses=[ink&(gray<threshold) for threshold in (160,180,200,220)]
    if absolute:
        hypotheses.extend(gray<threshold for threshold in (120,150,180,210))
    for hypothesis in hypotheses:
        mask=cv.morphologyEx(hypothesis.astype("uint8"),
                             cv.MORPH_CLOSE,np.ones((3,3),np.uint8))
        _,labels,stats,_=cv.connectedComponentsWithStats(mask,8)
        ids=sorted((i for i,(x,y,ww,hh,area) in enumerate(stats)
                    if i and x>1 and y>1 and x+ww<w-1 and y+hh<h-1
                    and ww>w*.15 and hh>h*.15),
                   key=lambda i:stats[i,4],reverse=True)[:3]
        for i in ids:
            contours,_=cv.findContours((labels==i).astype("uint8"),
                                      cv.RETR_EXTERNAL,cv.CHAIN_APPROX_NONE)
            if not contours:
                continue
            c=max(contours,key=cv.contourArea)
            area=cv.contourArea(c)
            if area>h*w*.03:
                signature=tuple(round(v/4) for v in cv.boundingRect(c))+(round(area/(.005*h*w)),)
                if signature not in signatures:
                    signatures.add(signature)
                    candidates.append(c.reshape(-1,2).astype(float))
    return candidates


def _fit_clipped(hulls, footprint, bp, internal, dmap, evidence, distance, fit, check_time, *, paper_edge=False):
    """Fallback for a mostly visible sheet cut at one image edge.

    A long near-edge hull chord is evidence of a cut, not a parcel line.
    Compare only the visible geometry, keeping independent hull, outer-line
    and interior-line checks. Never infer a fit from a small arbitrary crop.
    """
    import cv2 as cv
    import numpy as np
    from scipy.spatial import cKDTree

    h, w = dmap.shape
    dim = np.array([w - 1., h - 1.])
    margin = .025 * min(w, h)

    def sample_ring(ring, step):
        segs = zip(ring[:-1], ring[1:])
        return np.concatenate([
            a + (b-a)*np.arange(n)[:,None]/n
            for a,b in segs
            for n in [max(1, int(np.ceil(np.linalg.norm(b-a)/step)))]
        ])

    hp = sample_ring(np.asarray(footprint.convex_hull.exterior.coords), .002)

    def visible(xy, bounds):
        return np.all((xy >= 0) & (xy <= bounds), axis=1)

    def geometry_ok(v, bounds, axis, side):
        matrix = v[:4].reshape(2,2)
        shift = v[4:]
        if np.linalg.det(matrix) <= 0:
            return False
        singular = np.linalg.svd(matrix, compute_uv=False)
        if singular[-1] <= 1 or singular[0]/singular[-1] > 1.35:
            return False
        outer = bp@matrix.T+shift
        lo, hi = outer.min(0), outer.max(0)
        other = 1-axis
        if lo[other] < -2 or hi[other] > bounds[other]+2:
            return False
        if side == 0:
            if hi[axis] > bounds[axis]+2 or not -.20*bounds[axis] <= lo[axis] < 0:
                return False
        elif lo[axis] < -2 or not bounds[axis] < hi[axis] <= 1.20*bounds[axis]:
            return False
        return (visible(outer,bounds).mean() >= .75 and
                visible(internal@matrix.T+shift,bounds).mean() >= .85)

    def samples(v, points, dist):
        xy = points@v[:4].reshape(2,2).T+v[4:]
        inside = visible(xy,np.array(dist.shape[::-1])-1)
        return xy[inside], distance(dist,xy[inside]), float(inside.mean())

    def distributed(xy, d):
        # Dense parallel parcel lines alone are not sufficient: check
        # separated parts of the visible footprint as well.
        mid = (xy.min(0)+xy.max(0))/2
        for a in (False, True):
            for b in (False, True):
                subset = ((xy[:,0]>=mid[0])==a) & ((xy[:,1]>=mid[1])==b)
                if subset.sum() >= 30 and np.mean(d[subset]<=4) < (.90 if paper_edge else .80):
                    return False
        return True

    candidates = []
    for hull in hulls:
        check_time()
        if len(hull) < 4 or cv.contourArea(hull.astype(np.float32)) < .10*w*h:
            continue
        nxt = np.roll(hull,-1,axis=0)
        edges = []
        for axis in (0,1):
            for side in (0,1):
                bound = dim[axis]*side
                near = (abs(hull[:,axis]-bound)<=margin) & (abs(nxt[:,axis]-bound)<=margin)
                if np.sum(abs(nxt[near,1-axis]-hull[near,1-axis])) >= .15*dim[1-axis]:
                    edges.append((axis,side))
        if len(edges) != 1 or (paper_edge and edges != [(1,0)]):
            continue
        axis,side = edges[0]
        other = 1-axis
        hpix = sample_ring(np.vstack([hull,hull[0]]),3)
        hpix = hpix[abs(hpix[:,axis]-dim[axis]*side)>margin]
        if len(hpix)<30:
            continue
        mask = np.zeros((h,w),np.uint8)
        cv.polylines(mask,[np.rint(hull).astype(np.int32)],True,1,1)
        hd = cv.distanceTransform(1-mask,cv.DIST_L2,5)

        def hull_dist(v, axis=axis, side=side, hd=hd, hpix=hpix):
            xy = hp@v[:4].reshape(2,2).T+v[4:]
            valid = visible(xy,dim) & (abs(xy[:,axis]-dim[axis]*side)>margin)
            if valid.sum()<30:
                return None
            return distance(hd,xy[valid]),cKDTree(xy[valid]).query(hpix)[0]

        def objective(v, axis=axis, side=side, hull_dist=hull_dist):
            if not geometry_ok(v,dim,axis,side):
                return 10.
            pair = hull_dist(v)
            if pair is None:
                return 10.
            dh,dr = pair
            _,bd,bf = samples(v,bp,dmap)
            _,idd,inf = samples(v,internal,dmap)
            hl = .5*(np.mean(1-np.exp(-dh*dh/50))+np.mean(1-np.exp(-dr*dr/50)))
            bl = np.mean(1-np.exp(-bd*bd/18))
            il = np.mean(1-np.exp(-idd*idd/18))
            return float(.40*hl+.35*bl+.25*il+.1*(1-bf)+.2*(1-inf))

        lo,hi = hull.min(0),hull.max(0)
        for angle in range(-180,180,5):
            check_time()
            a = np.deg2rad(angle)
            rotation = np.array([[np.cos(a),-np.sin(a)],[np.sin(a),np.cos(a)]])
            q = hp@rotation.T
            qlo,qhi = q.min(0),q.max(0)
            scale = (hi[other]-lo[other])/(qhi[other]-qlo[other])
            matrix = rotation*scale
            shift = (lo+hi-scale*(qlo+qhi))/2
            # The intact dimension sets scale; the far, intact edge sets
            # translation on the cropped axis.
            shift[axis] = hi[axis]-scale*qhi[axis] if side==0 else lo[axis]-scale*qlo[axis]
            v = np.r_[matrix.ravel(),shift]
            score = objective(v)
            if score < 10:
                candidates.append((score,v,axis,side,objective,hull_dist))

    candidates.sort(key=lambda c:c[0])
    scored,seen = [],[]
    for _,v,axis,side,objective,hull_dist in candidates:
        if any(np.linalg.norm(v-old)<20 for old in seen):
            continue
        seen.append(v)
        score,proposal = fit(v,np.full(6,15.),objective)
        scored.append((score,proposal,axis,side,objective,hull_dist))
        if len(seen)>=8:
            break
    scored.sort(key=lambda c:c[0])
    if not scored:
        return None
    loss,best,axis,side,objective,hull_dist = scored[0]
    if loss > (.23 if paper_edge else .20) or any(a<loss+.035 and np.linalg.norm(v-best)>18 for a,v,*_ in scored[1:]):
        return None

    def quality(v):
        if not geometry_ok(v,dim,axis,side):
            return None
        pair = hull_dist(v)
        if pair is None:
            return None
        dh,dr = pair
        outer = min(float(np.mean(dh<=5)),float(np.mean(dr<=5)))
        bxy,bd,bf = samples(v,bp,dmap)
        ixy,idd,inf = samples(v,internal,dmap)
        outline = float(np.mean(bd<=4))
        agreement = float(np.mean(idd<=4))
        # A connected non-parcel line can extend the observed hull.
        # Only for a verified physical paper edge may the hull be noisy;
        # require stronger actual boundary and interior agreement instead.
        minimum_line = .96 if paper_edge else .90
        if (outer < (.55 if paper_edge else .85) or outline < minimum_line or
                agreement < minimum_line or
                not distributed(bxy,bd) or not distributed(ixy,idd)):
            return None
        return agreement, outline if paper_edge else min(outer,outline), inf, bf

    if quality(best) is None:
        return None
    # Keep the successful coarse hypothesis. Local fine refinement must
    # still pass the original-resolution-normalized geometric checks.
    s,_ = evidence(1000,line_filter=False)
    levels = ((1000,18),(2000,12),(4200,6)) if paper_edge else ((2000,4),(4200,2))
    for limit,delta in levels:
        check_time()
        s2,dist = evidence(limit,line_filter=True)
        ratio = s2/s
        if np.allclose(ratio,1) and not paper_edge:
            continue
        scale6 = np.r_[np.repeat(ratio,2),ratio]
        start = best*scale6
        bounds = np.array(dist.shape[::-1])-1

        def fine_loss(v):
            if not geometry_ok(v,bounds,axis,side):
                return 10.
            _,bd,bf = samples(v,bp,dist)
            _,idd,inf = samples(v,internal,dist)
            if paper_edge:
                spread = 18 if limit==1000 else 8
                return float(.55*np.mean(1-np.exp(-bd*bd/spread))+
                             .45*np.mean(1-np.exp(-idd*idd/spread))+
                             .2*(2-bf-inf))
            return float(.40*np.mean(1-np.exp(-bd*bd/8))+
                         .60*np.mean(1-np.exp(-idd*idd/8))+
                         .1*(1-bf)+.2*(1-inf))

        _,proposal = fit(start,np.full(6,delta if paper_edge else delta*max(s2)/.24),fine_loss)
        candidate = proposal/scale6
        if quality(candidate) is not None and (paper_edge or objective(candidate) <= objective(best)+.02):
            best = candidate
    if paper_edge:
        # Coarse agreement alone is unsafe on dense parallel strips.
        # Demand finer evidence from both exterior and interior, in
        # separated parts of the visible map.
        s2,dist = evidence(2000,line_filter=True)
        if max(dist.shape) < 1600:
            return None
        ratio = s2/s
        high = best*np.r_[np.repeat(ratio,2),ratio]
        for points in (bp,internal):
            xy,d,_ = samples(high,points,dist)
            if np.mean(d<=3) < .95 or not distributed(xy,d*4/3):
                return None
    agreement, outline, inf, bf = quality(best)
    return (best[:4].reshape(2,2)/s[:,None],best[4:]/s,
            agreement,outline,inf,bf,
            ("left","right")[side] if axis==0 else ("top","bottom")[side])


def _paper_edge_candidates(image, evidence, check_time):
    """Find a dark exterior, a long straight paper edge and a clipped line hull.

    Normalize one detected edge to the top of a temporary image. All fits
    are later mapped back through the exact affine to original pixels.
    """
    import cv2 as cv
    import numpy as np

    H,W = image.shape
    rotations = (
        np.array([[1,0,0],[0,1,0]]),
        np.array([[0,1,0],[-1,0,W-1]]),
        np.array([[-1,0,W-1],[0,-1,H-1]]),
        np.array([[0,-1,H-1],[1,0,0]]),
    )
    for k in range(4):
        check_time()
        rot = np.ascontiguousarray(np.rot90(image,k))
        rh,rw = rot.shape
        scale = min(1.,1000/max(rh,rw))
        cw,ch = round(rw*scale),round(rh*scale)
        sx,sy = cw/rw,ch/rh
        small = cv.resize(rot,(cw,ch),interpolation=cv.INTER_AREA)
        bright = cv.morphologyEx((small>140).astype('uint8'),cv.MORPH_CLOSE,
                                 np.ones((9,9),np.uint8))
        cs,_ = cv.findContours(bright,cv.RETR_EXTERNAL,cv.CHAIN_APPROX_SIMPLE)
        if not cs:
            continue
        contour = max(cs,key=cv.contourArea)
        if cv.contourArea(contour) < .65*small.size:
            continue
        paper = np.zeros_like(bright)
        cv.fillConvexPoly(paper,cv.convexHull(contour),1)
        mask = np.zeros_like(bright)
        cv.drawContours(mask,[contour],-1,1,cv.FILLED)
        x = np.flatnonzero(mask.any(0))
        y = mask.argmax(0)[x]
        ok = (y>3)&(y<.16*ch)
        x,y = x[ok],y[ok]
        if len(x) < .20*cw:
            continue
        vx,vy,xx,yy = cv.fitLine(np.column_stack([x,y]).astype('float32'),
                                 cv.DIST_HUBER,0,.01,.01).ravel()
        if abs(vx)<.9:
            continue
        slope,intercept = float(vy/vx),float(yy-(vy/vx)*xx)
        if abs(slope)>.15:
            continue
        good = np.abs(y-(slope*x+intercept))<=1.5
        if good.mean()<.85 or good.sum()<.20*cw:
            continue
        edge,columns = y[good],x[good]
        dark = small[np.maximum(0,edge-3),columns]<65
        white = small[np.minimum(ch-1,edge+3),columns]>130
        if (dark&white).mean()<.75:
            continue
        if (min(intercept,intercept+slope*(cw-1)) < -4 or
                max(intercept,intercept+slope*(cw-1)) > .18*ch):
            continue
        # Convert resized pixel centres, inset one coarse pixel to exclude
        # the dark transition. No image or MAP data is changed on disk.
        a = slope*sx/sy
        b = (intercept+1+.5-.5*slope)/sy-.5
        P = np.array([[1.,0,0],[-a,1.,-b]])
        corners = np.array([[0,0],[rw-1,0],[rw-1,rh-1],[0,rh-1]])
        out_h = int(np.ceil((corners@P[:,:2].T+P[:,2])[:,1].max()))+1
        if out_h<100 or out_h*rw>14_000_000:
            continue
        paper = cv.erode(paper,np.ones((3,3),np.uint8))
        fullmask = cv.resize(paper,(rw,rh),interpolation=cv.INTER_NEAREST)
        cleaned = np.where(fullmask,rot,255).astype('uint8')
        rectified = cv.warpAffine(cleaned,P,(rw,out_h),flags=cv.INTER_LINEAR,
                                  borderMode=cv.BORDER_CONSTANT,borderValue=255)
        _,ink = evidence(1000,line_filter=False,raster=rectified)
        h,w = ink.shape
        hulls = []
        for size in (1,3):
            cm = cv.morphologyEx(ink,cv.MORPH_CLOSE,np.ones((size,size),np.uint8))
            num,labels,stats,_ = cv.connectedComponentsWithStats(cm,8)
            if num<=1:
                continue
            i = 1+int(np.argmax(stats[1:,4]))
            _,_,ww,hh,_ = stats[i]
            if ww<=.15*w or hh<=.15*h:
                continue
            contours,_ = cv.findContours((labels==i).astype('uint8'),
                                         cv.RETR_EXTERNAL,cv.CHAIN_APPROX_NONE)
            if contours:
                hulls.append(cv.convexHull(max(contours,key=cv.contourArea)).reshape(-1,2).astype(float))
        margin = .025*min(h,w)
        chord = 0.
        for hull in hulls:
            nxt = np.roll(hull,-1,axis=0)
            near = (abs(hull[:,1])<=margin)&(abs(nxt[:,1])<=margin)
            chord = max(chord,float(np.sum(abs(nxt[near,0]-hull[near,0])))/w)
        if chord<.15:
            continue
        affine = P@np.vstack([rotations[k],[0,0,1]])
        yield k,rectified,hulls,affine


def _fit_paper_edge(image, footprint, bp, internal, evidence, distance, fit, check_time):
    import cv2 as cv

    # Multiple plausible paper cuts are outside the supported one-edge case.
    candidates = _paper_edge_candidates(image,evidence,check_time)
    candidate = next(candidates,None)
    if candidate is None or next(candidates,None) is not None:
        return None
    k,rectified,hulls,affine = candidate
    def normalized(limit,*,line_filter):
        return evidence(limit,line_filter=line_filter,raster=rectified)
    _,dmap = normalized(1000,line_filter=True)
    clipped = _fit_clipped(hulls,footprint,bp,internal,dmap,normalized,
                           distance,fit,check_time,paper_edge=True)
    if clipped is None:
        return None
    M,t,agreement,outline,inf,bf,_ = clipped
    inv = cv.invertAffineTransform(affine)
    # Restore native raster pixel coordinates (not the deskewed temporary image).
    return (inv[:,:2]@M,inv[:,:2]@t+inv[:,2],
            agreement,outline,inf,bf,("top","right","bottom","left")[k])
