"""MCP server exposing pmsched to Hermes (stdio transport).

Every tool returns plain JSON (dict). User errors come back as {"error": "..."} so the
calling agent sees a readable message instead of a traceback.
"""
from __future__ import annotations

import json
import logging
import os
from functools import wraps
from pathlib import Path

from .service import Service, PMError

log = logging.getLogger("pmsched")

HELP = {
    "overview": (
        "pmsched = Primavera P6-style CPM scheduler (day-level, calendar-aware). "
        "Workflow: project_create -> calendar_set (optional) -> wbs_add -> activity_add (predecessors as 'A100FS+2') "
        "-> schedule -> activities / critical_path / lookahead / gantt -> progress_update (data_date + %) -> baseline_save/compare. "
        "Units: durations and lag in WORKING DAYS on the activity calendar; dates YYYY-MM-DD; finish date is inclusive."
    ),
    "logic": (
        "Relationship types FS (finish-to-start, default), SS, FF, SF with lag in working days (+ or -). "
        "Predecessor syntax: 'A100', 'A100FS', 'A100FS+2', 'A200SS-1', 'A300FF', or list them comma separated. "
        "Lag is counted on the predecessor's calendar. Circular logic is rejected with the loop path."
    ),
    "constraints": (
        "constraint_type: start_on_or_after | finish_on_or_before | start_on | finish_on | start_on_or_before | "
        "finish_on_or_after | mandatory_start | mandatory_finish (need constraint_date) | as_late_as_possible (no date). "
        "A violated constraint shows as negative total float in the schedule log."
    ),
    "progress": (
        "Set project data_date (status date) then progress_update with per-activity actual_start / actual_finish / pct "
        "(duration % complete) or remaining (working days). Unstarted work is scheduled on/after the data date; "
        "in-progress work keeps its actual start (retained logic). pct 100 or actual_finish marks the activity completed."
    ),
    "critical": (
        "critical_method 'longest_path' (P6 default: driving chain from the project finish) or 'total_float' (TF <= 0). "
        "total_float is working days an activity can slip without delaying the project finish; negative = constraint/must-finish-by missed."
    ),
    "calendars": (
        "calendars are day-level: week_mask ('mon-fri', 'mon-sat', '5d', '6d', '7d', '1111100'), holidays "
        "(comma separated dates, ranges '2026-04-13..2026-04-15') and exception_workdays. Project default calendar applies "
        "unless an activity names its own calendar. Thai holidays must be entered by date (no built-in table)."
    ),
    "import": (
        "import_schedule reads csv/xlsx tables (columns: id, name, wbs, duration, predecessors, type, pct, constraint_type, "
        "constraint_date, responsible, calendar, start...), MS Project XML (MSPDI) from MS Project/P6, or pmsched JSON backups. "
        "export formats: pdf (standard report), xlsx, csv, mspdi, json. mode 'replace' clears existing activities, 'merge' updates by activity code."
    ),
}


def _guard(fn):
    @wraps(fn)
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except (PMError, ValueError, FileNotFoundError, KeyError) as e:
            return {"error": str(e)}
    return wrapper


_svc: Service | None = None


def get_service() -> Service:
    global _svc
    if _svc is None:
        _svc = Service(db_path=os.environ.get("PMSCHED_COMMUNITY_DB") or None, output_dir=os.environ.get("PMSCHED_COMMUNITY_OUTPUT") or None)
    return _svc


def _j(v, what: str):
    """Accept a JSON string or a list/dict."""
    if v is None or v == "":
        return None
    if isinstance(v, (list, dict)):
        return v
    try:
        return json.loads(v)
    except json.JSONDecodeError as e:
        raise PMError(f"{what} must be JSON or a list: {e}")


def _predecessors(v):
    """'A100FS+2, A200' (plain text) or a list of specs -> list of specs. Never JSON-parsed (codes are not JSON)."""
    if v is None or v == "":
        return []
    if isinstance(v, str):
        return [p.strip() for p in v.replace("\n", ",").split(",") if p.strip()]
    return list(v)


def build_server():
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("pmsched", instructions=HELP["overview"])

    # ------------------------------------------------------------------ help / projects
    @mcp.tool()
    def help(topic: str = "overview") -> dict:
        """Method guide for pmsched. topic: overview | logic | constraints | progress | critical | calendars | import."""
        topic = (topic or "overview").strip().lower()
        return {"topic": topic if topic in HELP else "overview", "help": HELP.get(topic, HELP["overview"]), "topics": list(HELP)}

    @mcp.tool()
    def project_create(name: str, plan_start: str | None = None, description: str = "", must_finish_by: str | None = None,
                       critical_method: str = "longest_path") -> dict:
        """Create a new project. plan_start YYYY-MM-DD (default today) also becomes the data date. critical_method: longest_path | total_float."""
        return _guard(lambda: get_service().create_project(name, plan_start=plan_start, description=description,
                                                           must_finish_by=must_finish_by, critical_method=critical_method))()

    @mcp.tool()
    def project_list() -> dict:
        """List all projects with activity counts, dates, % complete and critical count."""
        return _guard(lambda: {"projects": get_service().list_projects()})()

    @mcp.tool()
    def project_get(project: str | int) -> dict:
        """Project summary: dates, data date, counts, calendars, baselines and the WBS tree with roll-ups. project = name or id."""
        return _guard(lambda: get_service().get_project(project, include_wbs=True))()

    @mcp.tool()
    def project_update(project: str | int, data_date: str | None = None, must_finish_by: str | None = None, name: str | None = None,
                       description: str | None = None, status: str | None = None, critical_method: str | None = None) -> dict:
        """Update project fields. data_date = status date for scheduling (YYYY-MM-DD). status: planned | active | completed | on_hold.
        Then call schedule. To clear must_finish_by pass 'none'."""
        svc = get_service()
        fields = {k: v for k, v in dict(data_date=data_date, must_finish_by=must_finish_by, name=name, description=description,
                                         status=status, critical_method=critical_method).items() if v is not None}
        if str(fields.get("must_finish_by", "")).lower() in ("none", ""):
            fields["must_finish_by"] = None
            svc._update("projects", svc._project(project)["id"], {"must_finish_by": None})
            fields.pop("must_finish_by")
        return _guard(lambda: svc.update_project(project, **fields))()

    @mcp.tool()
    def project_delete(project: str | int) -> dict:
        """Delete a project with all its activities (irreversible)."""
        return _guard(lambda: get_service().delete_project(project))()

    @mcp.tool()
    def db_info() -> dict:
        """Where the database and generated files live."""
        svc = get_service()
        return {"db": str(svc.db_path), "output_dir": str(svc.output_dir)}

    # ------------------------------------------------------------------ calendars / wbs
    @mcp.tool()
    def calendar_set(project: str | int, name: str, week_mask: str | None = None, holidays: str | None = None,
                     add_holidays: str | None = None, exception_workdays: str | None = None, set_default: bool = False) -> dict:
        """Create/update a project calendar. week_mask e.g. 'mon-fri' (default), 'mon-sat', '7d', '1111110'.
        holidays: comma separated YYYY-MM-DD or range '2026-04-13..2026-04-15' (replaces list); add_holidays appends.
        exception_workdays: extra working days. set_default=true makes it the project calendar."""
        return _guard(lambda: get_service().upsert_calendar(project, name, week_mask=week_mask, holidays=holidays,
                                                            add_holidays=add_holidays, exception_workdays=exception_workdays,
                                                            set_default=set_default))()

    @mcp.tool()
    def calendar_list(project: str | int) -> dict:
        """List calendars of a project with week mask, holidays and usage count."""
        return _guard(lambda: {"calendars": get_service().list_calendars(project)})()

    @mcp.tool()
    def wbs_add(project: str | int, code: str, name: str | None = None, parent: str | None = None) -> dict:
        """Add a WBS node. Dotted codes like '1.2' attach to the existing parent code automatically; parent overrides."""
        return _guard(lambda: get_service().add_wbs(project, code, name=name, parent=parent))()

    @mcp.tool()
    def wbs_list(project: str | int) -> dict:
        """WBS nodes in display order with level, activity count, dates, % complete and critical flag."""
        return _guard(lambda: {"wbs": get_service().list_wbs(project)})()

    # ------------------------------------------------------------------ activities & logic
    @mcp.tool()
    def activity_add(project: str | int, id: str | int, name: str | None = None, wbs: str | None = None, duration: float = 1,
                     type: str = "task", predecessors: str = "", calendar: str | None = None,
                     constraint_type: str | None = None, constraint_date: str | None = None, responsible: str | None = None,
                     notes: str = "", pct: float = 0, actual_start: str | None = None, actual_finish: str | None = None) -> dict:
        """Add one activity. id = activity code (unique in project). duration in working days (0 for milestone).
        type: task | start_milestone | finish_milestone | loe. predecessors: 'A100FS+2, A200SS' (FS/SS/FF/SF + lag days).
        constraint_type: start_on_or_after | finish_on_or_before | start_on | finish_on | start_on_or_before | finish_on_or_after |
        mandatory_start | mandatory_finish | as_late_as_possible. Returns the activity; call schedule afterwards."""
        return _guard(lambda: get_service().add_activity(project, id, name=name, wbs=wbs, duration=duration, type=type,
                                                         predecessors=_predecessors(predecessors), calendar=calendar,
                                                         constraint_type=constraint_type, constraint_date=constraint_date,
                                                         responsible=responsible, notes=notes, pct=pct,
                                                         actual_start=actual_start, actual_finish=actual_finish))()

    @mcp.tool()
    def activities_add(project: str | int, activities: str = "") -> dict:
        """Bulk add from a JSON list of activity objects (same fields as activity_add, key 'id' required).
        Example: [{"id":"A100","name":"Design","wbs":"1.1","duration":5},{"id":"A200","name":"Build","duration":10,"predecessors":"A100FS"}]"""
        svc = get_service()
        items = _j(activities, "activities") or []
        if isinstance(items, dict):
            items = [items]
        pid = svc._project(project)["id"]
        added, errors = [], []
        for i, a in enumerate(items, start=1):
            try:
                r = svc.add_activity(pid, a["id"], name=a.get("name"), wbs=a.get("wbs"), duration=a.get("duration", 1),
                                     type=a.get("type", "task"), predecessors=_predecessors(a.get("predecessors", a.get("preds"))),
                                     calendar=a.get("calendar"), constraint_type=a.get("constraint_type"), constraint_date=a.get("constraint_date"),
                                     responsible=a.get("responsible"), notes=a.get("notes", ""), pct=a.get("pct", 0),
                                     actual_start=a.get("actual_start"), actual_finish=a.get("actual_finish"), auto_wbs=True)
                added.append(r["code"])
            except (PMError, ValueError, KeyError) as e:
                errors.append({"index": i, "id": a.get("id"), "error": str(e)})
        return {"project_id": pid, "added": added, "n_added": len(added), "errors": errors}

    @mcp.tool()
    def activity_update(project: str | int, id: str | int, name: str | None = None, duration: float | None = None, wbs: str | None = None,
                        calendar: str | None = None, constraint_type: str | None = None, constraint_date: str | None = None,
                        responsible: str | None = None, notes: str | None = None, pct: float | None = None,
                        remaining: float | None = None, status: str | None = None, actual_start: str | None = None,
                        actual_finish: str | None = None, predecessors: str = "", remove_predecessors: bool = False) -> dict:
        """Update an activity (any subset of fields). pct = duration % complete (0-100); remaining in working days;
        status: not_started | in_progress | completed. predecessors adds logic ('A100FS+2'); remove_predecessors clears existing logic first.
        constraint_type 'none' clears the constraint. Call schedule afterwards."""
        svc = get_service()
        fields = {k: v for k, v in dict(name=name, duration=duration, wbs=wbs, calendar=calendar, responsible=responsible,
                                         notes=notes, pct=pct, remaining=remaining, status=status, actual_start=actual_start,
                                         actual_finish=actual_finish).items() if v is not None}
        if constraint_type is not None or constraint_date is not None:
            fields["constraint_type"] = constraint_type
            fields["constraint_date"] = constraint_date
        if remove_predecessors:
            fields["remove_predecessors"] = True
        if predecessors is not None:
            fields["predecessors"] = _predecessors(predecessors)
        return _guard(lambda: svc.update_activity(project, id, **fields))()

    @mcp.tool()
    def activity_get(project: str | int, id: str | int) -> dict:
        """One activity with dates, float, logic detail (predecessors/successors with type and lag)."""
        return _guard(lambda: get_service().activity_get(project, id))()

    @mcp.tool()
    def activity_delete(project: str | int, id: str | int) -> dict:
        """Delete an activity and its relationships (irreversible)."""
        return _guard(lambda: get_service().delete_activity(project, id))()

    @mcp.tool()
    def logic_add(project: str | int, pred: str | int, succ: str | int, type: str = "FS", lag: float = 0) -> dict:
        """Link pred -> succ. type FS|SS|FF|SF, lag in working days (+/-). pred may embed type/lag: 'A100FS+2'."""
        return _guard(lambda: get_service().add_logic(project, pred, succ, rel_type=type if type != "FS" else None, lag=lag if lag else None))()

    @mcp.tool()
    def logic_remove(project: str | int, pred: str | int, succ: str | int, type: str | None = None) -> dict:
        """Remove relationship(s) between pred and succ (all types when type omitted)."""
        return _guard(lambda: get_service().remove_logic(project, pred, succ, rel_type=type))()

    # ------------------------------------------------------------------ scheduling & views
    @mcp.tool()
    def schedule(project: str | int, data_date: str | None = None, autocompute_actuals: bool = False) -> dict:
        """Run the CPM schedule (forward/backward pass, float, critical path) and store dates. Call after any change.
        data_date optional (sets the status date). autocompute_actuals=true marks planned-finish-before-data-date work completed
        and time-apportions in-progress % (P6 'auto-compute actuals'). Returns the schedule log: dates, counts, critical list,
        negative float, constraint violations, open ends."""
        return _guard(lambda: get_service().schedule(project, data_date=data_date, autocompute_actuals=autocompute_actuals))()

    @mcp.tool()
    def schedule_report(project: str | int) -> dict:
        """Statistics of the last stored schedule without recomputing: dates, counts, critical, negative float, open ends, % complete."""
        return _guard(lambda: get_service().schedule_report(project))()

    @mcp.tool()
    def activities(project: str | int, wbs: str | None = None, critical_only: bool = False, status: str | None = None,
                   window_start: str | None = None, window_finish: str | None = None, include_completed: bool = True,
                   max_rows: int = 300, offset: int = 0) -> dict:
        """Activity table (dates ES/EF/LS/LF, total/free float, critical, predecessors, %). Filter by wbs (code), status
        (not_started|in_progress|completed), critical_only, or date window (activities overlapping). Paginate with max_rows/offset."""
        return _guard(lambda: get_service().list_activities(project, wbs=wbs, critical_only=critical_only, status=status,
                                                            window_start=window_start, window_finish=window_finish,
                                                            include_completed=include_completed, max_rows=max_rows, offset=offset))()

    @mcp.tool()
    def critical_path(project: str | int) -> dict:
        """Critical activities in date order with driving predecessors and the project finish date."""
        return _guard(lambda: get_service().critical_path(project))()

    @mcp.tool()
    def lookahead(project: str | int, weeks: int = 2, data_date: str | None = None) -> dict:
        """Activities in progress / starting / finishing in the next N weeks from the data date, with blockers (unfinished predecessors)."""
        return _guard(lambda: get_service().lookahead(project, weeks=weeks, data_date=data_date))()

    @mcp.tool()
    def progress_update(project: str | int, updates: str = "", data_date: str | None = None) -> dict:
        """Record progress. updates = JSON list: [{"id":"A100","actual_finish":"2026-01-14"},{"id":"A200","pct":40,"actual_start":"2026-01-12"}].
        Fields per activity: pct (duration %), remaining (wd), actual_start, actual_finish (=> completed). Reschedules automatically
        (data_date optional). Returns updated activities + schedule log."""
        svc = get_service()
        ups = _j(updates, "updates") or []
        norm = []
        for u in ups:
            d = dict(u)
            if "id" in d:
                d["code"] = d.pop("id")
            norm.append(d)
        return _guard(lambda: svc.update_progress(project, norm, data_date=data_date))()

    # ------------------------------------------------------------------ baselines
    @mcp.tool()
    def baseline_save(project: str | int, name: str = "BL1") -> dict:
        """Snapshot current scheduled dates as a baseline (requires a prior schedule). Overwrites a baseline with the same name."""
        return _guard(lambda: get_service().baseline_save(project, name))()

    @mcp.tool()
    def baseline_list(project: str | int) -> dict:
        """Saved baselines with dates and activity counts."""
        return _guard(lambda: {"baselines": get_service().baseline_list(project)})()

    @mcp.tool()
    def baseline_compare(project: str | int, name: str = "BL1") -> dict:
        """Current schedule vs baseline: start/finish variance in working days per activity (+ = late), counts late/on time/early,
        project finish variance, SPI (earned/planned %) and planned vs actual %."""
        return _guard(lambda: get_service().baseline_compare(project, name))()

    @mcp.tool()
    def baseline_delete(project: str | int, name: str) -> dict:
        """Delete a baseline."""
        return _guard(lambda: get_service().baseline_delete(project, name))()

    # ------------------------------------------------------------------ resources
    @mcp.tool()
    def resource_add(project: str | int, name: str, code: str | None = None, type: str = "labor", unit: str = "h",
                     max_per_day: float | None = None, rate: float = 0) -> dict:
        """Add a resource. type labor | nonlabor; unit h | d | ea; rate = cost per unit; max_per_day for over-allocation checks."""
        return _guard(lambda: get_service().resource_add(project, name, code=code, rtype=type, unit=unit, max_per_day=max_per_day, rate=rate))()

    @mcp.tool()
    def resource_list(project: str | int) -> dict:
        """List resources of a project."""
        return _guard(lambda: {"resources": get_service().resource_list(project)})()

    @mcp.tool()
    def resource_assign(project: str | int, activity: str | int, resource: str | int, budget_units: float, actual_units: float | None = None) -> dict:
        """Assign a resource to an activity with budget units (hours/days/ea per resource unit)."""
        return _guard(lambda: get_service().assign(project, activity, resource, budget_units, actual_units))()

    @mcp.tool()
    def cost_summary(project: str | int) -> dict:
        """Budget vs actual cost by resource and WBS (units x rate)."""
        return _guard(lambda: get_service().cost_summary(project))()

    @mcp.tool()
    def resource_usage(project: str | int, resource: str | None = None) -> dict:
        """Weekly resource loading (budget units spread over activity working days) and over-allocation days vs max_per_day."""
        return _guard(lambda: get_service().resource_usage(project, resource))()

    # ------------------------------------------------------------------ outputs & import/export
    @mcp.tool()
    def gantt(project: str | int, fmt: str = "png", baseline: str | None = None, logic: bool = False, path: str | None = None) -> dict:
        """Render a Gantt chart. fmt: png (image file) | html (interactive report with baseline variance + S-curve) | both.
        baseline e.g. 'BL1' overlays baseline bars. Returns file paths (send png with MEDIA: or open html)."""
        return _guard(lambda: get_service().gantt(project, fmt=fmt, baseline=baseline, show_logic=logic, path=path))()

    @mcp.tool()
    def export(project: str | int, fmt: str = "xlsx", path: str | None = None, baseline: str | None = None, logic: bool = False,
               doc_no: str | None = None, final: bool = False, customer: str = "", prepared_by: str = "",
               notes: str = "") -> dict:
        """Export the schedule. fmt: pdf (standard report: summary, WBS, activity table, Gantt on A3) | xlsx (table + weekly strip) |
        csv | mspdi (MS Project XML, also read by Primavera P6) | json (full backup).
        pdf options: baseline = baseline name to overlay, logic = draw relationship arrows, doc_no = document number (e.g. PLAN-001),
        final = True removes the DRAFT watermark, customer, prepared_by, notes = JSON list of assumption lines shown in the report."""
        def run():
            n = _j(notes, "notes") if notes else None
            if isinstance(n, str):
                n = [n]
            return get_service().export(project, fmt=fmt, path=path, baseline=baseline, logic=logic, doc_no=doc_no or None,
                                        draft=not final, customer=customer or None, prepared_by=prepared_by, notes=n)
        return _guard(run)()

    @mcp.tool()
    def import_schedule(path: str, project: str | None = None, name: str | None = None, mode: str = "replace") -> dict:
        """Import a schedule file (csv/xlsx table, MS Project XML, pmsched json). Without project a new project is created
        (name defaults to the file/project name). mode replace | merge (merge = update by activity code for tables)."""
        return _guard(lambda: get_service().import_file(path, project=project, name=name, mode=mode))()

    return mcp


def main():
    logging.basicConfig(level=os.environ.get("PMSCHED_LOG", "WARNING"))
    build_server().run(transport="stdio")


if __name__ == "__main__":
    main()
