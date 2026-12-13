"""Excel export (openpyxl): activity table with a weekly Gantt strip, logic, WBS summary, resources."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .calendar import to_date

HDR_FILL = PatternFill("solid", fgColor="1F3864")
HDR_FONT = Font(color="FFFFFF", bold=True)
WBS_FILL = PatternFill("solid", fgColor="EDEDED")
CRIT_FILL = PatternFill("solid", fgColor="F8CBAD")
DONE_FILL = PatternFill("solid", fgColor="C6E0B4")
NORM_FILL = PatternFill("solid", fgColor="BDD7EE")
MILESTONE_FONT = Font(bold=True, color="7F7F7F")
THIN = Side(style="thin", color="D9D9D9")
BORDER = Border(bottom=THIN)


def _d(v):
    return to_date(v) if v else None


def export_xlsx(data: dict, path, svc=None, weeks_gantt: bool = True) -> Path:
    rows = data["rows"]
    proj = data["project"]
    wb = Workbook()
    # ---------------------------------------------------------------- summary
    ws0 = wb.active
    ws0.title = "Summary"
    ws0["A1"] = f"{proj['name']} – Schedule summary"
    ws0["A1"].font = Font(bold=True, size=14, color="1F3864")
    info = [("Project", proj["name"]), ("Status", proj.get("status")), ("Data date", proj.get("data_date")),
            ("Planned start", proj.get("plan_start")), ("Start", proj.get("start")), ("Finish", proj.get("finish")),
            ("Duration (workdays)", proj.get("duration_workdays")), ("Must finish by", proj.get("must_finish_by")),
            ("Progress %", proj.get("pct_complete")), ("Activities", proj.get("n_activities")),
            ("Critical activities", proj.get("n_critical")), ("Negative float", proj.get("n_negative_float")),
            ("Completed / In progress", f"{proj.get('n_completed')} / {proj.get('n_in_progress')}"),
            ("Critical path method", proj.get("critical_method")), ("Baseline", proj.get("baseline") or "–"),
            ("Baseline finish", proj.get("baseline_finish") or "–"), ("Scheduled at", proj.get("scheduled_at")),
            ("Description", proj.get("description") or "")]
    for i, (k, v) in enumerate(info, start=3):
        ws0.cell(row=i, column=1, value=k).font = Font(bold=True)
        ws0.cell(row=i, column=2, value=v if v not in (None, "") else "–")
    ws0.column_dimensions["A"].width = 26
    ws0.column_dimensions["B"].width = 48
    # WBS roll-up
    ws0["D2"] = "WBS"
    ws0["E2"] = "Name"
    ws0["F2"] = "Activities"
    ws0["G2"] = "Start"
    ws0["H2"] = "Finish"
    ws0["I2"] = "Progress %"
    ws0["J2"] = "Critical"
    for c in "DEFGHIJ":
        ws0[f"{c}2"].fill, ws0[f"{c}2"].font = HDR_FILL, HDR_FONT
    r = 3
    for row in rows:
        if row["kind"] != "wbs":
            continue
        ws0.cell(row=r, column=4, value=row["code"])
        ws0.cell(row=r, column=5, value="  " * int(row.get("level") or 0) + row["name"])
        ws0.cell(row=r, column=6, value=row["n_activities"])
        ws0.cell(row=r, column=7, value=row.get("start"))
        ws0.cell(row=r, column=8, value=row.get("finish"))
        ws0.cell(row=r, column=9, value=row.get("pct"))
        ws0.cell(row=r, column=10, value="Y" if row.get("critical") else "")
        r += 1
    for c, w in zip("DEFGHIJ", (10, 40, 12, 12, 12, 12, 9)):
        ws0.column_dimensions[c].width = w
    # ---------------------------------------------------------------- activities (+ weekly gantt strip)
    ws = wb.create_sheet("Activities")
    headers = ["ID", "WBS", "Activity", "Type", "Status", "Duration", "Remaining", "% Complete", "Start", "Finish",
               "Late Start", "Late Finish", "Total Float", "Free Float", "Critical", "Predecessors", "Successors",
               "Constraint", "Responsible", "Calendar", "Notes"]
    acts = [r for r in rows if r["kind"] == "activity"]
    dates = [_d(r[k]) for r in acts for k in ("start", "finish") if r.get(k)]
    week_starts = []
    if weeks_gantt and dates:
        t0 = min(dates) - timedelta(days=min(dates).weekday())
        t1 = max(dates)
        w = t0
        while w <= t1:
            week_starts.append(w)
            w += timedelta(days=7)
    for i, h in enumerate(headers, start=1):
        c = ws.cell(row=1, column=i, value=h)
        c.fill, c.font = HDR_FILL, HDR_FONT
        c.alignment = Alignment(horizontal="center", wrap_text=True)
    for j, w in enumerate(week_starts):
        c = ws.cell(row=1, column=len(headers) + 1 + j, value=w)
        c.fill, c.font = HDR_FILL, HDR_FONT
        c.number_format = "dd-mmm"
        c.alignment = Alignment(horizontal="center")
    ws.row_dimensions[1].height = 30
    ws.freeze_panes = "D2"
    for i, r in enumerate(acts, start=2):
        vals = [r["code"], r.get("wbs"), r["name"], r["type"], r["status"], r.get("duration"), r.get("remaining"), (r.get("pct") / 100 if r.get("pct") is not None else 0),
                _d(r.get("start")), _d(r.get("finish")), _d(r.get("late_start")), _d(r.get("late_finish")), r.get("total_float"),
                r.get("free_float"), "Y" if r["critical"] else "", r.get("predecessors") or "", r.get("successors") or "",
                r.get("constraint") or "", r.get("responsible") or "", r.get("calendar") or "", r.get("notes") or ""]
        for j, v in enumerate(vals, start=1):
            c = ws.cell(row=i, column=j, value=v)
            c.border = BORDER
            if j in (9, 10, 11, 12) and v is not None:
                c.number_format = "dd-mmm-yy"
            if j == 8:
                c.number_format = "0%"
            if j == 1 and r["critical"]:
                c.font = Font(bold=True, color="C00000")
        s, f = _d(r.get("start")), _d(r.get("finish"))
        if s and f:
            for j, w in enumerate(week_starts):
                if w <= f and w + timedelta(days=6) >= s:
                    c = ws.cell(row=i, column=len(headers) + 1 + j)
                    c.fill = CRIT_FILL if r["critical"] else (DONE_FILL if r["status"] == "completed" else NORM_FILL)
    widths = [9, 7, 44, 15, 12, 9, 10, 10, 11, 11, 11, 11, 9, 9, 8, 22, 22, 22, 14, 12, 30]
    for j, wdt in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(j)].width = wdt
    for j in range(len(week_starts)):
        ws.column_dimensions[get_column_letter(len(headers) + 1 + j)].width = 4
    # ---------------------------------------------------------------- logic
    wl = wb.create_sheet("Logic")
    for i, h in enumerate(["Predecessor", "Successor", "Type", "Lag (wd)", "Successor name"], start=1):
        c = wl.cell(row=1, column=i, value=h)
        c.fill, c.font = HDR_FILL, HDR_FONT
    r = 2
    for a in acts:
        for p in a.get("pred_detail") or []:
            wl.cell(row=r, column=1, value=p["code"])
            wl.cell(row=r, column=2, value=a["code"])
            wl.cell(row=r, column=3, value=p["type"])
            wl.cell(row=r, column=4, value=p["lag"] or 0)
            wl.cell(row=r, column=5, value=a["name"])
            r += 1
    for c, wdt in zip("ABCDE", (14, 14, 8, 10, 44)):
        wl.column_dimensions[c].width = wdt
    wl.freeze_panes = "A2"
    # ---------------------------------------------------------------- resources
    if svc is not None:
        try:
            res = svc.resource_list(proj["id"])
        except Exception:  # pragma: no cover
            res = []
        if res:
            wr = wb.create_sheet("Resources")
            for i, h in enumerate(["Code", "Name", "Type", "Unit", "Max/day", "Rate"], start=1):
                c = wr.cell(row=1, column=i, value=h)
                c.fill, c.font = HDR_FILL, HDR_FONT
            for i, x in enumerate(res, start=2):
                for j, k in enumerate(("code", "name", "rtype", "unit", "max_per_day", "rate"), start=1):
                    wr.cell(row=i, column=j, value=x.get(k))
            try:
                cs = svc.cost_summary(proj["id"])
                wr.cell(row=len(res) + 3, column=2, value="Budget cost").font = Font(bold=True)
                wr.cell(row=len(res) + 3, column=3, value=cs["total"]["budget_cost"]).number_format = "#,##0.00"
                wr.cell(row=len(res) + 4, column=2, value="Actual cost").font = Font(bold=True)
                wr.cell(row=len(res) + 4, column=3, value=cs["total"]["actual_cost"]).number_format = "#,##0.00"
            except Exception:  # pragma: no cover
                pass
            for c, wdt in zip("ABCDEF", (12, 28, 12, 8, 10, 12)):
                wr.column_dimensions[c].width = wdt
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out))
    return out
