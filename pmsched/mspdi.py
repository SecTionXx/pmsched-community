"""MS Project XML (MSPDI) import/export.

MSPDI is the exchange format both MS Project and Primavera P6 read/write, so it is the
practical bridge for schedules coming from contractors. Only the scheduling-relevant
subset is exchanged: outline (WBS), tasks, durations, milestones, % complete, logic with
lag, constraints, calendars (week mask + holidays), resources and assignments.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

from .calendar import to_date

log = logging.getLogger("pmsched")
NS = "http://schemas.microsoft.com/project"
ET.register_namespace("", NS)  # emit <Project xmlns="..."> instead of ns0: prefixes


def q(tag: str) -> str:
    return f"{{{NS}}}{tag}"


CT_TO_MSPDI = {"start_on_or_after": 4, "finish_on_or_before": 7, "start_on": 2, "finish_on": 3, "mandatory_start": 2,
               "mandatory_finish": 3, "as_late_as_possible": 1, "start_on_or_before": 5, "finish_on_or_after": 6}
MSPDI_TO_CT = {v: k for k, v in CT_TO_MSPDI.items() if k not in ("mandatory_start", "mandatory_finish")}
REL_TO_MSPDI = {"FF": 0, "FS": 1, "SF": 2, "SS": 3}
MSPDI_TO_REL = {v: k for k, v in REL_TO_MSPDI.items()}
HOURS_PER_DAY = 8


def _sub(parent, tag, text=None, **attrs):
    el = ET.SubElement(parent, q(tag))
    if text is not None:
        el.text = str(text)
    for k, v in attrs.items():
        el.set(k, str(v))
    return el


def _duration(days) -> str:
    mins = int(round(float(days or 0) * 60 * HOURS_PER_DAY))
    h, m = divmod(mins, 60)
    return f"PT{h}H{m}M0S"


def _hours(hours) -> str:
    return f"PT{int(round(float(hours or 0)))}H0M0S"


def _parse_duration(s) -> float:
    """PT#D T#H#M#S -> days (8 h/day)."""
    if not s:
        return 0.0
    m = re.match(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", s.strip())
    if not m:
        return 0.0
    d, h, mi, se = (int(x) if x else 0 for x in m.groups())
    return (d * HOURS_PER_DAY * 60 + h * 60 + mi + se / 60) / (HOURS_PER_DAY * 60)


def _ts(d, t="08:00:00"):
    return f"{to_date(d).isoformat()}T{t}" if d else None


def _iter(parent, tag):
    """Yield children (anywhere below) with the given tag, with or without the MSPDI namespace."""
    for el in parent.iter():
        if el.tag in (q(tag), tag):
            yield el


def _find(parent, tag):
    for el in parent:
        if el.tag in (q(tag), tag):
            return el
    return None


def _text(parent, tag):
    el = _find(parent, tag)
    return el.text.strip() if el is not None and el.text else None


def _int(parent, tag, default=0) -> int:
    try:
        return int(float(_text(parent, tag) or default))
    except ValueError:
        return default


def _children(parent, tag):
    return [el for el in parent if el.tag in (q(tag), tag)]


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------
def export_mspdi(svc, pid, path) -> Path:
    p = svc._project(pid)
    bls = svc.baseline_list(pid)
    data = svc.gantt_rows(pid, baseline=bls[0]["name"] if bls else None)
    summ = data["project"]
    now = datetime.now().isoformat(timespec="seconds")
    root = ET.Element(q("Project"))
    _sub(root, "SaveVersion", 14)
    _sub(root, "Name", p["name"])
    _sub(root, "Author", "pmsched")
    _sub(root, "LastSaved", now)
    _sub(root, "ScheduleFromStart", 1)
    _sub(root, "StartDate", _ts(summ.get("start") or p["plan_start"]))
    if p.get("data_date"):
        _sub(root, "StatusDate", _ts(p["data_date"]))
    if summ.get("finish"):
        _sub(root, "FinishDate", _ts(summ["finish"], "17:00:00"))
    if p.get("must_finish_by"):
        _sub(root, "Deadline", _ts(p["must_finish_by"], "17:00:00"))
    _sub(root, "FYStartDate", 1)
    _sub(root, "CriticalSlackLimit", 0)
    _sub(root, "CurrencyDigits", 2)
    _sub(root, "CurrencySymbol", "฿")
    _sub(root, "CurrencySymbolPosition", 0)
    _sub(root, "DefaultStartTime", "08:00:00")
    _sub(root, "DefaultFinishTime", "17:00:00")

    cals = svc.list_calendars(pid)
    cal_uid = {c["id"]: 1000 + c["id"] for c in cals}
    default_cal = next((c for c in cals if c.get("is_default")), cals[0] if cals else None)
    if default_cal:
        _sub(root, "CalendarUID", cal_uid[default_cal["id"]])
    for c in cals:
        cal = _sub(root, "Calendar", UID=cal_uid[c["id"]])
        _sub(cal, "Name", c["name"])
        _sub(cal, "IsBaseCalendar", 1)
        _sub(cal, "BaseCalendarUID", -1)
        _sub(cal, "MinutesPerDay", HOURS_PER_DAY * 60)
        _sub(cal, "MinutesPerWeek", HOURS_PER_DAY * 60 * 5)
        _sub(cal, "DaysPerMonth", 20)
        wd = _sub(cal, "WeekDays")
        for dt in range(1, 8):  # 1 = Sunday ... 7 = Saturday
            working = c["week_mask"][(dt - 2) % 7] == "1"
            day = _sub(wd, "WeekDay")
            _sub(day, "DayType", dt)
            _sub(day, "DayWorking", 1 if working else 0)
            if working:
                wts = _sub(day, "WorkingTimes")
                for a, b in (("08:00:00", "12:00:00"), ("13:00:00", "17:00:00")):
                    wt = _sub(wts, "WorkingTime")
                    _sub(wt, "FromTime", a)
                    _sub(wt, "ToTime", b)
        if c["holidays"] or c["exception_workdays"]:
            exc = _sub(cal, "Exceptions")
            for d in list(c["holidays"]) + list(c["exception_workdays"]):
                working = d in c["exception_workdays"]
                e = _sub(exc, "Exception")
                _sub(e, "EnteredByOccurrences", 0)
                tp = _sub(e, "TimePeriod")
                _sub(tp, "FromDate", f"{d}T00:00:00")
                _sub(tp, "ToDate", f"{d}T23:59:59")
                _sub(e, "Occurrences", 1)
                _sub(e, "Name", "Extra workday" if working else "Holiday")
                _sub(e, "Type", 1)
                _sub(e, "DayWorking", 1 if working else 0)

    tasks = _sub(root, "Tasks")
    t0 = _sub(tasks, "Task")
    _sub(t0, "UID", 0)
    _sub(t0, "ID", 1)
    _sub(t0, "Name", p["name"])
    _sub(t0, "Type", 1)
    _sub(t0, "IsNull", 0)
    _sub(t0, "CreateDate", now)
    _sub(t0, "Start", _ts(summ.get("start") or p["plan_start"]))
    _sub(t0, "Finish", _ts(summ.get("finish"), "17:00:00"))
    _sub(t0, "Duration", _duration(summ.get("duration_workdays") or 0))
    _sub(t0, "Milestone", 0)
    _sub(t0, "Summary", 1)
    _sub(t0, "Critical", 0)
    _sub(t0, "PercentComplete", int(summ.get("pct_complete") or 0))

    uid_of, task_el, counters, counter = {}, {}, [], 1

    def outline(level: int) -> str:
        while len(counters) < level:
            counters.append(0)
        counters[level - 1] += 1
        del counters[level:]
        return ".".join(str(x) for x in counters)

    for r in data["rows"]:
        level = int(r.get("level") or 0) + 1
        on = outline(level)
        is_wbs = r["kind"] == "wbs"
        t = _sub(tasks, "Task")
        _sub(t, "UID", counter)
        _sub(t, "ID", counter + 1)
        _sub(t, "Name", r["name"])
        _sub(t, "Type", 1)
        _sub(t, "IsNull", 0)
        _sub(t, "CreateDate", now)
        if not is_wbs and r.get("responsible"):
            _sub(t, "Contact", r["responsible"])
        _sub(t, "WBS", (r["code"] if is_wbs else "") or on)
        _sub(t, "OutlineNumber", on)
        _sub(t, "OutlineLevel", level)
        if not is_wbs:
            _sub(t, "Priority", 500)
        _sub(t, "Start", _ts(r.get("start")))
        _sub(t, "Finish", _ts(r.get("finish"), "17:00:00"))
        _sub(t, "Duration", _duration(r.get("duration") or 0))
        is_ms = (not is_wbs) and (r["type"] in ("start_milestone", "finish_milestone") or (r.get("duration") or 0) == 0)
        _sub(t, "Milestone", 1 if is_ms else 0)
        _sub(t, "Summary", 1 if is_wbs else 0)
        _sub(t, "Critical", 1 if r.get("critical") else 0)
        _sub(t, "PercentComplete", int(round(float(r.get("pct") or 0))))
        if not is_wbs:
            _sub(t, "PercentWorkComplete", int(round(float(r.get("pct") or 0))))
            ct = (r.get("constraint") or "").split(" ", 1)
            if ct and ct[0]:
                _sub(t, "ConstraintType", CT_TO_MSPDI.get(ct[0], 0))
                if len(ct) > 1:
                    _sub(t, "ConstraintDate", _ts(ct[1]))
            if r.get("calendar"):
                cal_row = next((c for c in cals if c["name"].lower() == str(r["calendar"]).lower()), None)
                if cal_row and default_cal and cal_row["id"] != default_cal["id"]:
                    _sub(t, "CalendarUID", cal_uid[cal_row["id"]])
            _sub(t, "Text1", r["code"])
            if r["status"] == "completed":
                _sub(t, "ActualStart", _ts(r.get("actual_start") or r.get("start")))
                _sub(t, "ActualFinish", _ts(r.get("actual_finish") or r.get("finish"), "17:00:00"))
                _sub(t, "ActualDuration", _duration(r.get("duration") or 0))
                _sub(t, "RemainingDuration", _duration(0))
            elif r["status"] == "in_progress":
                _sub(t, "ActualStart", _ts(r.get("actual_start") or r.get("start")))
                _sub(t, "RemainingDuration", _duration(r.get("remaining") or 0))
                _sub(t, "ActualDuration", _duration(max(0.0, (r.get("duration") or 0) - (r.get("remaining") or 0))))
            if r.get("baseline"):
                b = _sub(t, "Baseline")
                _sub(b, "Number", 0)
                _sub(b, "Start", _ts(r["baseline"].get("start")))
                _sub(b, "Finish", _ts(r["baseline"].get("finish"), "17:00:00"))
                _sub(b, "Duration", _duration(((to_date(r["baseline"]["finish"]) - to_date(r["baseline"]["start"])).days + 1) if r["baseline"].get("start") and r["baseline"].get("finish") else 0))
            if r.get("notes"):
                _sub(t, "Notes", r["notes"])
            uid_of[r["code"]] = counter
            task_el[r["code"]] = t
        counter += 1

    for r in data["rows"]:
        if r["kind"] != "activity":
            continue
        for pd in r.get("pred_detail") or []:
            if pd["code"] not in uid_of:
                continue
            link = _sub(task_el[r["code"]], "PredecessorLink")
            _sub(link, "PredecessorUID", uid_of[pd["code"]])
            _sub(link, "Type", REL_TO_MSPDI.get(pd["type"], 1))
            _sub(link, "CrossProject", 0)
            _sub(link, "LinkLag", 0)
            _sub(link, "Lag", int(round(float(pd.get("lag") or 0) * 60 * HOURS_PER_DAY * 10)))

    resources = svc.resource_list(pid)
    if resources:
        rs = _sub(root, "Resources")
        ruid = {x["id"]: i for i, x in enumerate(resources, start=1)}
        for x in resources:
            e = _sub(rs, "Resource")
            _sub(e, "UID", ruid[x["id"]])
            _sub(e, "ID", ruid[x["id"]])
            _sub(e, "Name", x["name"])
            _sub(e, "Type", 1 if x["rtype"] == "labor" else 0)
            _sub(e, "MaxUnits", (float(x["max_per_day"]) / HOURS_PER_DAY) if (x["max_per_day"] and x["rtype"] == "labor") else 1)
            _sub(e, "StandardRate", float(x["rate"] or 0))
            _sub(e, "StandardRateFormat", 2 if (x["unit"] or "h") == "h" else 3)
        assigns = svc._all("SELECT x.* FROM assignments x JOIN activities a ON a.id=x.activity_id WHERE a.project_id=?", (pid,))
        if assigns:
            unit_by_res = {x["id"]: (x["unit"] or "h") for x in resources}
            code_by_id = {a["id"]: a["code"] for a in svc._all("SELECT id, code FROM activities WHERE project_id=?", (pid,))}
            asg = _sub(root, "Assignments")
            for k, x in enumerate(assigns, start=1):
                code = code_by_id.get(x["activity_id"])
                if code not in uid_of:
                    continue
                e = _sub(asg, "Assignment")
                _sub(e, "UID", k)
                _sub(e, "TaskUID", uid_of[code])
                _sub(e, "ResourceUID", ruid.get(x["resource_id"], -1))
                units = float(x["budget_units"] or 0)
                if unit_by_res.get(x["resource_id"], "h") == "d":
                    units *= HOURS_PER_DAY
                _sub(e, "Work", _hours(units))
                _sub(e, "ActualWork", _hours(float(x["actual_units"] or 0)))
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(str(out), xml_declaration=True, encoding="UTF-8")
    return out


# ---------------------------------------------------------------------------
# import
# ---------------------------------------------------------------------------
def import_mspdi(svc, path, project=None, name=None, mode="replace", schedule=True) -> dict:
    root = ET.parse(str(path)).getroot()
    if root.tag not in (q("Project"), "Project"):
        raise ValueError(f"not an MS Project XML (MSPDI) file: root element is {root.tag}")
    pname = name or _text(root, "Name") or Path(path).stem
    start = (_text(root, "StartDate") or "")[:10] or None
    status_date = (_text(root, "StatusDate") or "")[:10] or None
    if project is None:
        pid = svc.create_project(pname, plan_start=start or datetime.now().date())["id"]
    else:
        pid = svc._project(project)["id"]
        if mode == "replace":
            svc._run("DELETE FROM activities WHERE project_id=?", (pid,))
            svc._run("DELETE FROM wbs WHERE project_id=?", (pid,))
    if status_date:
        svc.update_project(pid, data_date=status_date)
    deadline = (_text(root, "Deadline") or "")[:10] or None
    if deadline:
        svc.update_project(pid, must_finish_by=deadline)

    # calendars
    proj_cal_uid = _text(root, "CalendarUID") or "1"
    cal_name_by_uid, n_cal = {}, 0
    for cal in _children(root, "Calendar"):
        uid = cal.get("UID") or _text(cal, "UID") or "1"
        mask = ["0"] * 7
        wd = _find(cal, "WeekDays")
        if wd is not None:
            for day in _children(wd, "WeekDay"):
                dt, working = _int(day, "DayType", 0), _int(day, "DayWorking", 0)
                if 1 <= dt <= 7 and working:
                    mask[(dt - 2) % 7] = "1"
        holidays, extra = [], []
        exc = _find(cal, "Exceptions")
        if exc is not None:
            for e in _children(exc, "Exception"):
                tp = _find(e, "TimePeriod")
                a, b = (_text(tp, "FromDate") or "")[:10] if tp is not None else "", (_text(tp, "ToDate") or "")[:10] if tp is not None else ""
                working = _int(e, "DayWorking", 0)
                try:
                    d0, d1 = to_date(a), to_date(b)
                except Exception:
                    continue
                d = d0
                while d <= d1 and (d - d0).days < 62:
                    (extra if working else holidays).append(d.isoformat())
                    d += timedelta(days=1)
        nm = "Standard" if uid == proj_cal_uid else (_text(cal, "Name") or f"Calendar {uid}")
        svc.upsert_calendar(pid, nm, week_mask="".join(mask) or "1111100", holidays=holidays, exception_workdays=extra,
                            set_default=(uid == proj_cal_uid))
        cal_name_by_uid[uid] = nm
        n_cal += 1

    # tasks
    tasks_el = _find(root, "Tasks")
    if tasks_el is None:
        raise ValueError("MSPDI file has no Tasks element")
    task_by_uid, ordered = {}, []
    for t in _children(tasks_el, "Task"):
        uid = _text(t, "UID")
        if uid == "0":
            continue
        rec = {
            "uid": uid, "id": _text(t, "ID") or uid, "code": _text(t, "Text1") or _text(t, "ID") or uid,
            "name": _text(t, "Name") or "Task", "summary": _int(t, "Summary", 0) == 1,
            "level": _int(t, "OutlineLevel", 1), "outline": _text(t, "OutlineNumber") or "",
            "duration": _parse_duration(_text(t, "Duration")), "milestone": _int(t, "Milestone", 0) == 1,
            "pct": float(_text(t, "PercentComplete") or 0), "start": (_text(t, "Start") or "")[:10] or None,
            "finish": (_text(t, "Finish") or "")[:10] or None,
            "constraint": MSPDI_TO_CT.get(_int(t, "ConstraintType", 0)), "constraint_date": (_text(t, "ConstraintDate") or "")[:10] or None,
            "notes": _text(t, "Notes"), "responsible": _text(t, "Contact"), "calendar_uid": _text(t, "CalendarUID"),
            "preds": [], "actual_start": (_text(t, "ActualStart") or "")[:10] or None,
            "actual_finish": (_text(t, "ActualFinish") or "")[:10] or None,
            "remaining_days": (_parse_duration(_text(t, "RemainingDuration")) if _text(t, "RemainingDuration") else None),
            "baseline": None,
        }
        for link in _children(t, "PredecessorLink"):
            try:
                lag = float(_text(link, "Lag") or 0) / (60 * HOURS_PER_DAY * 10)
            except ValueError:
                lag = 0.0
            rec["preds"].append({"uid": _text(link, "PredecessorUID"), "type": MSPDI_TO_REL.get(_int(link, "Type", 1), "FS"), "lag": lag})
        for b in _children(t, "Baseline"):
            if _int(b, "Number", 0) == 0:
                rec["baseline"] = ((_text(b, "Start") or "")[:10], (_text(b, "Finish") or "")[:10])
        task_by_uid[uid] = rec
        ordered.append(rec)
    ordered.sort(key=lambda r: int(r["id"]) if str(r["id"]).isdigit() else 10 ** 9)

    n_wbs = 0
    for r in ordered:
        if r["summary"]:
            svc._ensure_wbs(pid, r["outline"] or r["code"], r["name"])
            n_wbs += 1
    seen, created = set(), 0
    for r in ordered:
        if r["summary"]:
            continue
        code, k = r["code"], 1
        while code.lower() in seen:
            k += 1
            code = f"{r['code']}-{k}"
        seen.add(code.lower())
        r["final_code"] = code
        wbs = r["outline"].rsplit(".", 1)[0] if "." in r["outline"] else None
        atype = "finish_milestone" if (r["milestone"] or r["duration"] == 0) else "task"
        fields = {"wbs": wbs, "duration": r["duration"], "type": atype, "responsible": r["responsible"], "notes": r["notes"] or "", "auto_wbs": True}
        if r["calendar_uid"] and r["calendar_uid"] in cal_name_by_uid:
            fields["calendar"] = cal_name_by_uid[r["calendar_uid"]]
        if r["constraint"] and r["constraint_date"]:
            fields["constraint_type"] = r["constraint"]
            fields["constraint_date"] = r["constraint_date"]
        elif r["constraint"] == "as_late_as_possible":
            fields["constraint_type"] = "as_late_as_possible"
        if r["pct"] >= 100:
            fields.update({"actual_finish": r["actual_finish"] or r["finish"], "actual_start": r["actual_start"] or r["start"]})
        elif r["pct"] > 0 or r["actual_start"]:
            fields.update({"pct": r["pct"], "actual_start": r["actual_start"] or r["start"]})
            if r.get("remaining_days") is not None:
                fields["remaining"] = r["remaining_days"]
        svc.add_activity(pid, code, r["name"], **fields)
        created += 1
    links = 0
    for r in ordered:
        if r["summary"] or not r["preds"]:
            continue
        preds = [{"code": task_by_uid[pd["uid"]]["final_code"], "type": pd["type"], "lag": pd["lag"]}
                 for pd in r["preds"] if pd["uid"] in task_by_uid and "final_code" in task_by_uid[pd["uid"]]]
        try:
            svc.update_activity(pid, r["final_code"], predecessors=preds)
            links += len(preds)
        except Exception as e:
            log.warning("mspdi import: logic for %s skipped: %s", r["final_code"], e)
    # resources & assignments
    res_uid, n_assign = {}, 0
    res_el = _find(root, "Resources")
    if res_el is not None:
        for r in _children(res_el, "Resource"):
            nm = _text(r, "Name")
            if not nm:
                continue
            rtype = "labor" if _int(r, "Type", 1) == 1 else "nonlabor"
            try:
                max_units = float(_text(r, "MaxUnits") or 1)
            except ValueError:
                max_units = 1.0
            try:
                svc.resource_add(pid, nm, code=nm[:16], rtype=rtype, unit=("h" if rtype == "labor" else "ea"),
                                 max_per_day=(max_units * HOURS_PER_DAY if rtype == "labor" else None),
                                 rate=float(_text(r, "StandardRate") or 0))
            except Exception as e:
                log.warning("mspdi import: resource %s skipped: %s", nm, e)
            res_uid[_text(r, "UID")] = nm
    asg_el = _find(root, "Assignments")
    if asg_el is not None:
        for a in _children(asg_el, "Assignment"):
            task, res = task_by_uid.get(_text(a, "TaskUID")), res_uid.get(_text(a, "ResourceUID"))
            if not task or task["summary"] or not res or "final_code" not in task:
                continue
            try:
                svc.assign(pid, task["final_code"], res, budget_units=_parse_duration(_text(a, "Work")) * HOURS_PER_DAY,
                           actual_units=_parse_duration(_text(a, "ActualWork")) * HOURS_PER_DAY)
                n_assign += 1
            except Exception as e:
                log.warning("mspdi import: assignment skipped: %s", e)
    if schedule:
        svc.schedule(pid)
    # baseline (Number = 0) when present
    n_base = 0
    with_base = [r for r in ordered if r.get("baseline") and not r["summary"] and "final_code" in r]
    if with_base:
        svc.baseline_save(pid, "BL1")
        bl = svc._one("SELECT id FROM baselines WHERE project_id=? AND name='BL1' COLLATE NOCASE", (pid,))
        act = {a["code"].lower(): a["id"] for a in svc._all("SELECT id, code FROM activities WHERE project_id=?", (pid,))}
        keep = [act[r["final_code"].lower()] for r in with_base if r["final_code"].lower() in act]
        if keep:
            svc._run(f"DELETE FROM baseline_activities WHERE baseline_id=? AND activity_id NOT IN ({','.join('?' * len(keep))})",
                     (bl["id"], *keep))
        for r in with_base:
            if r["final_code"].lower() in act and r["baseline"][0]:
                svc._run("UPDATE baseline_activities SET planned_start=?, planned_finish=? WHERE baseline_id=? AND activity_id=?",
                         (r["baseline"][0], r["baseline"][1], bl["id"], act[r["final_code"].lower()]))
        n_base = 1
    summ = svc._project_summary(svc._project(pid))
    return {"project": summ["name"], "project_id": pid, "source": str(path), "n_wbs": n_wbs, "n_activities": created,
            "n_logic": links, "n_assignments": n_assign, "n_calendars": n_cal, "baseline": bool(n_base),
            "schedule": {k: summ[k] for k in ("start", "finish", "n_critical", "n_activities", "duration_workdays")} if schedule else None}
