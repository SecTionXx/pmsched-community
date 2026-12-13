"""Command-line interface: `pmsched <command> ...` (JSON output unless --table)."""
from __future__ import annotations

import argparse
import json
import os
import sys

from .service import EXPORT_FORMATS, Service


def _out(data, table: bool = False):
    if table and isinstance(data, dict):
        rows = data.get("activities") or data.get("projects") or data.get("wbs") or data.get("calendars") or data.get("resources") or data.get("baselines")
        if isinstance(rows, list) and rows:
            keys = [k for k in rows[0] if not isinstance(rows[0][k], (list, dict))]
            if data.get("activities") and "project_finish" not in data:
                keys = [k for k in ("code", "name", "duration", "start", "finish", "total_float", "critical", "status", "pct", "predecessors") if k in rows[0]]
            elif data.get("projects"):
                keys = [k for k in ("id", "name", "status", "start", "finish", "n_activities", "n_critical", "pct_complete") if k in rows[0]]
            w = {k: max(len(k), max(len(str(r.get(k, ""))) for r in rows)) for k in keys}
            print("  ".join(k.ljust(w[k])[:38] for k in keys))
            for r in rows:
                print("  ".join(str(r.get(k, "") if r.get(k) is not None else "").ljust(w[k])[:38] for k in keys))
            return 0
    print(json.dumps(data, ensure_ascii=False, indent=1, default=str))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pmsched", description="Primavera P6-style CPM scheduler (projects, WBS, activities, logic, Gantt).")
    ap.add_argument("--db", help="sqlite file (default $PMSCHED_COMMUNITY_DB or <project>/data/pmsched.db)")
    ap.add_argument("--table", action="store_true", help="print simple tables instead of JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("project", help="project list|create|show|update|delete")
    p.add_argument("action", choices=["list", "create", "show", "update", "delete"])
    p.add_argument("ref", nargs="?")
    p.add_argument("--name")
    p.add_argument("--plan-start")
    p.add_argument("--data-date")
    p.add_argument("--must-finish-by")
    p.add_argument("--status")
    p.add_argument("--description")
    p.add_argument("--critical-method")

    p = sub.add_parser("calendar", help="calendar list|set")
    p.add_argument("action", choices=["list", "set"])
    p.add_argument("project")
    p.add_argument("name", nargs="?")
    p.add_argument("--week-mask")
    p.add_argument("--holidays")
    p.add_argument("--add-holidays")
    p.add_argument("--exception-workdays")
    p.add_argument("--set-default", action="store_true")

    p = sub.add_parser("wbs", help="wbs add|list")
    p.add_argument("action", choices=["add", "list"])
    p.add_argument("project")
    p.add_argument("code", nargs="?")
    p.add_argument("name", nargs="?")
    p.add_argument("--parent")

    p = sub.add_parser("act", help="activity add|update|get|delete|list")
    p.add_argument("action", choices=["add", "update", "get", "delete", "list"])
    p.add_argument("project")
    p.add_argument("id", nargs="?")
    p.add_argument("name", nargs="?", help="activity name (positional)")
    p.add_argument("--name", dest="name_opt", help="activity name (option form)")
    p.add_argument("--wbs")
    p.add_argument("--duration", type=float)
    p.add_argument("--type")
    p.add_argument("--preds", help="predecessors e.g. 'A100FS+2,A200SS'")
    p.add_argument("--calendar")
    p.add_argument("--constraint-type")
    p.add_argument("--constraint-date")
    p.add_argument("--responsible")
    p.add_argument("--notes")
    p.add_argument("--pct", type=float)
    p.add_argument("--remaining", type=float)
    p.add_argument("--status")
    p.add_argument("--actual-start")
    p.add_argument("--actual-finish")
    p.add_argument("--weight", type=float)
    p.add_argument("--critical-only", action="store_true")
    p.add_argument("--max-rows", type=int, default=300)
    p.add_argument("--json", help="JSON object of fields for update")

    p = sub.add_parser("logic", help="logic add|remove")
    p.add_argument("action", choices=["add", "remove"])
    p.add_argument("project")
    p.add_argument("pred")
    p.add_argument("succ")
    p.add_argument("--type", default="FS")
    p.add_argument("--lag", type=float, default=0)

    p = sub.add_parser("schedule", help="run the CPM schedule")
    p.add_argument("project")
    p.add_argument("--data-date")
    p.add_argument("--autocompute", action="store_true", help="auto-compute actuals from the data date")

    sub.add_parser("report", help="schedule report").add_argument("project")
    sub.add_parser("critical", help="critical path").add_argument("project")
    p = sub.add_parser("lookahead", help="lookahead window from the data date")
    p.add_argument("project")
    p.add_argument("--weeks", type=int, default=2)

    p = sub.add_parser("progress", help="update progress (JSON list) and reschedule")
    p.add_argument("project")
    p.add_argument("updates", help='JSON e.g. [{"id":"A100","pct":40}]')
    p.add_argument("--data-date")

    p = sub.add_parser("baseline", help="baseline save|list|compare|delete")
    p.add_argument("action", choices=["save", "list", "compare", "delete"])
    p.add_argument("project")
    p.add_argument("name", nargs="?", default="BL1")

    p = sub.add_parser("resource", help="resource add|list")
    p.add_argument("action", choices=["add", "list"])
    p.add_argument("project")
    p.add_argument("name", nargs="?")
    p.add_argument("--code")
    p.add_argument("--type", default="labor")
    p.add_argument("--unit", default="h")
    p.add_argument("--max-per-day", type=float)
    p.add_argument("--rate", type=float, default=0)

    p = sub.add_parser("assign", help="assign resource to activity")
    p.add_argument("project")
    p.add_argument("activity")
    p.add_argument("resource")
    p.add_argument("budget_units", type=float)
    p.add_argument("--actual-units", type=float)

    p = sub.add_parser("cost", help="cost summary").add_argument("project")
    p = sub.add_parser("usage", help="resource usage by week")
    p.add_argument("project")
    p.add_argument("--resource")

    p = sub.add_parser("gantt", help="render Gantt png/html")
    p.add_argument("project")
    p.add_argument("--fmt", choices=["png", "html", "both"], default="png")
    p.add_argument("--baseline")
    p.add_argument("--logic", action="store_true")
    p.add_argument("--path")
    p.add_argument("--open", action="store_true", help="open the file afterwards")

    p = sub.add_parser("export", help="export pdf|xlsx|csv|json|mspdi")
    p.add_argument("project")
    p.add_argument("--fmt", choices=EXPORT_FORMATS, default="xlsx")
    p.add_argument("--path")
    p.add_argument("--baseline", help="pdf: baseline name to overlay")
    p.add_argument("--logic", action="store_true", help="pdf: draw relationship arrows")
    p.add_argument("--doc-no", help="pdf: document number, e.g. PLAN-001")
    p.add_argument("--rev", default="R1", help="pdf: revision label")
    p.add_argument("--final", action="store_true", help="pdf: remove the DRAFT watermark")
    p.add_argument("--customer", help="pdf: customer name")
    p.add_argument("--prepared-by", default="", help="pdf: prepared by")
    p.add_argument("--notes", action="append", help="pdf: assumption line shown in the report (repeatable)")

    p = sub.add_parser("import", help="import csv|xlsx|mspdi|json")
    p.add_argument("path")
    p.add_argument("--project")
    p.add_argument("--name")
    p.add_argument("--mode", choices=["replace", "merge"], default="replace")

    sub.add_parser("db", help="show database / output paths")

    p = sub.add_parser("web", help="serve the web UI (default http://127.0.0.1:8876)")
    p.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 only behind a login/Tailscale — the UI has no authentication")
    p.add_argument("--port", type=int, default=8876)
    p.add_argument("--no-browser", action="store_true", help="do not open the browser")

    a = ap.parse_args(argv)
    if a.cmd == "web":
        from .webapi import serve
        serve(host=a.host, port=a.port, db_path=a.db, open_browser=not a.no_browser)
        return 0
    svc = Service(db_path=a.db)
    try:
        if a.cmd == "project":
            if a.action == "list":
                return _out({"projects": svc.list_projects()}, a.table)
            if a.action == "create":
                return _out(svc.create_project(a.ref or a.name, plan_start=a.plan_start, description=a.description or "",
                                               must_finish_by=a.must_finish_by, critical_method=a.critical_method or "longest_path",
                                               status=a.status or "planned"))
            if a.action == "show":
                return _out(svc.get_project(a.ref))
            if a.action == "update":
                f = {k: v for k, v in dict(name=a.name, data_date=a.data_date, must_finish_by=a.must_finish_by, status=a.status,
                                           description=a.description, critical_method=a.critical_method).items() if v is not None}
                return _out(svc.update_project(a.ref, **f))
            if a.action == "delete":
                return _out(svc.delete_project(a.ref))
        if a.cmd == "calendar":
            if a.action == "list":
                return _out({"calendars": svc.list_calendars(a.project)}, a.table)
            return _out(svc.upsert_calendar(a.project, a.name, week_mask=a.week_mask, holidays=a.holidays, add_holidays=a.add_holidays,
                                            exception_workdays=a.exception_workdays, set_default=a.set_default))
        if a.cmd == "wbs":
            if a.action == "list":
                return _out({"wbs": svc.list_wbs(a.project)}, a.table)
            return _out(svc.add_wbs(a.project, a.code, name=a.name, parent=a.parent))
        if a.cmd == "act":
            if a.action == "list":
                return _out(svc.list_activities(a.project, critical_only=a.critical_only, max_rows=a.max_rows), a.table)
            if a.action == "get":
                return _out(svc.activity_get(a.project, a.id))
            if a.action == "delete":
                return _out(svc.delete_activity(a.project, a.id))
            preds = [x.strip() for x in (a.preds or "").split(",") if x.strip()]
            if a.action == "add":
                return _out(svc.add_activity(a.project, a.id, name=a.name or a.name_opt, wbs=a.wbs, duration=a.duration if a.duration is not None else 1,
                                             type=a.type or "task", predecessors=preds, calendar=a.calendar,
                                             constraint_type=a.constraint_type, constraint_date=a.constraint_date, responsible=a.responsible,
                                             notes=a.notes or "", pct=a.pct or 0, actual_start=a.actual_start, actual_finish=a.actual_finish,
                                             weight=a.weight, auto_wbs=True))
            f = json.loads(a.json) if a.json else {}
            f.update({k: v for k, v in dict(name=a.name or a.name_opt, duration=a.duration, wbs=a.wbs, calendar=a.calendar, constraint_type=a.constraint_type,
                                            constraint_date=a.constraint_date, responsible=a.responsible, notes=a.notes, pct=a.pct,
                                            remaining=a.remaining, status=a.status, actual_start=a.actual_start, actual_finish=a.actual_finish,
                                            weight=a.weight).items() if v is not None})
            if preds:
                f["predecessors"] = preds
            return _out(svc.update_activity(a.project, a.id, **f))
        if a.cmd == "logic":
            if a.action == "add":
                return _out(svc.add_logic(a.project, a.pred, a.succ, rel_type=a.type, lag=a.lag))
            return _out(svc.remove_logic(a.project, a.pred, a.succ, rel_type=a.type))
        if a.cmd == "schedule":
            return _out(svc.schedule(a.project, data_date=a.data_date, autocompute_actuals=a.autocompute))
        if a.cmd == "report":
            return _out(svc.schedule_report(a.project))
        if a.cmd == "critical":
            return _out(svc.critical_path(a.project), a.table)
        if a.cmd == "lookahead":
            return _out(svc.lookahead(a.project, weeks=a.weeks), a.table)
        if a.cmd == "progress":
            return _out(svc.update_progress(a.project, json.loads(a.updates), data_date=a.data_date))
        if a.cmd == "baseline":
            if a.action == "save":
                return _out(svc.baseline_save(a.project, a.name))
            if a.action == "list":
                return _out({"baselines": svc.baseline_list(a.project)}, a.table)
            if a.action == "compare":
                return _out(svc.baseline_compare(a.project, a.name))
            return _out(svc.baseline_delete(a.project, a.name))
        if a.cmd == "resource":
            if a.action == "list":
                return _out({"resources": svc.resource_list(a.project)}, a.table)
            return _out(svc.resource_add(a.project, a.name, code=a.code, rtype=a.type, unit=a.unit, max_per_day=a.max_per_day, rate=a.rate))
        if a.cmd == "assign":
            return _out(svc.assign(a.project, a.activity, a.resource, a.budget_units, actual_units=a.actual_units))
        if a.cmd == "cost":
            return _out(svc.cost_summary(a.project))
        if a.cmd == "usage":
            return _out(svc.resource_usage(a.project, resource=a.resource))
        if a.cmd == "gantt":
            res = svc.gantt(a.project, fmt=a.fmt, baseline=a.baseline, show_logic=a.logic, path=a.path)
            if a.open and "png" in res:
                import subprocess
                subprocess.Popen(["open", res["png"]])
            if a.open and "html" in res:
                import subprocess
                subprocess.Popen(["open", res["html"]])
            return _out(res)
        if a.cmd == "export":
            kw = (dict(baseline=a.baseline, logic=a.logic, doc_no=a.doc_no, rev=a.rev, draft=not a.final, customer=a.customer,
                       prepared_by=a.prepared_by, notes=a.notes) if a.fmt == "pdf" else {})
            return _out(svc.export(a.project, fmt=a.fmt, path=a.path, **kw))
        if a.cmd == "import":
            return _out(svc.import_file(a.path, project=a.project, name=a.name, mode=a.mode))
        if a.cmd == "db":
            return _out({"db": str(svc.db_path), "output_dir": str(svc.output_dir)})
    except ValueError as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
