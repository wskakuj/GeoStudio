"""Conservative whole-sheet registration of native parcel outlines to raster ink."""
from __future__ import annotations

from time import monotonic


def estimate_calibration(image, rings, source_size, *, timeout=60):
    """Return a review-only affine proposal. Score is line agreement, not GCP RMS."""
    import cv2 as cv
    import numpy as np
    from scipy.ndimage import map_coordinates
    from scipy.optimize import minimize
    from scipy.spatial import cKDTree
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    deadline = monotonic() + timeout
    def check_time():
        if monotonic() > deadline:
            raise ValueError("Automatyczna kalibracja trwa za długo. Użyj kalibracji ręcznej.")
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

    def evidence(limit, *, line_filter):
        h0,w0 = image.shape
        s = min(1., limit/max(h0,w0))
        w,h = max(1,round(w0*s)),max(1,round(h0*s))
        g = cv.resize(image, (w,h), interpolation=cv.INTER_AREA)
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
    initial=[]
    for ci,c in enumerate(cs):
        check_time()
        tree=cKDTree(c);lo=c.min(0);hi=c.max(0);center=(lo+hi)/2
        for angle in range(-180,180,5):
            a=np.deg2rad(angle)
            R=np.array([[np.cos(a),-np.sin(a)],[np.sin(a),np.cos(a)]])
            q=bp@R.T;ql=q.min(0);qh=q.max(0)
            scale=np.sqrt(np.prod((hi-lo)/(qh-ql)))
            M=R*scale;t=center-scale*(ql+qh)/2
            d=tree.query(bp@M.T+t)[0]
            initial.append((np.mean(np.minimum(d,40)**2),ci,M,t))
    initial.sort(key=lambda x:x[0])
    refined=[]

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

    seen=[]
    for loss,ci,M,t in initial:
        v0=np.r_[M.ravel(),t]
        if any(np.linalg.norm(v0-v)<20 for v in seen):
            continue
        seen.append(v0)
        c=cs[ci];mask=np.zeros((h,w),np.uint8)
        cv.polylines(mask,[np.rint(c).astype(np.int32)],True,1,1)
        dmap=cv.distanceTransform(1-mask,cv.DIST_L2,5)
        def objective(v):
            xy=bp@v[:4].reshape(2,2).T+v[4:]
            return np.mean(np.minimum(distance(dmap,xy),30)**2)
        a,v=fit(v0,np.r_[np.full(4,40),np.full(2,50)],objective)
        xy=bp@v[:4].reshape(2,2).T+v[4:]
        forward=float(np.mean(distance(dmap,xy)<=5))
        backward=float(np.mean(cKDTree(xy).query(c)[0]<=5))
        if forward>=.7 and backward>=.7:
            refined.append((a,v,forward,backward))
        if len(seen)>=8:
            break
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
                "outlineAgreement":outline,"parcels":len(rings),"repaired":repaired}

    _,dmap=evidence(1000,line_filter=True)
    if not refined:
        clipped = _fit_clipped(clip_hulls,footprint,bp,internal,dmap,evidence,distance,fit,check_time)
        if clipped is None:
            raise ValueError(fail)
        M,t,agreement,outline,visible_fraction,visible_outline,side = clipped
        result = format_result(M,t,agreement,outline)
        return {**result,"clippedSide":side,"visibleFraction":visible_fraction,
                "visibleOutlineFraction":visible_outline}
    def line_loss(v):
        d=distance(dmap,pts@v[:4].reshape(2,2).T+v[4:])
        return float(np.mean(1-np.exp(-d*d/18)))
    scored=[]
    for _,v,forward,backward in refined:
        a,fit_v=fit(v,np.full(6,12),line_loss)
        scored.append((a,fit_v,forward,backward))
    scored.sort(key=lambda r:r[0])
    loss,best,forward,backward=scored[0]
    if loss>.28 or any(a<loss+.035 and np.linalg.norm(v-best)>18 for a,v,_,_ in scored[1:]):
        raise ValueError("Dopasowanie rastra jest niepewne lub niejednoznaczne. Użyj kalibracji ręcznej.")
    M=best[:4].reshape(2,2);t=best[4:]
    for limit,delta in [(2000,4),(4200,2)]:
        s2,dmap=evidence(limit,line_filter=True)
        ratio=s2/s;M=M*ratio[:,None];t=t*ratio;s=s2
        v0=np.r_[M.ravel(),t]
        def objective(v):
            d=distance(dmap,pts@v[:4].reshape(2,2).T+v[4:])
            return float(np.mean(1-np.exp(-d*d/8)))
        a,v=fit(v0,np.full(6,delta*max(s)/.24),objective)
        if a<.28 and a<objective(v0):
            M=v[:4].reshape(2,2);t=v[4:]
    M=M/s[:,None];t=t/s
    singular=np.linalg.svd(M,compute_uv=False)
    if singular[0]/singular[-1]>1.35 or np.linalg.det(M)<=0:
        raise ValueError(fail)
    xy=((allp-origin)/extent)@M.T+t
    h,w=image.shape
    if np.any(xy.min(0)<-2) or np.any(xy.max(0)>[w+1,h+1]):
        raise ValueError(fail)
    s3,dist=evidence(1000,line_filter=True)
    d=distance(dist,(internal@M.T+t)*s3)
    agreement=float(np.mean(d<=4))
    if agreement<.75:
        raise ValueError(fail)
    return format_result(M,t,agreement,min(forward,backward))


def _fit_clipped(hulls, footprint, bp, internal, dmap, evidence, distance, fit, check_time):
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
                if subset.sum() >= 30 and np.mean(d[subset]<=4) < .80:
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
        if len(edges) != 1:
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
    if loss > .20 or any(a<loss+.035 and np.linalg.norm(v-best)>18 for a,v,*_ in scored[1:]):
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
        if (outer < .85 or outline < .90 or agreement < .90 or
                not distributed(bxy,bd) or not distributed(ixy,idd)):
            return None
        return agreement, min(outer,outline), inf, bf

    if quality(best) is None:
        return None
    # Keep the successful coarse hypothesis. Local fine refinement must
    # still pass the original-resolution-normalized geometric checks.
    s,_ = evidence(1000,line_filter=False)
    for limit,delta in ((2000,4),(4200,2)):
        check_time()
        s2,dist = evidence(limit,line_filter=True)
        ratio = s2/s
        if np.allclose(ratio,1):
            continue
        scale6 = np.r_[np.repeat(ratio,2),ratio]
        start = best*scale6
        bounds = np.array(dist.shape[::-1])-1

        def fine_loss(v):
            if not geometry_ok(v,bounds,axis,side):
                return 10.
            _,bd,bf = samples(v,bp,dist)
            _,idd,inf = samples(v,internal,dist)
            return float(.40*np.mean(1-np.exp(-bd*bd/8))+
                         .60*np.mean(1-np.exp(-idd*idd/8))+
                         .1*(1-bf)+.2*(1-inf))

        _,proposal = fit(start,np.full(6,delta*max(s2)/.24),fine_loss)
        candidate = proposal/scale6
        if quality(candidate) is not None and objective(candidate) <= objective(best)+.02:
            best = candidate
    agreement, outline, inf, bf = quality(best)
    return (best[:4].reshape(2,2)/s[:,None],best[4:]/s,
            agreement,outline,inf,bf,
            ("left","right")[side] if axis==0 else ("top","bottom")[side])
