"""REST API + static single-page app for pmsched (Starlette + uvicorn, both already required by the MCP server).

Run with `pmsched web` (CLI) or `uvicorn pmsched.webapi:app`. Every request opens its own `Service` (own SQLite
connection) inside the threadpool, so the web UI and the Hermes MCP server can share one database file.
User errors come back as {"error": "..."} with HTTP 400.
"""
from __future__ import annotations

import base64
import json
import os
import sqlite3
from datetime import date, datetime
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import scurve
from .service import PMError, Service

WEB_DIR = Path(__file__).with_name("web")
NO_STORE = {"Cache-Control": "no-store"}
EDITABLE = ("name", "duration", "wbs", "calendar", "responsible", "notes", "type", "status", "pct", "remaining",
            "actual_start", "actual_finish", "constraint_type", "constraint_date", "predecessors", "remove_predecessors", "weight")
DRAG_FIELDS = ("start", "finish")


# ------------------------------------------------------------------ helpers
def _preds(v):
    if v is None or v == "":
        return []
    if isinstance(v, str):
        return [p.strip() for p in v.replace("\n", ",").split(",") if p.strip()]
    return list(v)


def _num(v, default=None):
    if v is None or v == "":
        return default
    return float(v)


def _act_row(svc, aid) -> dict:
    row = svc._one("SELECT * FROM activities WHERE id=?", (int(aid),))
    if not row:
        raise PMError(f"activity id {aid} not found")
    return row


def snapshot_db(db_path: Path) -> Path | None:
    """Daily copy of the database into data/backups/ (sqlite backup API = consistent even while others write)."""
    if not db_path.exists():
        return None
    dst = db_path.parent / "backups" / f"{db_path.stem}-{datetime.now():%Y%m%d}.db"
    if dst.exists():
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as src, sqlite3.connect(str(dst)) as out:
        src.backup(out)
    return dst


# ------------------------------------------------------------------ endpoint factory
def create_app(db_path=None, output_dir=None):
    cfg = {"db": db_path or os.environ.get("PMSCHED_COMMUNITY_DB") or None,
           "out": output_dir or os.environ.get("PMSCHED_COMMUNITY_OUTPUT") or None}
    out_dir = Path(cfg["out"]) if cfg["out"] else Path(Service(db_path=cfg["db"]).output_dir)

    def endpoint(fn):
        async def ep(request: Request):
            try:
                body = {}
                if request.method in ("POST", "PATCH", "PUT"):
                    raw = await request.body()
                    if raw:
                        body = json.loads(raw)
                        if not isinstance(body, dict):
                            raise PMError("JSON body must be an object")
                query = dict(request.query_params)

                def work():
                    s = Service(db_path=cfg["db"], output_dir=cfg["out"])
                    try:
                        return fn(s, request.path_params, query, body)
                    finally:
                        s.close()

                res = await run_in_threadpool(work)
                if isinstance(res, Response):
                    res.headers.setdefault("Cache-Control", "no-store")
                    return res
                return JSONResponse(res, headers=NO_STORE)
            except (PMError, ValueError, FileNotFoundError, KeyError, json.JSONDecodeError, sqlite3.Error) as e:
                return JSONResponse({"error": str(e).strip("'")}, status_code=400, headers=NO_STORE)
        return ep

    # ---- projects
    def health(s, pp, q, b):
        s.list_projects()
        return {"ok": True, "db": str(s.db_path), "output_dir": str(s.output_dir), "n_projects": len(s.list_projects())}

    def projects_post(s, pp, q, b):
        return s.create_project(b.get("name") or "", plan_start=b.get("plan_start") or None, description=b.get("description") or "",
                                must_finish_by=b.get("must_finish_by") or None,
                                critical_method=b.get("critical_method") or "longest_path", status=b.get("status") or "planned")

    def project_patch(s, pp, q, b):
        fields = {k: v for k, v in b.items() if k in ("data_date", "must_finish_by", "name", "description", "status", "critical_method")}
        if str(fields.get("must_finish_by", "x")).lower() in ("none", ""):
            s._update("projects", s._project(pp["pid"])["id"], {"must_finish_by": None})
            fields.pop("must_finish_by")
        return s.update_project(pp["pid"], **fields) if fields else s._project_summary(s._project(pp["pid"]))

    # ---- wbs / calendars
    def wbs_post(s, pp, q, b):
        return s.add_wbs(pp["pid"], b.get("code") or "", name=b.get("name") or None, parent=b.get("parent") or None)

    def wbs_patch(s, pp, q, b):
        row = s._one("SELECT * FROM wbs WHERE id=?", (int(pp["wid"]),))
        if not row:
            raise PMError(f"wbs id {pp['wid']} not found")
        fields = {k: b[k] for k in ("name", "parent", "sort_order") if k in b}
        return s.update_wbs(row["project_id"], row["id"], **fields) if fields else row

    def wbs_delete(s, pp, q, b):
        row = s._one("SELECT * FROM wbs WHERE id=?", (int(pp["wid"]),))
        if not row:
            raise PMError(f"wbs id {pp['wid']} not found")
        return s.delete_wbs(row["project_id"], row["id"])

    def calendar_post(s, pp, q, b):
        return s.upsert_calendar(pp["pid"], b.get("name") or "", week_mask=b.get("week_mask"), holidays=b.get("holidays"),
                                 add_holidays=b.get("add_holidays"), exception_workdays=b.get("exception_workdays"),
                                 add_exception_workdays=b.get("add_exception_workdays"), set_default=bool(b.get("set_default")))

    # ---- activities / logic
    def activity_post(s, pp, q, b):
        code = b.get("code") or b.get("id") or ""
        return s.add_activity(pp["pid"], code, name=b.get("name"), wbs=b.get("wbs"), duration=_num(b.get("duration"), 1),
                              type=b.get("type") or "task", predecessors=_preds(b.get("predecessors")), calendar=b.get("calendar"),
                              constraint_type=b.get("constraint_type"), constraint_date=b.get("constraint_date"),
                              responsible=b.get("responsible"), notes=b.get("notes") or "", pct=_num(b.get("pct"), 0),
                              actual_start=b.get("actual_start"), actual_finish=b.get("actual_finish"), auto_wbs=True)

    def activity_patch(s, pp, q, b):
        a = _act_row(s, pp["aid"])
        fields = {k: v for k, v in b.items() if k in EDITABLE}
        if "predecessors" in fields:
            fields["predecessors"] = _preds(fields["predecessors"])
        out = s.update_activity(a["project_id"], a["id"], **fields) if fields else s.activity_get(a["project_id"], a["id"])
        if fields and b.get("schedule", True):
            log = s.schedule(a["project_id"])
            out = s.activity_get(a["project_id"], a["id"])          # dates as they are AFTER rescheduling
            out["schedule"] = log
        return out

    def activity_drag(s, pp, q, b):
        """Gantt drag: a new start pins the activity (constraint start_on, P6 behaviour); a new finish sets the duration
        in working days on the activity calendar. Reschedules and returns the activity + schedule log."""
        from .calendar import to_date
        a = _act_row(s, pp["aid"])
        pid = a["project_id"]
        cal = s._calendar_obj(a["calendar_id"] or s._project(pid)["default_calendar_id"])
        if b.get("start"):
            s.update_activity(pid, a["id"], constraint_type="start_on", constraint_date=to_date(b["start"]).isoformat())
            a = _act_row(s, a["id"])
        if b.get("finish") and a["type"] not in ("start_milestone", "finish_milestone"):
            start = to_date(b.get("start") or a["early_start"])
            finish = to_date(b["finish"])
            dur = cal.workdays_between(start, finish) if finish >= start else 0
            if dur < 1:
                raise PMError("an activity needs at least one working day")
            s.update_activity(pid, a["id"], duration=float(dur))
        log = s.schedule(pid)
        out = s.activity_get(pid, a["id"])
        out["schedule"] = log
        return out

    def activity_delete(s, pp, q, b):
        a = _act_row(s, pp["aid"])
        return s.delete_activity(a["project_id"], a["id"])

    def logic_post(s, pp, q, b):
        return s.add_logic(pp["pid"], b.get("pred") or "", b.get("succ") or "",
                           rel_type=(b.get("type") or None) if (b.get("type") or "FS") != "FS" else None, lag=_num(b.get("lag"), None))

    def logic_delete(s, pp, q, b):
        return s.remove_logic(pp["pid"], q.get("pred") or b.get("pred") or "", q.get("succ") or b.get("succ") or "",
                              rel_type=(q.get("type") or b.get("type") or None) or None)

    # ---- schedule / progress / baselines
    def schedule_post(s, pp, q, b):
        return s.schedule(pp["pid"], data_date=b.get("data_date") or None, autocompute_actuals=bool(b.get("autocompute_actuals")))

    def progress_post(s, pp, q, b):
        ups = []
        for u in b.get("updates") or []:
            d = dict(u)
            if "id" in d and "code" not in d:
                d["code"] = d.pop("id")
            if "pct" in d and d["pct"] == "":
                d.pop("pct")
            ups.append(d)
        return s.update_progress(pp["pid"], ups, data_date=b.get("data_date") or None)

    # ---- resources / cost / S-curve
    def assignments(s, pp, q, b):
        return {"assignments": s._all(
            "SELECT x.id, x.activity_id, a.code activity, r.id resource_id, r.code resource, r.name resource_name, r.unit, r.rate, "
            "x.budget_units, x.actual_units FROM assignments x JOIN activities a ON a.id=x.activity_id "
            "JOIN resources r ON r.id=x.resource_id WHERE a.project_id=? ORDER BY a.sort_order, a.code, r.code", (s._project(pp["pid"])["id"],))}

    def assignment_post(s, pp, q, b):
        res = s.assign(pp["pid"], b.get("activity") or "", b.get("resource") or "", _num(b.get("budget_units"), 0), _num(b.get("actual_units")))
        res.update({"project_id": s._project(pp["pid"])["id"]})
        return res

    def assignment_delete(s, pp, q, b):
        return s.unassign(pp["pid"], q.get("activity") or "", q.get("resource") or "")

    def resource_patch(s, pp, q, b):
        row = s._one("SELECT * FROM resources WHERE id=?", (int(pp["rid"]),))
        if not row:
            raise PMError(f"resource id {pp['rid']} not found")
        return s.resource_update(row["project_id"], row["id"], **{k: v for k, v in b.items() if k in ("name", "code", "rtype", "unit", "rate", "max_per_day")})

    def resource_delete(s, pp, q, b):
        row = s._one("SELECT * FROM resources WHERE id=?", (int(pp["rid"]),))
        if not row:
            raise PMError(f"resource id {pp['rid']} not found")
        return s.resource_delete(row["project_id"], row["id"])

    def cost(s, pp, q, b):
        pid = s._project(pp["pid"])["id"]
        items = scurve.cost_items(s, pid)
        acts = [{"id": a["id"], "code": a["code"], "name": a["name"], "wbs_id": a["wbs_id"], "pct": a["pct_complete"],
                 "type": a["type"], **items.get(a["id"], {"budget": 0.0, "actual": 0.0})}
                for a in s._all("SELECT * FROM activities WHERE project_id=? ORDER BY sort_order, code", (pid,))]
        return {"summary": s.cost_summary(pid), "activities": acts, "data_date": s._project(pid)["data_date"]}

    def activity_cost_patch(s, pp, q, b):
        a = _act_row(s, pp["aid"])
        return scurve.set_activity_cost(s, a["project_id"], a["id"], budget=_num(b.get("budget")), actual=_num(b.get("actual")))

    def cost_spread(s, pp, q, b):
        """Give a WBS heading (or the whole project) a budget and spread it over its activities:
        rule 'duration' (default, by original duration), 'equal', or 'weight' (activity weight, falling back to duration)."""
        pid = s._project(pp["pid"])["id"]
        total = _num(b.get("total"))
        if total is None or total < 0:
            raise PMError("total must be a number >= 0")
        rule = b.get("rule") or "duration"
        if rule not in ("duration", "equal", "weight"):
            raise PMError("rule must be duration, equal or weight")
        target = (b.get("wbs") or "").strip()
        acts = s._all("SELECT * FROM activities WHERE project_id=? ORDER BY sort_order, code", (pid,))
        if target:
            row = s._wbs_row(pid, target)
            parents = s._wbs_index(pid)["parents"]
            acts = [a for a in acts if a["wbs_id"] == row["id"] or row["id"] in parents.get(a["wbs_id"], [])]
        acts = [a for a in acts if a["type"] not in ("start_milestone", "finish_milestone")]
        if not acts:
            raise PMError("no activities with a duration under this WBS node")
        w = []
        for a in acts:
            dur = float(a["duration"] or 0)
            if rule == "equal":
                w.append(1.0)
            elif rule == "weight":
                w.append(float(a["weight"]) if a["weight"] is not None else dur)
            else:
                w.append(dur)
        if sum(w) <= 0:
            w = [1.0] * len(acts)
        given, out = 0.0, []
        for i, (a, wi) in enumerate(zip(acts, w)):
            share = round(total * wi / sum(w), 2) if i < len(acts) - 1 else round(total - given, 2)
            given += share
            out.append(scurve.set_activity_cost(s, pid, a["id"], budget=share))
        return {"wbs": target or None, "total": total, "rule": rule, "n_activities": len(out), "activities": out}

    def scurve_get(s, pp, q, b):
        return scurve.scurve(s, pp["pid"], q.get("baseline") or None)

    def scurve_png(s, pp, q, b):
        data = scurve.scurve(s, pp["pid"], q.get("baseline") or None)
        path = s._out_path(pp["pid"], "scurve", "png")
        scurve.render_png(data, path)
        return FileResponse(str(path), headers={"Cache-Control": "no-store"})

    def gantt_png(s, pp, q, b):
        path = s._out_path(pp["pid"], "gantt", "png")
        s.gantt(pp["pid"], fmt="png", baseline=q.get("baseline") or None, show_logic=str(q.get("logic", "")).lower() in ("1", "true"), path=path)
        return FileResponse(str(path), headers={"Cache-Control": "no-store"})

    # ---- import / export
    def export_post(s, pp, q, b):
        pid = s._project(pp["pid"])["id"]
        fmt = (b.get("fmt") or "xlsx").lower()
        if fmt not in ("pdf", "xlsx", "csv", "mspdi", "json"):
            raise PMError("format must be one of pdf, xlsx, csv, mspdi, json")
        opts = {}
        if fmt == "pdf":
            notes = b.get("notes")
            if isinstance(notes, str):
                notes = [ln for ln in notes.splitlines() if ln.strip()]
            opts = dict(baseline=b.get("baseline") or None, logic=bool(b.get("logic")), doc_no=(b.get("doc_no") or "").strip() or None,
                        rev=b.get("rev") or "R1", draft=not b.get("final"), customer=b.get("customer") or None,
                        prepared_by=b.get("prepared_by") or "", notes=notes or None)
        elif fmt in ("xlsx", "mspdi", "json"):
            opts = {}
        res = s.export(pid, fmt, None, **opts)
        path = Path(res["path"])
        res["url"] = "/files/" + path.relative_to(s.output_dir).as_posix() if path.is_relative_to(s.output_dir) else None
        res["name"] = path.name
        return res

    def import_post(s, pp, q, b):
        name = (b.get("filename") or "schedule.csv").strip()
        if "/" in name or "\\" in name or name.startswith("."):
            raise PMError("invalid filename")
        raw = b.get("content_b64") or ""
        try:
            content = base64.b64decode(raw, validate=False)
        except Exception as e:
            raise PMError(f"content_b64 is not base64: {e}")
        folder = s.output_dir / "_import"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_bytes(content)
        return s.import_file(str(path), project=b.get("project") or None, name=b.get("name") or None, mode=b.get("mode") or "replace")


    def resource_post(s, pp, q, b):
        return s.resource_add(pp["pid"], b.get("name") or "", code=b.get("code") or None, rtype=b.get("type") or "labor",
                              unit=b.get("unit") or "h", max_per_day=_num(b.get("max_per_day")), rate=_num(b.get("rate"), 0))

    def baseline_post(s, pp, q, b):
        name = (b.get("name") or "BL1").strip()
        res = s.baseline_save(pp["pid"], name)
        res["name"] = name
        res.update({k: v for k, v in next((x for x in s.baseline_list(pp["pid"]) if x["name"].lower() == name.lower()), {}).items()
                    if k not in res})
        return res

    routes: list = [
        Route("/api/health", endpoint(health), methods=["GET"]),
        Route("/api/projects", endpoint(lambda s, pp, q, b: {"projects": s.list_projects()}), methods=["GET"]),
        Route("/api/projects", endpoint(projects_post), methods=["POST"]),
        Route("/api/projects/{pid}", endpoint(lambda s, pp, q, b: s.get_project(pp["pid"])), methods=["GET"]),
        Route("/api/projects/{pid}", endpoint(project_patch), methods=["PATCH"]),
        Route("/api/projects/{pid}", endpoint(lambda s, pp, q, b: s.delete_project(pp["pid"])), methods=["DELETE"]),
        Route("/api/projects/{pid}/wbs", endpoint(lambda s, pp, q, b: {"wbs": s.list_wbs(pp["pid"])}), methods=["GET"]),
        Route("/api/projects/{pid}/wbs", endpoint(wbs_post), methods=["POST"]),
        Route("/api/wbs/{wid:int}", endpoint(wbs_patch), methods=["PATCH"]),
        Route("/api/wbs/{wid:int}", endpoint(wbs_delete), methods=["DELETE"]),
        Route("/api/projects/{pid}/calendars", endpoint(lambda s, pp, q, b: {"calendars": s.list_calendars(pp["pid"])}), methods=["GET"]),
        Route("/api/projects/{pid}/calendars", endpoint(calendar_post), methods=["POST"]),
        Route("/api/projects/{pid}/rows", endpoint(lambda s, pp, q, b: s.gantt_rows(pp["pid"], baseline=q.get("baseline") or None)), methods=["GET"]),
        Route("/api/projects/{pid}/activities", endpoint(lambda s, pp, q, b: s.list_activities(pp["pid"], max_rows=2000)), methods=["GET"]),
        Route("/api/projects/{pid}/activities", endpoint(activity_post), methods=["POST"]),
        Route("/api/activities/{aid:int}", endpoint(lambda s, pp, q, b: s.activity_get(_act_row(s, pp["aid"])["project_id"], pp["aid"])), methods=["GET"]),
        Route("/api/activities/{aid:int}", endpoint(activity_patch), methods=["PATCH"]),
        Route("/api/activities/{aid:int}", endpoint(activity_delete), methods=["DELETE"]),
        Route("/api/activities/{aid:int}/drag", endpoint(activity_drag), methods=["POST"]),
        Route("/api/activities/{aid:int}/cost", endpoint(activity_cost_patch), methods=["PATCH"]),
        Route("/api/projects/{pid}/logic", endpoint(logic_post), methods=["POST"]),
        Route("/api/projects/{pid}/logic", endpoint(logic_delete), methods=["DELETE"]),
        Route("/api/projects/{pid}/schedule", endpoint(schedule_post), methods=["POST"]),
        Route("/api/projects/{pid}/schedule-report", endpoint(lambda s, pp, q, b: s.schedule_report(pp["pid"])), methods=["GET"]),
        Route("/api/projects/{pid}/critical-path", endpoint(lambda s, pp, q, b: s.critical_path(pp["pid"])), methods=["GET"]),
        Route("/api/projects/{pid}/lookahead", endpoint(lambda s, pp, q, b: s.lookahead(pp["pid"], weeks=int(q.get("weeks") or 2))), methods=["GET"]),
        Route("/api/projects/{pid}/progress", endpoint(progress_post), methods=["POST"]),
        Route("/api/projects/{pid}/baselines", endpoint(lambda s, pp, q, b: {"baselines": s.baseline_list(pp["pid"])}), methods=["GET"]),
        Route("/api/projects/{pid}/baselines", endpoint(baseline_post), methods=["POST"]),
        Route("/api/projects/{pid}/baselines/{name}/compare", endpoint(lambda s, pp, q, b: s.baseline_compare(pp["pid"], pp["name"])), methods=["GET"]),
        Route("/api/projects/{pid}/baselines/{name}", endpoint(lambda s, pp, q, b: s.baseline_delete(pp["pid"], pp["name"])), methods=["DELETE"]),
        Route("/api/projects/{pid}/resources", endpoint(lambda s, pp, q, b: {"resources": s.resource_list(pp["pid"])}), methods=["GET"]),
        Route("/api/projects/{pid}/resources", endpoint(resource_post), methods=["POST"]),
        Route("/api/resources/{rid:int}", endpoint(resource_patch), methods=["PATCH"]),
        Route("/api/resources/{rid:int}", endpoint(resource_delete), methods=["DELETE"]),
        Route("/api/projects/{pid}/assignments", endpoint(assignments), methods=["GET"]),
        Route("/api/projects/{pid}/assignments", endpoint(assignment_post), methods=["POST"]),
        Route("/api/projects/{pid}/assignments", endpoint(assignment_delete), methods=["DELETE"]),
        Route("/api/projects/{pid}/cost", endpoint(cost), methods=["GET"]),
        Route("/api/projects/{pid}/cost/spread", endpoint(cost_spread), methods=["POST"]),
        Route("/api/projects/{pid}/resource-usage", endpoint(lambda s, pp, q, b: s.resource_usage(pp["pid"], resource=q.get("resource") or None)), methods=["GET"]),
        Route("/api/projects/{pid}/scurve", endpoint(scurve_get), methods=["GET"]),
        Route("/api/projects/{pid}/scurve.png", endpoint(scurve_png), methods=["GET"]),
        Route("/api/projects/{pid}/gantt.png", endpoint(gantt_png), methods=["GET"]),
        Route("/api/projects/{pid}/export", endpoint(export_post), methods=["POST"]),
        Route("/api/import", endpoint(import_post), methods=["POST"]),
    ]
    out_dir.mkdir(parents=True, exist_ok=True)
    routes.append(Mount("/files", app=StaticFiles(directory=str(out_dir))))
    if WEB_DIR.exists():
        routes.append(Mount("/", app=StaticFiles(directory=str(WEB_DIR), html=True)))
    return Starlette(routes=routes)


def serve(host="127.0.0.1", port=8876, db_path=None, output_dir=None, open_browser=False, log_level="warning"):
    """`pmsched web`: snapshot the database, then serve the app."""
    import webbrowser

    import uvicorn

    db = Path(db_path or os.environ.get("PMSCHED_COMMUNITY_DB") or Service(db_path=None).db_path)
    snap = snapshot_db(db)
    print(json.dumps({"serving": f"http://{host}:{port}", "db": str(db), "snapshot": str(snap) if snap else None}))
    if open_browser:
        webbrowser.open(f"http://127.0.0.1:{port}/")
    uvicorn.run(create_app(db_path=db, output_dir=output_dir), host=host, port=port, log_level=log_level)
