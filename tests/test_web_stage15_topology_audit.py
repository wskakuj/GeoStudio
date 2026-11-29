"""Stage 15: read-only topology diagnostics and GEO-MAP Ls forest grouping."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import MapBuilder
from geostudio.web_app.data import PreviewWorkspace
from geostudio.web_app.server import create_app


def _square(x0,y0,x1,y1):
    return [(x0,y0),(x0,y1),(x1,y1),(x1,y0)]


def test_forest_grades_from_both_5220_and_5230_and_both_label_fields():
    original=(MapBuilder()
        .object("5220","FOREST-A",{"A1":"Ls","A2":"LsVI"},_square(0,0,8,8))
        .object("5230","FOREST-B",{"A1":"LsV","A2":"LsV"},_square(10,0,18,8))
        .object("5220","FOREST-C",{"A1":"Ls","A2":""},_square(20,0,28,8))
        .object("5230","FOREST-D",{"A1":"R","A2":"LsIV"},_square(30,0,38,8))
        .object("5230","SOIL",{"A1":"R","A2":"RV"},_square(40,0,48,8))
        .build())
    ws=PreviewWorkspace()
    meta=ws.load_map(original,"forest.MAP")
    forest=meta["forestClasses"]
    assert forest=={"Ls":1,"LsIV":1,"LsV":1,"LsVI":1}
    uses={x["key"] for x in meta["landUseClasses"]}
    assert uses=={"rv"}
    assert {f["layer"] for f in ws.viewport(tuple(meta["bounds"]))["features"]}=={
        "Użytki Leśne","Użytki"}
    assert ws.export_copy(ws.editing_status()["documentToken"])[1]==original


def test_topology_finds_real_errors_and_avoids_foreign_code_false_positives():
    source=(MapBuilder(ext=(5000,0,0,200,200))
        # Exact duplicate same code and A1/A2, plus an overlapping
        # neighboring parcel with a different shape.
        .object("5216","P-1",{"A1":"d"},_square(0,0,10,10))
        .object("5216","P-2",{"A1":"d"},_square(0,0,10,10))
        .object("5216","P-3",{"A1":"d"},_square(5,5,15,15))
        # 12 mm slit between parallel 10-m boundaries, same code.
        .object("5220","U-1",{"A1":"R","A2":"RV"},
                _square(30,0,40,10))
        .object("5220","U-2",{"A1":"R","A2":"RVI"},
                _square(30,10.012,40,20.012))
        # Touching buildings: point (60,5) is on B-1 edge but
        # absent from its explicit P vertices (T-junction).
        .object("5310","B-1",{"A1":"m"},_square(50,0,60,10))
        .object("5310","B-2",{"A1":"m"},
                [(60,0),(60,5),(70,5),(70,0)])
        .object("5310","OPEN",{"A1":"m"},
                [(80,0),(80,10),(90,10)],closed=False)
        .object("5310","INVALID",{"A1":"m"},
                [(100,0),(110,10),(100,10),(110,0)])
        # Different code overlapping first parcel is legitimate and
        # MUST NOT create extra same-code overlap flags.
        .object("5230","FOREIGN",{"A1":"dr"},
                _square(0,0,10,10))
        .build())
    ws=PreviewWorkspace()
    meta=ws.load_map(source,"geometry.MAP")
    result=ws.topology_audit(ws.editing_status()["documentToken"],
                             ws.editing_status()["revision"])
    kinds={issue["kind"] for issue in result["issues"]}
    assert {"duplicate","overlap","gap","node","open","invalid"}<=kinds
    assert result["checked"]==10
    assert not result["skippedObjects"]
    assert result["documentToken"]==ws.editing_status()["documentToken"]
    assert result["revision"]==0
    dup=[i for i in result["issues"] if i["kind"]=="duplicate"]
    assert len(dup)>=1
    assert dup[0]["canDeleteDuplicate"] is True
    assert len(dup[0]["ids"])==2
    assert not any("FOREIGN" in issue["ids"] for issue in result["issues"])
    for issue in result["issues"]:
        assert issue["bounds"][2]>=issue["bounds"][0]
        assert issue["bounds"][3]>=issue["bounds"][1]
        assert isinstance(issue["location"]["x"],(float,int))
        assert isinstance(issue["location"]["y"],(float,int))
    assert ws.export_copy(ws.editing_status()["documentToken"])[1]==source


def test_equal_shapes_with_different_attributes_are_not_safe_to_delete():
    source=(MapBuilder()
        .object("5310","B-1",{"A1":"100","A2":"Budynek A"},
                _square(0,0,10,10))
        .object("5310","B-2",{"A1":"101","A2":"Budynek B"},
                _square(0,0,10,10))
        .build())
    ws=PreviewWorkspace()
    ws.load_map(source,"different-attributes.MAP")
    state=ws.editing_status()
    result=ws.topology_audit(state["documentToken"],state["revision"])
    identical=[x for x in result["issues"] if x["kind"]=="duplicate"]
    assert identical and all(
        x["canDeleteDuplicate"] is False for x in identical)
    assert ws.export_copy(state["documentToken"])[1]==source


def test_topology_does_not_flag_cross_code_shared_vertices():
    source=(MapBuilder()
        .object("5216","P-1",{},_square(0,0,10,10))
        .object("5310","B-1",{},_square(0,0,10,10))
        .build())
    ws=PreviewWorkspace()
    ws.load_map(source,"good.MAP")
    state=ws.editing_status()
    result=ws.topology_audit(state["documentToken"],state["revision"])
    assert result["issues"]==[]
    assert ws.export_copy(state["documentToken"])[1]==source


def test_topology_revision_token_validation_and_limit():
    ws=PreviewWorkspace()
    ws.load_map(MapBuilder().object("5310","A",{},
        _square(0,0,10,10)).build(),"test.MAP")
    state=ws.editing_status()
    with pytest.raises(RuntimeError,match="Mapa zmieniła"):
        ws.topology_audit(state["documentToken"],state["revision"]+1)
    with pytest.raises(ValueError,match="Limit"):
        ws.topology_audit(state["documentToken"],state["revision"],0)


def test_local_api_blocks_unauthenticated_and_stale_topology_requests():
    app=create_app()
    source=MapBuilder().object("5310","A",{},_square(0,0,10,10)).build()
    with TestClient(app) as client:
        auth={"X-GeoStudio-Token":app.state.api_token}
        loaded=client.post("/api/map",headers={**auth,"X-Map-Name":"test.MAP"},
                           content=source)
        assert loaded.status_code==200,loaded.text
        meta=loaded.json()
        params={"documentToken":meta["documentToken"],
                "revision":meta["revision"],"limit":50}
        assert client.get("/api/topology/audit",params=params).status_code==403
        response=client.get("/api/topology/audit",params=params,headers=auth)
        assert response.status_code==200,response.text
        assert response.json()["issues"]==[]
        assert client.get("/api/topology/audit",headers=auth,params={
            **params,"revision":meta["revision"]+1}).status_code==409


def test_map_audit_ui_has_live_list_and_manual_fix_actions():
    root=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(root/"index.html").read_text(encoding="utf-8")
    js=(root/"map.js").read_text(encoding="utf-8")
    css=(root/"styles.css").read_text(encoding="utf-8")
    for name in (
        "tool-topology-scan","topology-panel",
        "topology-issues","topology-filter","topology-rescan","topology-edit",
        "topology-delete-duplicate"
    ):
        assert f'id="{name}"' in html
    assert 'id="tool-topology-list"' not in html
    assert "Centrum kontroli mapy" in html
    assert "Kontrola poligonów" in html
    assert "/api/topology/audit?" in js
    assert "drawTopologyHighlight(features)" in js
    assert "function focusTopologyIssue(issue)" in js
    assert "function removeTopologyDuplicate()" in js
    assert "className=\"topology-issue\"" in js
    assert ".topology-panel" in css



def test_quality_center_scopes_codes_and_checks_attributes_without_mutation():
    source=(MapBuilder()
        .object("5216","PARCEL",{},_square(0,0,20,20))
        .object("5310","A",{"A1":""},_square(0,0,4,4))
        .object("5310","B",{"A1":" 12 "},_square(5,0,9,4))
        .object("5310","C",{"A1":"12"},_square(10,0,14,4))
        .object("5220","U",{"A1":"R"},_square(21,0,25,4))
        .object("5230","K",{"A2":"RV"},_square(30,0,34,4))
        .object("5214","OTHER",{},[(0,0),(1,1)],closed=False)
        .build())
    ws=PreviewWorkspace()
    ws.load_map(source,"quality.MAP")
    state=ws.editing_status()
    def report(**options):
        return ws.topology_audit(state["documentToken"],state["revision"],**options)
    full=report(code="all",attributes=True)
    assert full["checkedByCode"]=={"5216":1,"5310":3,"5220":1,"5230":1}
    assert full["checked"]==6 and full["scope"]=="all"
    assert full["counts"]=={"missing_a1":1}
    assert full["issues"][0]["nativeIds"]==["A"]
    assert full["issues"][0]["a1"]==[""]
    assert full["severityCounts"]=={"medium":1}
    assert full["analysisComplete"]
    assert report(code="5216",attributes=True)["issues"]==[]
    repeat=report(code="5310",attributes=True,repeated_a1=True)
    assert repeat["counts"]=={"missing_a1":1,"repeated_a1":2}
    assert repeat["severityCounts"]["info"]==2
    assert {x["nativeIds"][0] for x in repeat["issues"] if x["kind"]=="repeated_a1"}=={"B","C"}
    assert all(not x["canDeleteDuplicate"] for x in repeat["issues"])
    assert report(code="5310",attributes=True,repeated_a1=True,kind="repeated_a1",limit=1)["omittedResults"]==1
    assert ws.editing_status()==state
    assert ws.export_copy(state["documentToken"])[1]==source


def test_quality_center_duplicate_id_disables_safe_deletion():
    source=(MapBuilder()
        .object("5310","SAME",{"A1":"12"},_square(0,0,4,4))
        .object("5310","SAME",{"A1":"12"},_square(0,0,4,4))
        .build())
    ws=PreviewWorkspace()
    ws.load_map(source,"ids.MAP")
    state=ws.editing_status()
    result=ws.topology_audit(state["documentToken"],state["revision"],code="all",attributes=True)
    assert result["counts"]["duplicate_id"]==2
    duplicates=[i for i in result["issues"] if i["kind"]=="duplicate"]
    assert len(duplicates)==1 and not duplicates[0]["canDeleteDuplicate"]
    assert ws.export_copy(state["documentToken"])[1]==source


def test_quality_center_type_filter_does_not_hide_counts_or_skip_geometry():
    source=(MapBuilder()
        .object("5310","A",{},_square(0,0,4,4))
        .object("5310","B",{},_square(0,0,4,4))
        .build())
    ws=PreviewWorkspace()
    ws.load_map(source,"filter.MAP")
    state=ws.editing_status()
    result=ws.topology_audit(state["documentToken"],state["revision"],limit=1,
                             code="all",attributes=True,kind="duplicate")
    assert result["counts"]["missing_a1"]==2
    assert result["counts"]["duplicate"]==1
    assert result["matching"]==1
    assert result["omittedResults"]==0 and result["analysisComplete"]
    assert result["issues"][0]["kind"]=="duplicate"


def test_quality_center_api_scopes_and_validates_kind():
    app=create_app()
    source=(MapBuilder()
        .object("5216","P",{},_square(0,0,10,10))
        .object("5310","A",{},_square(0,0,4,4))
        .build())
    with TestClient(app) as client:
        auth={"X-GeoStudio-Token":app.state.api_token}
        meta=client.post("/api/map",headers={**auth,"X-Map-Name":"test.MAP"},content=source).json()
        params={"documentToken":meta["documentToken"],"revision":meta["revision"],
                "code":"all","kind":"missing_a1","attributes":True}
        response=client.get("/api/topology/audit",params=params,headers=auth)
        assert response.status_code==200,response.text
        assert response.json()["checked"]==2
        assert response.json()["issues"][0]["kind"]=="missing_a1"
        assert client.get("/api/topology/audit",headers=auth,params={**params,"code":"5214"}).status_code==400
        assert client.get("/api/topology/audit",headers=auth,params={**params,"kind":"bad"}).status_code==400


def test_quality_center_reports_analysis_limits_separately_from_result_limit(monkeypatch):
    from geostudio.web_app import topology_audit
    monkeypatch.setattr(topology_audit,"MAX_PAIR_CHECKS",1)
    source=(MapBuilder()
        .object("5310","A",{"A1":"1"},_square(0,0,4,4))
        .object("5310","B",{"A1":"2"},_square(0,0,4,4))
        .object("5310","C",{"A1":"3"},_square(0,0,4,4))
        .build())
    ws=PreviewWorkspace()
    ws.load_map(source,"limited.MAP")
    state=ws.editing_status()
    result=ws.topology_audit(state["documentToken"],state["revision"],code="all",attributes=True)
    assert result["pairChecks"]==1
    assert result["analysisComplete"] is False
    assert "pair_limit" in result["partialReasons"]
    assert result["omittedResults"]==0 and result["truncated"]



def test_quality_center_ui_wires_scope_filters_navigation_and_stale_guard():
    root=Path(__file__).resolve().parents[1]/"geostudio/web_app/static"
    html=(root/"index.html").read_text(encoding="utf-8")
    js=(root/"map.js").read_text(encoding="utf-8")
    for name in ("topology-scope","topology-repeat-a1","topology-high","topology-medium",
                 "topology-info","topology-search","topology-prev","topology-next",
                 "topology-edit-label","topology-result-count"):
        assert f'id="{name}"' in html
        assert f'"{name}"' in js
    assert "function topologyCurrent(" in js
    assert "report.scope===$" in js
    assert "function changeTopologyFilter(" in js
    assert "report.omittedResults" in js
    assert '''toggleInspectorEdit(true);$("inspector-edit-fields").querySelector('input[data-field="A1"]')?.focus()''' in js
    assert "queueMicrotask(scanTopology)" not in js
    assert "state.auditReport!==report" in js



def test_quality_center_missing_id_redundant_vertex_and_a1_repair():
    source=(MapBuilder()
        .object("5310","",{"A1":"9"},_square(0,0,4,4))
        .object("5310","A",{"A1":""},[(5,0),(5,0),(5,4),(9,4),(9,0)])
        .build())
    ws=PreviewWorkspace()
    ws.load_map(source,"repair.MAP")
    state=ws.editing_status()
    result=ws.topology_audit(state["documentToken"],state["revision"],code="5310",attributes=True)
    assert result["counts"]["missing_id"]==1
    assert result["counts"]["missing_a1"]==1
    assert result["counts"]["repeated_vertex"]==1
    assert ws.export_copy(state["documentToken"])[1]==source
    fid=next(i["ids"][0] for i in result["issues"] if i["kind"]=="missing_a1")
    changed=ws.edit_fields(fid,{"A1":"17"},document_token=state["documentToken"],revision=state["revision"])
    assert changed["revision"]!=state["revision"]
    with pytest.raises(RuntimeError,match="Mapa zmieniła"):
        ws.topology_audit(state["documentToken"],state["revision"],code="5310",attributes=True)
    new=ws.topology_audit(state["documentToken"],changed["revision"],code="5310",attributes=True)
    assert "missing_a1" not in new["counts"]
    assert new["counts"]["repeated_vertex"]==1


def test_quality_center_isolated_between_open_map_tabs():
    app=create_app(multi_document=True)
    with TestClient(app) as client:
        auth={"X-GeoStudio-Token":app.state.api_token}
        first=client.get("/api/documents",headers=auth).json()["documents"][0]
        second=client.post("/api/documents",headers=auth).json()["id"]
        def load(key, a1):
            headers={**auth,"X-GeoStudio-Document":key}
            raw=MapBuilder().object("5310","A",{"A1":a1},_square(0,0,4,4)).build()
            response=client.post("/api/map",headers={**headers,"X-Map-Name":"test.MAP"},content=raw)
            assert response.status_code==200,response.text
            state=response.json()
            return headers,{"documentToken":state["documentToken"],"revision":state["revision"],
                            "code":"all","attributes":True}
        h1,p1=load(first,"")
        h2,p2=load(second,"15")
        assert client.get("/api/topology/audit",headers=h1,params=p1).json()["counts"]=={"missing_a1":1}
        assert client.get("/api/topology/audit",headers=h2,params=p2).json()["counts"]=={}
        assert client.get("/api/topology/audit",headers=h2,params=p1).status_code==409
