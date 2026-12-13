"""Web API (Starlette) black-box tests on a temporary database: CRUD, drag semantics, cost, S-curve, export, errors."""
from __future__ import annotations

import base64

import pytest
from starlette.testclient import TestClient

from pmsched.webapi import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(db_path=tmp_path / "web.db", output_dir=tmp_path / "out")
    with TestClient(app) as c:
        yield c


def ok(res, status=200):
    body = res.json()
    assert res.status_code == status, body
    assert "error" not in body, body
    return body


def build(client, name="Web demo"):
    pid = ok(client.post("/api/projects", json={"name": name, "plan_start": "2026-01-05"}))["id"]
    ok(client.post(f"/api/projects/{pid}/wbs", json={"code": "1", "name": "Design"}))
    ok(client.post(f"/api/projects/{pid}/wbs", json={"code": "1.1", "name": "Basic"}))
    a1 = ok(client.post(f"/api/projects/{pid}/activities", json={"code": "A100", "name": "Basic design", "wbs": "1.1", "duration": 5}))
    a2 = ok(client.post(f"/api/projects/{pid}/activities", json={"code": "A200", "name": "Detail design", "wbs": "1.1", "duration": 3,
                                                                 "predecessors": "A100FS"}))
    log = ok(client.post(f"/api/projects/{pid}/schedule", json={}))
    return pid, a1["id"], a2["id"], log


def test_health_and_projects(client):
    assert ok(client.get("/api/health"))["ok"] is True
    pid, a1, a2, log = build(client)
    assert log["start"] == "2026-01-05" and log["finish"] == "2026-01-14"            # Mon 05 -> Thu 14 Jan 2026
    ps = ok(client.get("/api/projects"))["projects"]
    assert [p["id"] for p in ps] == [pid] and ps[0]["n_activities"] == 2
    p = ok(client.get(f"/api/projects/{pid}"))
    assert p["must_finish_by"] is None
    ok(client.patch(f"/api/projects/{pid}", json={"must_finish_by": "2026-01-10", "status": "active"}))
    log = ok(client.post(f"/api/projects/{pid}/schedule", json={}))
    assert log["finish_vs_must_finish_by"] == 2 and log["n_negative_float"] >= 1    # Mon 12 + Tue 13.. = 2 working days late
    ok(client.patch(f"/api/projects/{pid}", json={"must_finish_by": "none"}))
    assert ok(client.get(f"/api/projects/{pid}"))["must_finish_by"] is None
    assert pid and a1 and a2


def test_edit_logic_and_drag_semantics(client):
    pid, a1, a2, _ = build(client)
    rows = ok(client.get(f"/api/projects/{pid}/rows"))["rows"]
    acts = {r["code"]: r for r in rows if r["kind"] == "activity"}
    assert [r["code"] for r in rows][:3] == ["1", "1.1", "A100"] and acts["A200"]["predecessors"] == "A100FS"

    r = ok(client.patch(f"/api/activities/{a1}", json={"duration": 7}))               # inline edit reschedules
    assert r["start"] == "2026-01-05" and r["finish"] == "2026-01-13" and r["schedule"]["finish"] == "2026-01-16"

    r = ok(client.post(f"/api/activities/{a2}/drag", json={"start": "2026-01-20"}))    # drag the bar -> start_on constraint
    assert r["start"] == "2026-01-20" and r["constraint"].startswith("start_on") and r["schedule"]["finish"] == "2026-01-22"
    r = ok(client.post(f"/api/activities/{a2}/drag", json={"finish": "2026-01-26"}))   # drag the right edge -> duration
    assert r["duration"] == 5.0 and r["finish"] == "2026-01-26"
    err = client.post(f"/api/activities/{a2}/drag", json={"finish": "2026-01-19"}).json()
    assert "error" in err

    ok(client.delete(f"/api/projects/{pid}/logic?pred=A100&succ=A200"))
    r = ok(client.patch(f"/api/activities/{a2}", json={"constraint_type": "", "predecessors": "A100SS+2", "remove_predecessors": True}))
    assert r["constraint"] is None and r["predecessors"] == "A100SS+2" and r["start"] == "2026-01-07"
    bad = client.patch(f"/api/activities/{a2}", json={"predecessors": "NOPE, A100", "remove_predecessors": True}).json()
    assert "error" in bad
    assert ok(client.get(f"/api/activities/{a2}"))["predecessors"] == "A100SS+2"       # a failed replace keeps the old logic
    detail = ok(client.get(f"/api/activities/{a2}"))
    assert detail["pred_detail"] == [{"code": "A100", "type": "SS", "lag": 2.0}]
    ok(client.post(f"/api/projects/{pid}/logic", json={"pred": "A100", "succ": "A200", "type": "FF", "lag": 1}))
    assert len(ok(client.get(f"/api/activities/{a2}"))["pred_detail"]) == 2
    ok(client.delete(f"/api/projects/{pid}/logic?pred=A100&succ=A200&type=FF"))
    assert len(ok(client.get(f"/api/activities/{a2}"))["pred_detail"]) == 1


def test_wbs_calendar_progress_baseline(client):
    pid, a1, a2, _ = build(client)
    ok(client.patch("/api/wbs/1", json={"name": "Engineering"}))
    w = {x["code"]: x for x in ok(client.get(f"/api/projects/{pid}/wbs"))["wbs"]}
    assert w["1"]["name"] == "Engineering" and w["1.1"].get("level") == 1
    ok(client.post(f"/api/projects/{pid}/calendars", json={"name": "Site 6d", "week_mask": "mon-sat", "holidays": "2026-01-13"}))
    cals = {c["name"]: c for c in ok(client.get(f"/api/projects/{pid}/calendars"))["calendars"]}
    assert cals["Site 6d"]["week_mask"] == "1111110" and cals["Site 6d"]["n_holidays"] == 1
    ok(client.patch(f"/api/activities/{a2}", json={"calendar": "Site 6d"}))

    r = ok(client.post(f"/api/projects/{pid}/progress", json={"data_date": "2026-01-08", "updates": [{"id": "A100", "pct": 60}]}))
    assert r["schedule"]["data_date"] == "2026-01-08"
    bl = ok(client.post(f"/api/projects/{pid}/baselines", json={"name": "BL1"}))
    assert bl["name"] == "BL1" and bl["n_activities"] == 2
    assert [b["name"] for b in ok(client.get(f"/api/projects/{pid}/baselines"))["baselines"]] == ["BL1"]
    cmp = ok(client.get(f"/api/projects/{pid}/baselines/{bl['name']}/compare"))
    assert cmp["n_compared"] == 2 and cmp["spi"] is not None
    rows = ok(client.get(f"/api/projects/{pid}/rows?baseline=BL1"))["rows"]
    assert all(r["baseline"] for r in rows if r["kind"] == "activity")
    ok(client.delete(f"/api/projects/{pid}/baselines/{bl['name']}"))
    assert ok(client.get(f"/api/projects/{pid}/baselines"))["baselines"] == []


def test_cost_resources_scurve(client):
    pid, a1, a2, log = build(client)
    ok(client.patch(f"/api/activities/{a1}/cost", json={"budget": 1000}))
    ok(client.patch(f"/api/activities/{a2}/cost", json={"budget": 500}))
    ok(client.patch(f"/api/activities/{a1}/cost", json={"actual": 400}))             # budget kept when only actual is written
    c = ok(client.get(f"/api/projects/{pid}/cost"))
    assert c["summary"]["total"]["budget_cost"] == 1500 and c["summary"]["total"]["actual_cost"] == 400
    assert {a["code"]: a["budget"] for a in c["activities"]} == {"A100": 1000, "A2" + "00": 500}
    s = ok(client.get(f"/api/projects/{pid}/scurve"))
    assert s["bac"] == 1500 and s["n_loaded"] == 2 and s["daily"][-1]["pv"] == 1500
    assert s["ev"] == 0 and s["ac"] == 400 and s["cpi"] == 0 and s["eac"] is None   # money spent, nothing earned
    png = client.get(f"/api/projects/{pid}/scurve.png")
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")

    res = ok(client.post(f"/api/projects/{pid}/resources", json={"name": "Pipe fitter", "code": "FIT", "type": "labor", "unit": "h", "rate": 500}))
    rid = res["id"]
    ok(client.post(f"/api/projects/{pid}/assignments", json={"activity": "A100", "resource": "FIT", "budget_units": 24, "actual_units": 10}))
    x = ok(client.get(f"/api/projects/{pid}/assignments"))["assignments"]
    assert len(x) == 3 and {a["resource"] for a in x} == {"COST", "FIT"}                       # COST on A100 + A200, FIT on A100
    fit = next(a for a in x if a["resource"] == "FIT")
    assert fit["activity"] == "A100" and fit["budget_units"] == 24 and fit["actual_units"] == 10
    assert ok(client.get(f"/api/projects/{pid}/cost"))["summary"]["total"]["budget_cost"] == 1500 + 24 * 500
    r = ok(client.patch(f"/api/resources/{rid}", json={"rate": 600, "max_per_day": 8}))
    assert r["rate"] == 600 and r["max_per_day"] == 8
    assert ok(client.get(f"/api/projects/{pid}/resource-usage"))["weekly"]
    # budget by WBS heading, spread over its activities by duration
    sp = ok(client.post(f"/api/projects/{pid}/cost/spread", json={"wbs": "1", "total": 800, "rule": "duration"}))
    assert sp["n_activities"] == 2 and sum(a["budget"] for a in sp["activities"]) == 800
    acts = {a["code"]: a for a in ok(client.get(f"/api/projects/{pid}/cost"))["activities"]}
    assert acts["A100"]["budget"] == 14900 and acts["A200"]["budget"] == 300            # COST 500 + fitter 24 h x 600 · COST 300
    assert ok(client.post(f"/api/projects/{pid}/cost/spread", json={"total": 0}))["n_activities"] == 2
    ok(client.delete(f"/api/projects/{pid}/assignments?activity=A100&resource=FIT"))
    ok(client.delete(f"/api/resources/{rid}"))
    assert all(r["code"] != "FIT" for r in ok(client.get(f"/api/projects/{pid}/resources"))["resources"])


def test_export_import_and_errors(client):
    pid, a1, a2, _ = build(client)
    res = ok(client.post(f"/api/projects/{pid}/export", json={"fmt": "json"}))
    assert res["url"].startswith("/files/") and client.get(res["url"]).status_code == 200
    res = ok(client.post(f"/api/projects/{pid}/export", json={"fmt": "pdf", "notes": "line one\nline two"}))
    assert res["n_pages"] >= 3 and res["draft"] is True and client.get(res["url"]).content.startswith(b"%PDF")
    blob = base64.b64encode(b"id,name,duration,predecessors\nB1,First,2,\nB2,Second,3,B1\n").decode()
    imp = ok(client.post("/api/import", json={"filename": "plan.csv", "content_b64": blob, "name": "Imported plan"}))
    assert imp["project_id"] != pid
    assert len([r for r in ok(client.get(f"/api/projects/{imp['project_id']}/rows"))["rows"] if r["kind"] == "activity"]) == 2

    assert client.get("/api/projects/9999").json()["error"]
    assert client.get(f"/api/projects/{pid}/rows?baseline=nope").json()["error"]
    assert client.post(f"/api/projects/{pid}/activities", json={"code": "A100", "name": "dup"}).json()["error"]
    assert client.post(f"/api/projects/{pid}/export", json={"fmt": "exe"}).json()["error"]
    assert client.post("/api/projects", json={"name": ""}).json()["error"]
    ok(client.delete(f"/api/activities/{a2}"))
    assert next(p for p in ok(client.get("/api/projects"))["projects"] if p["id"] == pid)["n_activities"] == 1
    ok(client.delete(f"/api/projects/{pid}"))
    assert all(p["id"] != pid for p in ok(client.get("/api/projects"))["projects"])
