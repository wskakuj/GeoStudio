"""Synthetic fixtures for map completion, no real registry data."""
import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from conftest import MapBuilder
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.map_completion import DEFAULTS, validate_preferences, exceeds_tolerance
from geostudio.web_app.native_picker import read_completion_preferences, save_completion_preferences
from geostudio.web_app.server import create_app
from test_web_reconciliation import SCOPE, xlsx, rectangle


@pytest.mark.parametrize("mode,absolute,percent,expected,settled,result",[
    ("absolute",100,100,1000,1100,False),
    ("absolute",100,100,1000,1101,True),
    ("absolute",100,100,1000,899,True),
    ("percent",100,100,10000,10100,False),
    ("percent",100,100,10000,10101,True),
    ("percent",100,100,0,1,True),
])
def test_exact_tolerance(mode,absolute,percent,expected,settled,result):
    cfg=validate_preferences({**DEFAULTS,"mode":mode,"absoluteM2":absolute,"percentBp":percent})
    assert exceeds_tolerance(settled,expected,cfg)[0] is result


def test_preferences_persist_without_losing_other_settings(tmp_path):
    p=tmp_path/"preferences.json"
    p.write_text(json.dumps({"other":"keep"}))
    assert read_completion_preferences(p)==DEFAULTS
    cfg={**DEFAULTS,"mode":"percent","absoluteM2":75,"percentBp":250}
    assert save_completion_preferences(p,cfg)==cfg
    assert read_completion_preferences(p)==cfg
    assert json.loads(p.read_text())["other"]=="keep"
    for bad in ({"mode":"bad"},{"mode":"combined"},{"absoluteM2":True},{"percentBp":10001},{"checks":[]}):
        with pytest.raises(ValueError):
            save_completion_preferences(p,{**cfg,**bad})


def workspace():
    # 1: Ls 80 m² with no division, 2: Ls 0 and a 100 m² division,
    # 3: Ls 0 and a 101 m² division (distinct A1 labels).
    b=MapBuilder()
    for i in range(1,4):
        b.object("5216",f"P{i}",{"A2":str(i),"A3":SCOPE},rectangle((i-1)*100,0,100,100))
    b.object("5310","D2",{"A1":"1a"},rectangle(100,0,10,10))
    b.object("5310","D3",{"A1":"1b"},rectangle(200,0,2,50.5))
    raw=b.build()
    w=PreviewWorkspace()
    meta=w.load_map(raw,"Test.MAP")
    args={k:meta[k] for k in ("documentToken","revision")}
    wb=xlsx([[str(i),SCOPE+"."+str(i),str(i),10000,"LsIV" if i==1 else "R-RIV",80 if i==1 else 10000,"Synthetic [OF]"]
             for i in range(1,4)])
    return w,raw,args,wb


def test_missing_inventory_not_green_and_exact_balance_without_mutation():
    w,raw,args,wb=workspace()
    token,revision=args["documentToken"],args["revision"]
    cfg=dict(DEFAULTS)
    def scan():
        return {g["key"]:g for g in w.map_completion(token,revision,cfg,{})["groups"]}
    groups=scan()
    assert groups["missing"]["status"]=="unavailable"
    assert groups["balance"]["status"]=="unavailable"
    assert {key:group["title"] for key,group in groups.items()}=={
        "letters":"Literowanie wydzieleń",
        "missing":"Niewkreślone lasy",
        "balance":"Zgodność powierzchni z ewidencją",
        "registry":"Brak ewidencji działki",
    }
    w.import_parcel_inventory(token,revision,wb,"m2","Test.xlsx")
    groups=scan()
    assert groups["missing"]["count"]==1
    assert groups["missing"]["issues"][0]["ids"]==["f0"]
    assert groups["missing"]["issues"][0]["title"]=="Działka 1"
    assert groups["missing"]["issues"][0]["description"]=="Las niewkreślony. Ls w ewidencji: 0,0080 ha."
    assert groups["balance"]["count"]==1
    assert groups["balance"]["issues"][0]["ids"]==["f2"]
    assert groups["balance"]["issues"][0]["deltaM2"]==101
    assert groups["balance"]["issues"][0]["settledM2"]==101
    assert groups["balance"]["issues"][0]["lsM2"]==0
    assert groups["balance"]["issues"][0]["limitM2"]==100
    assert "Synthetic" not in str(groups)
    assert w._reconciliation is None
    assert not w.editing_status()["dirty"]
    assert w.export_copy(token)[1]==raw


def test_existing_reconciliation_preserved_and_revision_bound_api():
    w,raw,args,wb=workspace()
    token,rev=args["documentToken"],args["revision"]
    w.reconcile_inventory(token,rev,wb,"Excel","m2",{},"Test.xlsx")
    cached=w._reconciliation
    app=create_app(w)
    auth={"X-GeoStudio-Token":app.state.api_token}
    params={**args,"preferences":json.dumps(DEFAULTS)}
    with TestClient(app) as c:
        assert c.get("/api/map/completion",params=params).status_code==403
        response=c.get("/api/map/completion",headers=auth,params=params)
        assert response.status_code==200,response.text
        result=response.json()
        assert result["revision"]==rev and result["inventoryGeneration"]==1
        assert {g["key"] for g in result["groups"]}=={"letters","missing","balance","registry"}
        assert w._reconciliation is cached
        assert c.get("/api/map/completion",headers=auth,
                     params={**params,"revision":rev+1}).status_code==409
        assert c.get("/api/map/completion",headers=auth,
                     params={**params,"preferences":"[]"}).status_code==400


def test_ui_wiring_and_settings():
    static=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(static/"index.html").read_text("utf-8")
    js=(static/"map.js").read_text("utf-8")
    for elem in ("tool-completion","inspector-tab-completion","inspector-pane-completion",
                 "completion-scan","completion-mode","completion-absolute","completion-percent",
                 "completion-prev","completion-next","completion-reviewed","completion-locate"):
        assert f'id="{elem}"' in html
    assert 'link("tool-completion",openCompletion)' in js
    assert '/api/map/completion?' in js
    assert 'report.inventoryGeneration===(state.legalOwnership?.generation??0)' in js
    assert 'id="completion-check-' not in html
    assert '<option value="combined">' not in html
    # Category labels are generated from the API groups, not a duplicate select.
    assert 'label.textContent=group.title' in js
    assert '$("completion-category").textContent=report.groups.find(g=>g.key===state.completionGroup)?.title' in js

    assert 'id="completion-filter"' not in html and 'id="completion-pending"' not in html
    assert 'id="completion-metrics"' in html
    assert 'state.completionGroup=group.key' in js
    assert 'id="recon-side-force"' in html
    assert '$("recon-side-force").checked=$("recon-force").checked' in js
    assert '$("recon-force").checked=$("recon-side-force").checked' in js
    assert '$("recon-force").dispatchEvent(new Event("change"))' in js
