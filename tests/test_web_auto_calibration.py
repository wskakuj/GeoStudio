"""Whole-footprint registration, API guards, and review-only UI regression."""
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess

import cv2 as cv
import numpy as np
import pytest
from fastapi.testclient import TestClient

from conftest import MapBuilder
from geostudio.web_app.auto_calibration import estimate_calibration, _contour_supported
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app
from geostudio.web_app.underlay_raster import fit_gcp_payload
from geostudio.web_app import raster_memory


def synthetic_sheet():
    local = [
        [(0,0),(140,0),(180,170),(50,180),(0,0)],
        [(140,0),(230,40),(300,230),(180,170),(140,0)],
        [(50,180),(180,170),(300,230),(200,370),(65,310),(50,180)],
        [(0,0),(50,180),(65,310),(-80,240),(-100,55),(0,0)],
    ]
    rings = [[(5846000+n,7524000+e) for n,e in ring] for ring in local]
    origin = np.array([7524000,-5846000])
    matrix = np.array([[1.1,-.28],[.28,1.1]])
    offset = np.array([130,410.])
    image = np.full((640,720),247,np.uint8)
    expected = []
    builder = MapBuilder()
    for i, ring in enumerate(rings):
        xy = (np.asarray(ring)[:,::-1]*[1,-1]-origin)@matrix.T+offset
        expected.extend(xy+.5)
        cv.polylines(image,[np.round(xy).astype(np.int32)],True,30,3,cv.LINE_AA)
        builder.object("5216",str(i),{"A2":str(i)},ring)
    return image,rings,np.asarray(expected),builder.build()


def test_source_pixel_scale_and_native_axes():
    image,rings,expected,_ = synthetic_sheet()
    result = estimate_calibration(image,rings,(1440,1280))
    error = np.linalg.norm(np.vstack(result["overlay"])-2*expected,axis=1)
    assert error.max() < 5
    assert result["agreement"] > .9
    assert "clippedSide" not in result
    assert len(result["points"]) == 4
    assert "rmse" not in result


@pytest.mark.parametrize("rotate", [False, True])
def test_one_clipped_edge_recovers_known_source_transform(rotate):
    image,rings,expected,_ = synthetic_sheet()
    # Trim only the left margin and a narrow strip of the parcel footprint.
    image = image[:,155:].copy()
    expected = expected - [155,0]
    side = "left"
    if rotate:
        image = cv.rotate(image,cv.ROTATE_180)
        expected = np.array(image.shape[::-1])-expected
        side = "right"
    result = estimate_calibration(image,rings,tuple(image.shape[::-1]))
    assert result["clippedSide"] == side
    assert result["agreement"] >= .95
    assert .85 <= result["visibleFraction"] < 1
    assert .75 <= result["visibleOutlineFraction"] < 1
    error = np.linalg.norm(np.vstack(result["overlay"])-expected,axis=1)
    assert error.max() < 5
    assert "rmse" not in result


@pytest.mark.parametrize("rotate", [False, True])
def test_dark_skewed_paper_edge_keeps_original_raster_coordinates(rotate):
    image,rings,expected,_ = synthetic_sheet()
    # Crop a narrow part of the footprint, turn that edge to the top,
    # and place the sheet in a black frame with a slanted physical edge.
    image = cv.rotate(image[:,155:].copy(),cv.ROTATE_90_CLOCKWISE)
    image = cv.resize(image,None,fx=3,fy=3,interpolation=cv.INTER_LINEAR)
    h,w = image.shape
    skew = np.array([[1.,0,0],[-.045,1.,.07*h]])
    image = cv.warpAffine(image,skew,(w,h+int(.10*h)),
                          flags=cv.INTER_LINEAR,borderMode=cv.BORDER_CONSTANT,borderValue=0)
    expected = expected-[155,0]
    expected = np.column_stack([640-expected[:,1],expected[:,0]])*3
    expected = (expected-.5)@skew[:,:2].T+skew[:,2]+.5
    side = "top"
    if rotate:
        old_width = image.shape[1]
        image = cv.rotate(image,cv.ROTATE_90_COUNTERCLOCKWISE)
        expected = np.column_stack([expected[:,1],old_width-expected[:,0]])
        side = "left"
    result = estimate_calibration(image,rings,tuple(image.shape[::-1]))
    assert result["paperEdge"] is True
    assert result["clippedSide"] == side
    assert result["agreement"] >= .96
    assert .85 <= result["visibleFraction"] < 1
    assert .75 <= result["visibleOutlineFraction"] < 1
    # Original synthetic ink is 3 px wide before 3x enlargement;
    # ensure the fitted lines are still close in source pixel coordinates.
    error = np.linalg.norm(np.vstack(result["overlay"])-expected,axis=1)
    assert error.max() < 15
    a,b,c,d,e,f = fit_gcp_payload(result["points"])["coefficients"]
    for ring,pixels in zip(rings,result["overlay"]):
        for (north,east),(u,v) in zip(ring,pixels):
            assert a*u+b*v+c == pytest.approx(north,abs=1e-5)
            assert d*u+e*v+f == pytest.approx(east,abs=1e-5)


def synthetic_detail_sheet():
    """Dense asymmetric cadastral core surrounded by sparse large parcels."""
    rng = np.random.default_rng(42)
    widths = rng.uniform(.5,1.5,124)
    xs = np.r_[0,np.cumsum(widths)]
    xs *= 400/xs[-1]
    ys = np.array([0,47,105,188,255,320.])
    grid = np.stack(np.meshgrid(xs,ys),axis=-1)
    for j in range(len(ys)):
        grid[j,:,0] += 10*np.sin(xs/75+j*.49)+j*4
        grid[j,:,1] += 11*np.sin(xs/85+j*.82)+j*2
    local = []
    for j in range(len(ys)-1):
        for i in range(len(xs)-1):
            local.append([grid[j,i],grid[j,i+1],grid[j+1,i+1],grid[j+1,i],grid[j,i]])
    tl,tr,bl,br = grid[0,0],grid[0,-1],grid[-1,0],grid[-1,-1]
    local.extend([
        [*grid[0],np.array([650,-240]),np.array([-180,-220]),tl],
        [*grid[-1],np.array([610,490]),np.array([-160,540]),bl],
        [*grid[:,0],np.array([-160,540]),np.array([-180,-220]),tl],
        [*grid[:,-1],np.array([610,490]),np.array([650,-240]),tr],
    ])
    rings = [[(5840000-float(y),7520000+float(x)) for x,y in ring] for ring in local]
    expected = [np.asarray(r)*5+np.array([100,100]) for r in local]
    image = np.full((1900,2300),247,np.uint8)
    for q in expected:
        cv.polylines(image,[np.rint(q).astype(np.int32)],True,30,3,cv.LINE_AA)
    return image,rings,np.vstack(expected)+.5


def test_dense_fragment_recovers_original_pixel_coordinates():
    image,rings,expected = synthetic_detail_sheet()
    result = estimate_calibration(image,rings,tuple(image.shape[::-1]))
    assert result["detailMatch"] is True
    assert result["approximate"] is True
    assert .40 <= result["visibleFraction"] < .85
    assert result["agreement"] >= .95
    assert result["fineAgreement"] >= .93
    assert "rmse" not in result
    assert np.linalg.norm(np.vstack(result["overlay"])-expected,axis=1).max() < 9
    a,b,c,d,e,f = fit_gcp_payload(result["points"])["coefficients"]
    for ring,pixels in zip(rings,result["overlay"]):
        for (north,east),(u,v) in zip(ring,pixels):
            assert a*u+b*v+c == pytest.approx(north,abs=1e-5)
            assert d*u+e*v+f == pytest.approx(east,abs=1e-5)


def test_detail_rejects_unrelated_or_blank_image():
    image,rings,_ = synthetic_detail_sheet()
    other,_,_,_ = synthetic_sheet()
    other = cv.resize(other,(2300,1900),interpolation=cv.INTER_LINEAR)
    for raster in (other,np.full_like(image,255)):
        with pytest.raises(ValueError):
            estimate_calibration(raster,rings,tuple(raster.shape[::-1]))


def test_dark_frame_without_map_lines_abstains():
    image,rings,_,_ = synthetic_sheet()
    image = np.full((1864,1920),247,np.uint8)
    image = cv.warpAffine(image,np.array([[1.,0,0],[-.045,1.,130.]]),
                          (1920,2000),borderMode=cv.BORDER_CONSTANT,borderValue=0)
    with pytest.raises(ValueError):
        estimate_calibration(image,rings,tuple(image.shape[::-1]))


def test_severe_crop_is_not_accepted_as_partial_calibration():
    image,rings,_,_ = synthetic_sheet()
    image = image[:,260:].copy()
    with pytest.raises(ValueError):
        estimate_calibration(image,rings,tuple(image.shape[::-1]))


def test_blank_and_symmetric_sheets_abstain():
    image,rings,_,_ = synthetic_sheet()
    with pytest.raises(ValueError):
        estimate_calibration(np.full_like(image,255),rings,(720,640))
    image = np.full((640,640),255,np.uint8)
    rings = []
    for i in range(2):
        for j in range(2):
            x,y=i*100,j*100
            ring=[(y,x),(y+100,x),(y+100,x+100),(y,x+100),(y,x)]
            rings.append(ring)
            cv.polylines(image,[np.rint(np.asarray(ring)[:,::-1]*[2,-2]+[120,520]).astype(np.int32)],
                         True,0,3)
    with pytest.raises(ValueError,match="niepewne|dopasowania"):
        estimate_calibration(image,rings,(640,640))
    # Symmetric linework has several distinct valid orientations. The
    # ordinary strict API abstains; the opt-in review mode keeps them.
    candidates = estimate_calibration(image,rings,(640,640),proposals=True)
    assert 2 <= len(candidates) <= 4
    for candidate in candidates:
        assert candidate["fineAgreement"] >= .90
        assert candidate["fineOutlineAgreement"] >= .90
        assert "rmse" not in candidate
    for i,candidate in enumerate(candidates):
        for other in candidates[:i]:
            delta=np.linalg.norm(np.vstack(candidate["overlay"])-np.vstack(other["overlay"]),axis=1)
            assert np.quantile(delta,.90)>6
    with pytest.raises(ValueError):
        estimate_calibration(np.full_like(image,255),rings,(640,640),proposals=True)


def test_api_is_revision_bound_and_read_only(tmp_path, monkeypatch):
    image,rings,expected,map_bytes = synthetic_sheet()
    raw = cv.imencode(".png",image)[1].tobytes()
    digest = sha256(raw).hexdigest()
    workspace = PreviewWorkspace()
    workspace.load_map(map_bytes,"synthetic.MAP")
    app = create_app(workspace)
    identity = workspace.comparison_identity()
    headers = {"X-GeoStudio-Token":app.state.api_token,"X-Map-Token":identity[0],
               "X-Map-Revision":str(identity[1]),"X-Raster-Digest":digest}
    path = "/api/underlay/raster/auto-calibrate"
    monkeypatch.setattr(raster_memory,"preference_file",lambda:tmp_path/"settings.json")
    with TestClient(app) as client:
        assert client.post(path,content=raw).status_code == 403
        assert client.post(path,content=raw,headers={**headers,"X-Map-Token":"wrong"}).status_code == 409
        assert client.post(path,content=raw,headers={**headers,"X-Map-Revision":"-1"}).status_code == 409
        assert client.post(path,content=raw,headers={**headers,"X-Raster-Digest":"0"*64}).status_code == 400
        response = client.post(path,content=raw,headers=headers)
        assert response.status_code == 200,response.text
        result = response.json()
        assert result["digest"] == digest
        assert result["documentToken"] == identity[0]
        assert result["revision"] == identity[1]
        assert workspace.comparison_identity() == identity
        assert not (tmp_path/"raster-calibrations.sqlite3").exists()
        assert np.linalg.norm(np.vstack(result["overlay"])-expected,axis=1).max() < 3
        a,b,c,d,e,f = result["coefficients"]
        for ring,pixels in zip(rings,result["overlay"]):
            for (n,east),(u,v) in zip(ring,pixels):
                assert a*u+b*v+c == pytest.approx(n,abs=1e-5)
                assert d*u+e*v+f == pytest.approx(east,abs=1e-5)
        key = workspace.metadata()["rasterMapKey"]
        raster_memory.remember(key,{"name":"synthetic.png","digest":digest,
            "gcps":result["points"],"automatic":True},raw)
        saved = raster_memory.placements(key)[0]
        assert saved["automatic"] is True
        assert saved["affine"] == pytest.approx(result["coefficients"])
        assert client.post(path,headers=headers).status_code == 200
        multi=client.post(path,headers={**headers,"X-Calibration-Proposals":"1"})
        assert multi.status_code == 200,multi.text
        payload=multi.json()
        assert payload["documentToken"] == identity[0]
        assert payload["revision"] == identity[1]
        assert payload["digest"] == digest
        assert 1 <= len(payload["proposals"]) <= 4
        assert min(np.linalg.norm(np.vstack(r["overlay"])-expected,axis=1).max()
                   for r in payload["proposals"]) < 5
        for item in payload["proposals"]:
            assert len(item["coefficients"]) == 6
            assert len(item["points"]) == 4
        assert workspace.comparison_identity() == identity


def test_preview_is_explicit_and_stale_results_are_discarded():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for the calibration UI regression")
    result = subprocess.run([node,str(Path(__file__).with_suffix(".cjs"))],
                            capture_output=True,text=True,timeout=20)
    assert result.returncode == 0,result.stdout+result.stderr

def test_faint_external_frame_does_not_hide_dark_parcel_footprint():
    _, rings, expected, _ = synthetic_sheet()
    image = np.full((640,720),247,np.uint8)
    cv.rectangle(image,(10,10),(709,629),195,1,cv.LINE_8)
    # Faint external lines connect the map to a scanner/page frame.
    offset = 0
    contours = []
    for ring in rings:
        xy = np.rint(expected[offset:offset+len(ring)]-.5).astype(np.int32)
        offset += len(ring)
        contours.append(xy)
        for x,y in xy[:-1]:
            cv.line(image,(10,int(y)),(int(x),int(y)),195,1,cv.LINE_8)
    for xy in contours:
        cv.polylines(image,[xy],True,30,3,cv.LINE_AA)
    stages = []
    results = estimate_calibration(image,rings,(720,640),progress=stages.append,proposals=True)
    # An ordinary fit can also succeed. Both methods are tried; identical
    # geometries must not be presented as separate choices merely by method.
    assert 1 <= len(results) <= 4
    good = min(results,key=lambda r:np.linalg.norm(np.vstack(r["overlay"])-expected,axis=1).max())
    assert good["fineAgreement"] >= .90
    assert good["fineOutlineAgreement"] >= .90
    assert np.linalg.norm(np.vstack(good["overlay"])-expected,axis=1).max() < 7
    assert stages[0] == "geometry"
    assert stages.index("outline") < stages.index("contrast")
    assert stages.index("contrast") < stages.index("contrast_fine") < stages.index("verify")


def test_asymmetric_contour_is_only_eligible_in_review_mode():
    # A map boundary can match the ink despite extra strokes that contribute
    # many points to the connected raster contour.
    assert not _contour_supported(.986,.302)
    assert _contour_supported(.986,.302,proposals=True)
    assert _contour_supported(.60,.42,proposals=True)
    assert not _contour_supported(.25,.95,proposals=True)
    assert not _contour_supported(.95,.10,proposals=True)


def test_review_keeps_correct_map_with_many_attached_external_strokes():
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    image,rings,expected,_ = synthetic_sheet()
    footprint = unary_union([Polygon(r) for r in rings])
    matrix = np.array([[1.1,-.28],[.28,1.1]])
    origin = np.array([7524000,-5846000])
    offset = np.array([130,410.])
    outline = (np.asarray(footprint.exterior.coords)[:,::-1]*[1,-1]-origin)@matrix.T+offset
    center = outline.mean(0)
    # Thin outward strokes attach to the otherwise accurate parcel boundary.
    # This worsens the reverse contour metric without changing any MAP lines.
    for a,b in zip(outline[:-1],outline[1:]):
        v=b-a
        length=np.linalg.norm(v)
        if length<1:
            continue
        normal=np.array([-v[1],v[0]])/length
        if np.dot(normal,(a+b)/2-center)<0:
            normal=-normal
        for f in np.linspace(.08,.92,max(1,int(length/16))):
            start=a+v*f
            end=start+normal*24
            cv.line(image,tuple(np.rint(start).astype(int)),
                    tuple(np.rint(end).astype(int)),30,1,cv.LINE_8)
    candidates=estimate_calibration(image,rings,(720,640),proposals=True)
    supported=[r for r in candidates if r.get("contourBackward",1)<.70]
    assert supported, "Attached strokes must not discard a good review proposal"
    good=min(supported,key=lambda r:np.linalg.norm(np.vstack(r["overlay"])-expected,axis=1).max())
    assert good["approximateProposal"] is True
    assert good["fineAgreement"] >= .90
    assert good["fineOutlineAgreement"] >= .90
    assert np.linalg.norm(np.vstack(good["overlay"])-expected,axis=1).max()<7


def test_progress_reports_active_stage_and_is_scoped(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from geostudio.web_app import server
    _,_,_,map_bytes = synthetic_sheet()
    workspace = PreviewWorkspace()
    workspace.load_map(map_bytes,"synthetic.MAP")
    app = create_app(workspace)
    raw = b"synthetic raster"
    identity = workspace.comparison_identity()
    headers = {"X-GeoStudio-Token":app.state.api_token,"X-Map-Token":identity[0],
               "X-Map-Revision":str(identity[1]),"X-Raster-Digest":sha256(raw).hexdigest(),
               "X-Calibration-Run":"test-run"}
    entered, finish = Event(), Event()
    def mock_calibrate(content, objects, *, progress):
        assert content == raw
        progress("contrast")
        entered.set()
        if not finish.wait(10):
            raise ValueError("test timed out")
        return {"agreement":.95}
    monkeypatch.setattr(server,"auto_gcp_payload",mock_calibrate)
    path = "/api/underlay/raster/auto-calibrate"
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(client.post,path,content=raw,headers=headers)
        try:
            assert entered.wait(5)
            assert client.get(path+"/progress").status_code == 403
            assert client.get(path+"/progress",headers=headers).json() == {"stage":"contrast"}
            for changed in ({"X-Calibration-Run":"other"},{"X-Raster-Digest":"0"*64}):
                assert client.get(path+"/progress",headers={**headers,**changed}).json() == {"stage":"waiting"}
        finally:
            finish.set()
        assert future.result(timeout=10).status_code == 200
        assert client.get(path+"/progress",headers=headers).json() == {"stage":"waiting"}
