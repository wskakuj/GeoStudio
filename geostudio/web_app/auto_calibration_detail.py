"""Independent, orientation-aware registration for incomplete raster coverage.

This fallback estimates a review-only affine placement. Visibility and line
agreement are not geodetic accuracy; small arbitrary fragments are rejected.
"""
from __future__ import annotations


def fit_detail(image, raw, outer, evidence, distance, fit, check_time):
    import cv2 as cv
    import numpy as np
    from scipy.spatial import cKDTree

    if max(image.shape) < 1600:
        return None

    def ink_of(gray):
        bg = cv.GaussianBlur(gray,(0,0),2.6)
        return ((gray.astype("float32") < bg.astype("float32")-8) & (gray<248)).astype("uint8")

    def directed_samples(rings):
        segs = np.concatenate([np.stack([r[:-1],r[1:]],axis=1) for r in rings])
        vectors = segs[:,1]-segs[:,0]
        lengths = np.linalg.norm(vectors,axis=1)
        good = lengths>1e-8
        segs,vectors,lengths = segs[good],vectors[good],lengths[good]
        if len(segs)==0:
            return None
        step = max(.0015,float(lengths.sum())/10000)
        counts = np.maximum(1,np.ceil(lengths/step).astype(int))
        if counts.sum()>24000:
            return None
        points = np.concatenate([a+(b-a)*np.arange(n)[:,None]/n
                                 for (a,b),n in zip(segs,counts)])
        directions = np.repeat(vectors/lengths[:,None],counts,axis=0)
        _,ids = np.unique(np.round(points/step).astype(int),axis=0,return_index=True)
        return points[ids],directions[ids]

    sampled = directed_samples(raw)
    if sampled is None:
        return None
    points,directions = sampled
    if len(points)<200:
        return None

    scale,ink = evidence(1000,line_filter=False)
    _,coarse = evidence(1000,line_filter=True)
    h,w = ink.shape
    dim = np.array([w-1.,h-1.])

    def components(mask):
        _,_,stats,_ = cv.connectedComponentsWithStats(mask,8)
        return sorted(stats[1:],key=lambda s:int(s[4]),reverse=True)

    def density_boxes(ink,thresholds):
        density = cv.GaussianBlur(ink.astype("float32"),(0,0),7)
        hh,ww = ink.shape
        for threshold in thresholds:
            mask = cv.morphologyEx((density>threshold).astype("uint8"),cv.MORPH_CLOSE,
                                   np.ones((23,23),np.uint8))
            for x,y,bw,bh,area in components(mask)[:2]:
                if bw>.15*ww and bh>.15*hh and area>.035*ww*hh:
                    yield np.array([x,y,bw,bh],dtype=float)

    boxes = [np.array([0,0,w,h],dtype=float)]
    for k in (1,3):
        mask = cv.morphologyEx(ink,cv.MORPH_CLOSE,np.ones((k,k),np.uint8))
        for x,y,bw,bh,area in components(mask)[:3]:
            if bw>.15*w and bh>.15*h:
                boxes.append(np.array([x,y,bw,bh],dtype=float))
    boxes.extend(density_boxes(ink,(.18,.24,.30)))
    distinct = []
    for box in boxes:
        if not any(np.linalg.norm(box-b)<12 for b in distinct):
            distinct.append(box)
    boxes = distinct

    allp = np.vstack(raw)
    hypotheses = [(points,allp)]
    # A compact, dense cadastral core can identify a local sheet inside
    # a much larger MAP containing sparse surrounding parcels.
    vector_scale = 1800.
    shift = 12-allp.min(0)*vector_scale
    vw,vh = np.ceil(np.ptp(allp,axis=0)*vector_scale+25).astype(int)
    vector = np.full((vh,vw),255,np.uint8)
    for ring in raw:
        cv.polylines(vector,[np.rint(ring*vector_scale+shift).astype(np.int32)],
                     True,0,1,cv.LINE_AA)
    for x,y,bw,bh in density_boxes(ink_of(vector),(.24,.30)):
        if bw*bh>.65*vw*vh or min(bw,bh)<.15*min(vw,vh):
            continue
        lo = (np.array([x,y])-shift)/vector_scale
        hi = (np.array([x+bw,y+bh])-shift)/vector_scale
        core = points[np.all((points>=lo)&(points<=hi),axis=1)]
        if len(core)<max(200,.30*len(points)):
            continue
        corners = np.array([[lo[0],lo[1]],[hi[0],lo[1]],[hi[0],hi[1]],[lo[0],hi[1]]])
        if any(np.linalg.norm(corners.mean(0)-q.mean(0))<.02 and
               abs(np.ptp(corners,axis=0).prod()-np.ptp(q,axis=0).prod())<.015
               for _,q in hypotheses[1:]):
            continue
        hypotheses.append((core,corners))

    # Match the tangent direction as well as proximity. Dense, repeated
    # strips otherwise make tiny incorrect transforms look convincing.
    masks = []
    for angle in range(0,180,15):
        kernel = np.zeros((9,9),np.uint8)
        v = np.array([np.cos(np.deg2rad(angle)),np.sin(np.deg2rad(angle))])*4
        cv.line(kernel,tuple(np.rint([4,4]-v).astype(int)),
                tuple(np.rint([4,4]+v).astype(int)),1,1)
        masks.append(cv.morphologyEx(ink,cv.MORPH_OPEN,kernel))
    oriented = [cv.distanceTransform(1-(masks[i-1]|masks[i]|masks[(i+1)%12]),
                                     cv.DIST_L2,5) for i in range(12)]

    def inside(xy,bounds,margin=0):
        return np.all((xy>=margin)&(xy<=bounds-margin),axis=1)

    def weights(xy,power=.8,radius=18):
        result = cKDTree(xy).query_ball_point(xy,radius,return_length=True).astype(float)**(-power)
        return result/result.sum()

    def direction_distance(v,keep):
        M,t = v[:4].reshape(2,2),v[4:]
        q = points[keep]@M.T+t
        tangent = directions[keep]@M.T
        bins = np.round(np.mod(np.arctan2(tangent[:,1],tangent[:,0]),np.pi)/(np.pi/12)).astype(int)%12
        out = np.empty(len(q))
        for b in range(12):
            sel = bins==b
            if sel.any():
                out[sel] = distance(oriented[b],q[sel])
        return out

    def projected(v):
        return points@v[:4].reshape(2,2).T+v[4:]

    def valid_transform(v):
        M = v[:4].reshape(2,2)
        singular = np.linalg.svd(M,compute_uv=False)
        return (np.linalg.det(M)>0 and singular[-1]>1 and singular[0]/singular[-1]<=1.35)

    candidates = []
    for core,shape in hypotheses:
        check_time()
        for angle in range(-180,180,10):
            check_time()
            a = np.deg2rad(angle)
            R = np.array([[np.cos(a),-np.sin(a)],[np.sin(a),np.cos(a)]])
            q = shape@R.T
            lo,hi = q.min(0),q.max(0)
            for x,y,bw,bh in boxes:
                ratios = np.array([bw,bh])/(hi-lo)
                if max(ratios)/min(ratios)>1.30:
                    continue
                z = np.sqrt(np.prod(ratios))
                M = R*z
                t = np.array([x+bw/2,y+bh/2])-z*(lo+hi)/2
                if inside(core@M.T+t,dim).mean()<.85:
                    continue
                v = np.r_[M.ravel(),t]
                xy = projected(v)
                keep = inside(xy,dim)
                if keep.mean()<.40:
                    continue
                q = xy[keep]
                if min(np.ptp(q,axis=0)/dim)<.55:
                    continue
                d = direction_distance(v,keep)
                score = float(np.sum(weights(q,.65)*(1-np.exp(-d*d/100))))
                if score<.36:
                    candidates.append((score,v))
    candidates.sort(key=lambda c:c[0])
    if not candidates:
        return None

    def refine(v,dist,level_ratio,stages,swap=False):
        xy = points@v[:4].reshape(2,2).T+v[4:]
        keep = inside(xy,np.array(dist.shape[::-1])-1,8)
        if keep.mean()<.38:
            return v
        core = points[keep]
        wt = weights(xy[keep],radius=18*level_ratio)
        def objective(q,spread):
            if not valid_transform(q):
                return 10.
            d = distance(dist,core@q[:4].reshape(2,2).T+q[4:])
            return float(np.sum(wt*(1-np.exp(-d*d/spread))))
        for spread,delta in stages:
            check_time()
            bounds = np.broadcast_to(np.asarray(delta,dtype=float),(6,))
            if swap:
                order = np.array([2,3,0,1,5,4])
                signs = np.array([1.,1.,-1.,-1.,1.,-1.])
                def restore(q):
                    return (q*signs)[order]
                _,alt = fit(v[order]*signs,bounds[order],lambda q:objective(restore(q),spread))
                v = restore(alt)
            else:
                _,v = fit(v,bounds,lambda q:objective(q,spread))
        return v

    # For a partial sheet, examine the visible portion rather than forcing
    # unrelated parcels outside the raster onto the page. A minimum coverage,
    # extent and spatially distributed evidence remain mandatory.
    def coarse_quality(v):
        if not valid_transform(v):
            return None
        xy = projected(v)
        keep = inside(xy,dim,2)
        if keep.mean()<.40 or min(np.ptp(xy[keep],axis=0)/dim)<.55:
            return None
        dd = distance(coarse,xy[keep])
        d = direction_distance(v,keep)
        wt = weights(xy[keep])
        if np.mean(dd<=4)<.95 or np.sum(wt*(d<=8))<.90:
            return None
        score = float(np.sum(wt*(1-np.exp(-d*d/100))))
        return score

    proposals = []
    seen = []
    for score,start in candidates:
        check_time()
        if score>candidates[0][0]+.10:
            break
        if any(np.linalg.norm(start-old)<35 for old in seen):
            continue
        seen.append(start)
        for swap in (False,True):
            v = refine(start,coarse,1.,((100,[100,100,100,100,70,70]),
                                         (36,30),(12,15),(5,5)),swap)
            score = coarse_quality(v)
            if score is not None:
                proposals.append((score,v))
        if len(seen)>=6:
            break
    if not proposals:
        return None
    proposals.sort(key=lambda c:c[0])
    best_score,best = proposals[0]
    # Do not silently choose an orientation/translation when several
    # materially different transforms explain the visible lines.
    anchor = projected(best)
    keep = inside(anchor,dim,2)
    for score,v in proposals[1:]:
        if score>=best_score+.035:
            continue
        movement = np.linalg.norm(projected(v)[keep]-anchor[keep],axis=1)
        if np.median(movement)>6 or np.quantile(movement,.90)>12:
            return None

    # Refine at increasing resolution, retaining the line-direction guard.
    for limit in (2000,3500):
        check_time()
        s2,fine = evidence(limit,line_filter=True)
        ratio = s2/scale
        scale6 = np.r_[np.repeat(ratio,2),ratio]
        start = best*scale6
        alternatives = []
        for swap in (False,True):
            v = refine(start,fine,max(ratio),((100,45),(36,25),(12,12),(5,5)),swap)/scale6
            if coarse_quality(v) is None:
                continue
            q = projected(v)*ratio
            keep = inside(q,np.array(fine.shape[::-1])-1,2)
            d = distance(fine,q[keep])
            score = float(np.sum(weights(q[keep],radius=18*max(ratio))*(1-np.exp(-d*d/8))))
            alternatives.append((score,v))
        if alternatives:
            best = min(alternatives,key=lambda a:a[0])[1]

    s2,fine = evidence(2000,line_filter=True)
    ratio = s2/scale
    xy = projected(best)
    q = xy*ratio
    keep = inside(q,np.array(fine.shape[::-1])-1,2)
    if keep.mean()<.40 or not keep.any():
        return None
    q = q[keep]
    d = distance(fine,q)
    near = float(np.mean(d<=4))
    far = float(np.mean(d<=6))
    precise = float(np.mean(d<=3))
    if near<.90 or far<.95:
        return None
    mid = (q.min(0)+q.max(0))/2
    for a in (False,True):
        for b in (False,True):
            subset = ((q[:,0]>=mid[0])==a)&((q[:,1]>=mid[1])==b)
            if subset.sum()>=30 and np.mean(d[subset]<=6)<.85:
                return None

    M,t = best[:4].reshape(2,2),best[4:]
    keep0 = inside(xy,dim,2)
    agreement = float(np.mean(distance(coarse,xy[keep0])<=4))
    visible = float(keep.mean())
    border = outer@M.T+t
    border_keep = inside(border,dim,2)
    outline = float(np.mean(distance(coarse,border[border_keep])<=4)) if border_keep.any() else 0.
    return M/scale[:,None],t/scale,dict(
        agreement=agreement,outlineAgreement=outline,
        visibleFraction=visible,fineAgreement=precise,
        detailMatch=True,approximate=visible<.85 or precise<.93)
