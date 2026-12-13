"""pmsched test-suite: calendar, CPM engine, service layer, import/export round-trips, rendering, MCP server."""
from __future__ import annotations

import asyncio
import csv
import json
import os
import re
from datetime import date

import pytest

from pmsched.calendar import WorkCalendar, parse_week_mask, to_date
from pmsched.cpm import Act, Rel, ScheduleError, run_schedule
from pmsched.service import PMError, Service

# --------------------------------------------------------------------------- helpers
DEMO = [
    ("A100", "Basic design", "1.1", 5, []),
    ("A200", "Detailed design", "1.1", 10, ["A100"]),
    ("A300", "Design approval", "1.1", 0, ["A200"]),
    ("P100", "PO chiller", "2", 1, ["A100SS+3"]),
    ("P200", "Chiller delivery", "2", 45, ["P100"]),
    ("P300", "AHU delivery", "2", 30, ["P100"]),
    ("I100", "Site prep", "3", 5, ["A300"]),
    ("I200", "Install chiller", "3", 10, ["I100", "P200"]),
    ("I300", "Install AHUs", "3", 12, ["I100", "P300"]),
    ("I400", "Piping & wiring", "3", 8, ["I200SS+3", "I300SS+2"]),
    ("T100", "Testing & commissioning", "4", 7, ["I400"]),
    ("T200", "Handover", "4", 0, ["T100"]),
]


@pytest.fixture
def svc(tmp_path):
    s = Service(db_path=tmp_path / "t.db", output_dir=tmp_path / "out")
    yield s
    s.close()


def build_demo(svc, name="Demo HVAC", **kw):
    p = svc.create_project(name, plan_start="2026-01-05", **kw)
    pid = p["id"]
    for code, wname in [("1", "Engineering"), ("1.1", "Design"), ("2", "Procurement"), ("3", "Installation"), ("4", "T&C")]:
        svc.add_wbs(pid, code, wname)
    svc.upsert_calendar(pid, "Site 6d", week_mask="6d", holidays="2026-01-13")
    for code, aname, wbs, dur, preds in DEMO:
        svc.add_activity(pid, code, aname, wbs=wbs, duration=dur, type=("finish_milestone" if dur == 0 else "task"),
                         predecessors=preds, calendar=("Site 6d" if code.startswith("I") else None))
    return pid


def acts_of(svc, pid):
    return {a["code"]: a for a in svc.list_activities(pid, max_rows=500)["activities"]}


# --------------------------------------------------------------------------- calendar
def test_week_mask_parsing():
    assert parse_week_mask("mon-fri") == "1111100"
    assert parse_week_mask("mon-sat") == "1111110"
    assert parse_week_mask("7d") == "1111111"
    assert parse_week_mask("sun-thu") == "1111001"
    assert parse_week_mask("mon,tue,wed") == "1110000"
    assert parse_week_mask([0, 6]) == "1000001"
    assert parse_week_mask("1111100") == "1111100"
    with pytest.raises(ValueError):
        parse_week_mask("monday-funday")


def test_calendar_navigation():
    cal = WorkCalendar(holidays=["2026-01-13"], exception_workdays=["2026-01-10"])  # Sat 10 Jan made working
    assert to_date("2026-01-10T08:00:00") == date(2026, 1, 10)
    assert cal.is_workday(date(2026, 1, 10))          # exception Saturday
    assert not cal.is_workday(date(2026, 1, 11))      # Sunday
    assert not cal.is_workday(date(2026, 1, 13))      # holiday
    assert cal.roll_forward(date(2026, 1, 10)) == date(2026, 1, 10)
    assert cal.roll_forward(date(2026, 1, 11)) == date(2026, 1, 12)
    assert cal.roll_back(date(2026, 1, 11)) == date(2026, 1, 10)
    assert cal.next_workday(date(2026, 1, 9)) == date(2026, 1, 10)
    assert cal.prev_workday(date(2026, 1, 12)) == date(2026, 1, 10)
    assert cal.add_workdays(date(2026, 1, 5), 4) == date(2026, 1, 9)       # Mon +4 wd (Sat 10th is an extra workday, 13th a holiday)
    assert cal.add_workdays(date(2026, 1, 9), 2) == date(2026, 1, 12)     # Sat 10th + Mon 12th (13th is a holiday)
    assert cal.add_workdays(date(2026, 1, 9), 3) == date(2026, 1, 14)     # Sat 10th, Mon 12th, Tue 14th
    assert cal.add_workdays(date(2026, 1, 12), -1) == date(2026, 1, 10)   # Sat 10th is an exception workday
    assert cal.add_workdays(date(2026, 1, 12), 0) == date(2026, 1, 12)
    assert cal.workdays_between(date(2026, 1, 5), date(2026, 1, 9)) == 5
    assert cal.workdays_between(date(2026, 1, 9), date(2026, 1, 5)) == -5
    assert list(cal.workdays(date(2026, 1, 9), date(2026, 1, 14))) == [date(2026, 1, 9), date(2026, 1, 10), date(2026, 1, 12), date(2026, 1, 14)]


# --------------------------------------------------------------------------- CPM
def test_cpm_classic_network():
    cal = WorkCalendar()
    acts = [Act(1, "A", duration=3, calendar=cal), Act(2, "B", duration=4, calendar=cal), Act(3, "C", duration=2, calendar=cal),
            Act(4, "D", duration=5, calendar=cal), Act(5, "E", type="finish_milestone", duration=0, calendar=cal)]
    rels = [Rel(1, 1, 2), Rel(2, 1, 3), Rel(3, 2, 4), Rel(4, 3, 4), Rel(5, 4, 5)]
    s = run_schedule(acts, rels, date(2026, 1, 5))
    got = {a.code: (s[a.id].early_start, s[a.id].early_finish, s[a.id].late_start, s[a.id].late_finish, s[a.id].total_float, s[a.id].free_float, s[a.id].critical) for a in acts}
    assert got["A"] == (date(2026, 1, 5), date(2026, 1, 7), date(2026, 1, 5), date(2026, 1, 7), 0, 0, True)
    assert got["B"] == (date(2026, 1, 8), date(2026, 1, 13), date(2026, 1, 8), date(2026, 1, 13), 0, 0, True)
    assert got["C"] == (date(2026, 1, 8), date(2026, 1, 9), date(2026, 1, 12), date(2026, 1, 13), 2, 2, False)
    assert got["D"] == (date(2026, 1, 14), date(2026, 1, 20), date(2026, 1, 14), date(2026, 1, 20), 0, 0, True)
    assert got["E"][0] == date(2026, 1, 21) and got["E"][6] is True
    assert s.log["critical_activities"] == ["A", "B", "D", "E"]
    assert s.log["duration_workdays"] == 13


def test_cpm_relationship_types_and_lags():
    cal = WorkCalendar()
    acts = [Act(1, "P", duration=5, calendar=cal), Act(2, "S1", duration=3, calendar=cal),
            Act(3, "S2", duration=4, calendar=cal), Act(4, "S3", duration=3, calendar=cal)]
    rels = [Rel(1, 1, 2, "SS", 2), Rel(2, 1, 3, "FF", -1), Rel(3, 1, 4, "SF", 3)]
    s = run_schedule(acts, rels, date(2026, 1, 5))
    assert s[2].early_start == date(2026, 1, 7) and s[2].early_finish == date(2026, 1, 9)
    assert s[3].early_start == date(2026, 1, 5) and s[3].early_finish == date(2026, 1, 8)
    assert s[4].early_start == date(2026, 1, 6) and s[4].early_finish == date(2026, 1, 8)
    assert s[2].critical and not s[3].critical


def test_cpm_constraints():
    cal = WorkCalendar()
    base = [Act(1, "A", duration=3, calendar=cal), Act(2, "B", duration=3, calendar=cal)]
    # start on or after pushes the start forward
    a = Act(2, "B", duration=3, calendar=cal, constraint_type="start_on_or_after", constraint_date=date(2026, 1, 20))
    s = run_schedule([base[0], a], [Rel(1, 1, 2)], date(2026, 1, 5))
    assert s[2].early_start == date(2026, 1, 20) and s[1].total_float == 8
    # finish on or before -> negative float when impossible
    b = Act(2, "B", duration=3, calendar=cal, constraint_type="finish_on_or_before", constraint_date=date(2026, 1, 7))
    s = run_schedule([base[0], b], [Rel(1, 1, 2)], date(2026, 1, 5))
    assert s[2].total_float < 0 and s[2].violations
    # as late as possible moves the activity to its late dates
    c = Act(2, "B", duration=3, calendar=cal, constraint_type="as_late_as_possible")
    d = Act(3, "C", duration=3, calendar=cal)
    s = run_schedule([base[0], c, d], [Rel(1, 1, 2), Rel(2, 2, 3)], date(2026, 1, 5))
    assert s[2].early_start == date(2026, 1, 8) and s[2].total_float == 0
    # start on or before caps the late start of an activity that otherwise has float
    e = Act(2, "B", duration=3, calendar=cal, constraint_type="start_on_or_before", constraint_date=date(2026, 1, 9))
    long = Act(3, "D", duration=10, calendar=cal)
    s = run_schedule([base[0], e, long], [Rel(1, 1, 2), Rel(2, 1, 3)], date(2026, 1, 5))
    assert s[2].total_float == 1 and s[2].late_start == date(2026, 1, 9)
    with pytest.raises(ScheduleError):
        run_schedule([base[0], Act(2, "B", duration=3, calendar=cal, constraint_type="weird")], [], date(2026, 1, 5))


def test_cpm_cycle_detection():
    cal = WorkCalendar()
    acts = [Act(1, "X", calendar=cal), Act(2, "Y", calendar=cal), Act(3, "Z", calendar=cal)]
    with pytest.raises(ScheduleError, match="X -> Y -> Z -> X"):
        run_schedule(acts, [Rel(1, 1, 2), Rel(2, 2, 3), Rel(3, 3, 1)], date(2026, 1, 5))
    with pytest.raises(ScheduleError, match="own predecessor"):
        run_schedule([Act(1, "X", calendar=cal)], [Rel(1, 1, 1)], date(2026, 1, 5))


def test_cpm_activity_calendars_and_progress():
    std, six = WorkCalendar(), WorkCalendar(week_mask="1111110")
    a = Act(1, "A", duration=6, calendar=six)
    b = Act(2, "B", duration=6, calendar=std)
    s = run_schedule([a, b], [], date(2026, 1, 5))
    assert s[1].early_finish == date(2026, 1, 10)     # Mon-Sat: 5,6,7,8,9,10
    assert s[2].early_finish == date(2026, 1, 12)     # Mon-Fri: 5,6,7,8,9,12
    # completed activity is fixed; in-progress keeps actual start; unstarted starts at the data date
    done = Act(1, "A", duration=5, calendar=std, status="completed", actual_start=date(2026, 1, 5), actual_finish=date(2026, 1, 9))
    prog = Act(2, "B", duration=10, calendar=std, status="in_progress", actual_start=date(2026, 1, 8), remaining=4)
    todo = Act(3, "C", duration=2, calendar=std)
    s = run_schedule([done, prog, todo], [Rel(1, 1, 2), Rel(2, 2, 3)], date(2026, 1, 23))
    assert s[1].early_finish == date(2026, 1, 9)
    assert s[2].early_start == date(2026, 1, 8) and s[2].early_finish == date(2026, 1, 28)   # remaining 4 wd laid out from data date 23-Jan
    assert s[3].early_start == date(2026, 1, 29)      # max(data date, logic)
    assert s.log["counts"]["completed"] == 1 and s.log["counts"]["in_progress"] == 1


def test_cpm_review_regressions():
    """Cases raised by the code review of the engine."""
    std, six = WorkCalendar(), WorkCalendar(week_mask="1111110")
    # 1. in-progress: remaining work is laid out from the data date, never from the actual start
    prog = Act(1, "P", duration=10, calendar=std, status="in_progress", actual_start=date(2025, 12, 22), remaining=10)
    succ = Act(2, "S", duration=1, calendar=std)
    s = run_schedule([prog, succ], [Rel(1, 1, 2)], date(2026, 1, 5))
    assert s[1].early_start == date(2025, 12, 22) and s[1].early_finish == date(2026, 1, 16)
    assert s[2].early_start == date(2026, 1, 19)
    # 2. as-late-as-possible never schedules unstarted work before the data date; unmet must-finish-by -> negative float
    a = Act(1, "A", duration=5, calendar=std, constraint_type="as_late_as_possible")
    s = run_schedule([a], [], date(2026, 1, 5), must_finish_by=date(2026, 1, 7))
    assert s[1].early_start == date(2026, 1, 5) and s[1].total_float < 0
    # 3. an in-progress ALAP activity keeps its actual start
    b = Act(1, "B", duration=5, calendar=std, constraint_type="as_late_as_possible", status="in_progress",
            actual_start=date(2026, 1, 5), remaining=3)
    s = run_schedule([b], [], date(2026, 1, 5))
    assert s[1].early_start == date(2026, 1, 5) and s[1].early_finish == date(2026, 1, 7)
    # 4. a start constraint on a Saturday rolls forward in both passes -> no spurious negative float
    c = Act(1, "C", duration=3, calendar=std, constraint_type="start_on", constraint_date=date(2026, 1, 10))
    s = run_schedule([c], [], date(2026, 1, 5))
    assert s[1].early_start == date(2026, 1, 12) and s[1].late_start == date(2026, 1, 12) and s[1].total_float == 0
    # 5. a mandatory constraint overrides logic and the override is reported
    p1 = Act(1, "P", duration=10, calendar=std)
    m = Act(2, "M", duration=2, calendar=std, constraint_type="mandatory_start", constraint_date=date(2026, 1, 7))
    s = run_schedule([p1, m], [Rel(1, 1, 2)], date(2026, 1, 5))
    assert s[2].early_start == date(2026, 1, 7) and any("overrides logic" in v for v in s[2].violations)
    # 6. a calendar without working days is rejected
    with pytest.raises(ValueError):
        parse_week_mask("0000000")
    with pytest.raises(ValueError):
        parse_week_mask([])
    # 7. cross-calendar SS bound: successor late start falls on a Saturday -> Mon-Fri predecessor late start is the Friday before
    pred = Act(1, "PRE", duration=2, calendar=std)
    su = Act(2, "SU", duration=2, calendar=six)
    tail = Act(3, "T", duration=3, calendar=std)
    s = run_schedule([pred, su, tail], [Rel(1, 1, 2, "SS"), Rel(2, 2, 3)], date(2026, 1, 5), must_finish_by=date(2026, 1, 15))
    assert s[2].late_start == date(2026, 1, 10) and s[1].late_start == date(2026, 1, 9) and s[1].total_float == 4
    # 8. a loop at the end of a long chain is reported as a logic loop, not a RecursionError
    acts = [Act(i, f"A{i}", calendar=std) for i in range(1, 1502)]
    rels = [Rel(i, i, i + 1) for i in range(1, 1501)] + [Rel(9999, 1501, 1)]
    with pytest.raises(ScheduleError, match="logic loop"):
        run_schedule(acts, rels, date(2026, 1, 5))
    # 9. predecessors of an ALAP activity that sits on the longest path stay critical
    x = Act(1, "X", duration=3, calendar=std)
    y = Act(2, "Y", duration=3, calendar=std, constraint_type="as_late_as_possible")
    s = run_schedule([x, y], [Rel(1, 1, 2)], date(2026, 1, 5))
    assert s[1].critical and s[2].critical


# --------------------------------------------------------------------------- service
def test_service_project_wbs_calendars(svc):
    p = svc.create_project("P1", plan_start="2026-01-05", must_finish_by="2026-06-30")
    assert p["data_date"] == "2026-01-05" and p["must_finish_by"] == "2026-06-30" and p["default_calendar"] == "Standard"
    with pytest.raises(PMError, match="already exists"):
        svc.create_project("p1")
    pid = p["id"]
    svc.add_wbs(pid, "1", "Eng")
    svc.add_wbs(pid, "1.1", "Design")                 # auto-parents to "1"
    tree = svc.wbs_tree(pid)
    assert tree[0]["code"] == "1" and tree[0]["children"][0]["code"] == "1.1"
    svc.upsert_calendar(pid, "Site", week_mask="mon-sat", holidays="2026-01-13, 2026-02-18..2026-02-20", set_default=True)
    cals = {c["name"]: c for c in svc.list_calendars(pid)}
    assert cals["Site"]["week_mask"] == "1111110" and cals["Site"]["holidays"] == ["2026-01-13", "2026-02-18", "2026-02-19", "2026-02-20"]
    assert cals["Site"]["is_default"]
    svc.upsert_calendar(pid, "Site", add_holidays="2026-04-13")
    assert "2026-04-13" in svc.upsert_calendar(pid, "Site")["holidays"]
    assert svc._project(pid)["default_calendar_id"] == cals["Site"]["id"]
    # numeric WBS codes must resolve as codes, never as row ids
    svc.add_wbs(pid, "2", "Procurement")
    svc.add_activity(pid, "P1", "x", wbs="2")
    assert svc.activity_get(pid, "P1")["predecessors"] == ""
    row = svc._one("SELECT w.code FROM activities a JOIN wbs w ON w.id=a.wbs_id WHERE a.code='P1'")
    assert row["code"] == "2"
    assert svc.update_project(pid, data_date="2026-01-20")["data_date"] == "2026-01-20"


def test_service_activities_logic_schedule(svc):
    pid = build_demo(svc, must_finish_by="2026-03-31")
    with pytest.raises(PMError, match="already exists"):
        svc.add_activity(pid, "A100", "dup")
    with pytest.raises(PMError, match="not found"):
        svc.add_logic(pid, "NOPE", "A100")
    svc.schedule(pid)
    a = acts_of(svc, pid)
    assert a["A100"]["start"] == "2026-01-05" and a["A100"]["finish"] == "2026-01-09"
    assert a["P100"]["start"] == "2026-01-08"                 # SS+3 from A100
    assert a["I200"]["start"] == "2026-03-13" and a["I200"]["finish"] == "2026-03-24"
    assert a["T200"]["start"] == "2026-04-06"
    assert a["A200"]["total_float"] == 24 and not a["A200"]["critical"]
    assert a["I100"]["total_float"] == 29                       # 6-day calendar: Jan 31 -> Mar 6 = 30 working days - 1
    assert a["T200"]["total_float"] == -4                     # finishes after must-finish-by 31-Mar
    assert a["P200"]["critical"] and a["P200"]["predecessors"] == "P100FS"
    assert a["I400"]["predecessors"] == "I200SS+3, I300SS+2"
    assert a["I200"]["calendar"] == "Site 6d"
    rep = svc.schedule_report(pid)
    assert rep["finish"] == "2026-04-06" and rep["critical"] == 7 and rep["counts"]["milestones"] == 2
    cp = svc.critical_path(pid)
    assert [x["code"] for x in cp["activities"]] == ["A100", "P100", "P200", "I200", "I400", "T100", "T200"]
    assert cp["activities"][1]["driving_predecessors"] == ["A100SS+3"]
    la = svc.lookahead(pid, weeks=2)
    assert {x["code"] for x in la["activities"]} >= {"A100", "A200"}
    assert svc.open_ends(pid) == {"no_predecessor": ["A100"], "no_successor": ["T200"]}
    # update duration / move / logic edits
    svc.update_activity(pid, "T100", duration=9)
    assert svc.activity_get(pid, "T100")["duration"] == 9
    svc.remove_logic(pid, "A100", "P100")
    assert svc.activity_get(pid, "P100")["predecessor_detail"] == []
    svc.update_activity(pid, "P100", predecessors=["A200SS"])
    assert svc.activity_get(pid, "P100")["predecessors"] == "A200SS"
    n = svc.delete_activity(pid, "T100")
    assert n["n_logic_removed"] == 2
    with pytest.raises(ScheduleError, match="logic loop"):
        svc.add_logic(pid, "I400", "T200")
        svc.add_logic(pid, "T200", "A100")                  # A100 -> ... -> I400 -> T200 -> A100
        svc.schedule(pid)


def test_service_progress_and_autocompute(svc):
    pid = build_demo(svc)
    svc.schedule(pid)
    r = svc.update_progress(pid, [{"code": "A100", "actual_finish": "2026-01-14"}, {"code": "A200", "pct": 40}], data_date="2026-01-23")
    a = acts_of(svc, pid)
    assert a["A100"]["status"] == "completed" and a["A100"]["pct"] == 100 and a["A100"]["actual_finish"] == "2026-01-14"
    assert a["A200"]["status"] == "in_progress" and a["A200"]["remaining"] == 6 and a["A200"]["start"] == "2026-01-12"
    assert a["A300"]["start"] == "2026-02-02"                 # A200 finishes 30-Jan (remaining laid out from data date 23-Jan) -> milestone next working day
    assert r["schedule"]["data_date"] == "2026-01-23" and r["schedule"]["counts"]["in_progress"] == 1
    # remaining -> pct consistency and reset
    x = svc.update_activity(pid, "A200", remaining=2)
    assert x["pct"] == 80 and x["remaining"] == 2
    x = svc.update_activity(pid, "A200", status="not_started")
    assert x["status"] == "not_started" and x["pct"] == 0 and x["remaining"] is None
    # auto-compute actuals from the data date (planned finish before dd -> completed)
    pid2 = build_demo(svc, "Auto")
    svc.schedule(pid2)
    log = svc.schedule(pid2, data_date="2026-02-27", autocompute_actuals=True)
    b = acts_of(svc, pid2)
    assert b["A300"]["status"] == "completed" and b["P300"]["status"] == "completed" and b["I100"]["status"] == "completed"
    assert b["I300"]["status"] == "in_progress" and 0 < b["I300"]["pct"] < 100
    assert log["counts"]["completed"] >= 5


def test_service_baseline_compare(svc):
    pid = build_demo(svc)
    svc.schedule(pid)
    svc.baseline_save(pid, "BL1")
    assert svc.baseline_list(pid)[0]["finish"] == "2026-04-06"
    svc.update_activity(pid, "P200", duration=55)
    svc.update_progress(pid, [{"code": "A100", "actual_finish": "2026-01-14"}, {"code": "A200", "pct": 40}], data_date="2026-01-23")
    cmp = svc.baseline_compare(pid, "BL1")
    by = {x["code"]: x for x in cmp["activities"]}
    assert by["P200"]["finish_variance"] > 0 and by["A100"]["finish_variance"] == 3   # A100 actually finished 14-Jan vs 09-Jan
    assert cmp["counts"]["late"] >= 3 and cmp["project_finish_variance"] == by["T200"]["finish_variance"]
    assert cmp["spi"] is not None and 0 < cmp["spi"] <= 1 and 0 < cmp["earned_pct"] < 10   # only A100 (5d) + 40% of A200 earned
    with pytest.raises(PMError, match="not found"):
        svc.baseline_compare(pid, "nope")
    rows = svc.gantt_rows(pid, baseline="BL1")["rows"]
    assert any(r.get("baseline") for r in rows if r["kind"] == "activity")
    svc.baseline_delete(pid, "BL1")
    assert svc.baseline_list(pid) == []


def test_service_resources_and_cost(svc):
    pid = build_demo(svc)
    svc.schedule(pid)
    svc.resource_add(pid, "Technician", "TECH", "labor", "h", 40, 500)
    svc.resource_add(pid, "Crane", "CRANE", "nonlabor", "d", None, 15000)
    svc.assign(pid, "I200", "TECH", 240)
    svc.assign(pid, "I200", "CRANE", 2)
    svc.assign(pid, "I200", "TECH", 300, actual_units=100)   # update keeps actual when omitted
    cs = svc.cost_summary(pid)
    assert cs["total"]["budget_cost"] == 300 * 500 + 2 * 15000 and cs["total"]["actual_cost"] == 100 * 500
    assert {x["wbs"] for x in cs["by_wbs"]} == {"3"}
    usage = svc.resource_usage(pid, resource="TECH")
    assert sum(w["units"] for w in usage["weekly"]) == pytest.approx(300)
    assert usage["n_over_allocation_days"] == 0               # 30 h/day over 10 days <= 40
    svc.assign(pid, "I100", "TECH", 300)                      # 60 h/day over 5 days -> over-allocated
    assert svc.resource_usage(pid, resource="TECH")["n_over_allocation_days"] > 0
    with pytest.raises(PMError, match="already exists"):
        svc.resource_add(pid, "tech")


def test_service_csv_and_json_roundtrip(svc, tmp_path):
    pid = build_demo(svc)
    svc.schedule(pid)
    svc.baseline_save(pid)
    svc.update_progress(pid, [{"code": "A100", "actual_finish": "2026-01-14"}, {"code": "A200", "pct": 40}], data_date="2026-01-23")
    svc.resource_add(pid, "Technician", "TECH", "labor", "h", 4, 500)
    svc.assign(pid, "I200", "TECH", 240)
    ref = acts_of(svc, pid)
    # JSON: full backup incl. data date, calendars, resources, baseline
    jp = svc.export(pid, "json", tmp_path / "b.json")["path"]
    r = svc.import_file(jp, name="RT-JSON")
    got = acts_of(svc, r["project_id"])
    for code, a in ref.items():
        for k in ("start", "finish", "duration", "total_float", "critical", "predecessors", "pct", "status", "calendar"):
            assert got[code][k] == a[k], (code, k, got[code][k], a[k])
    assert svc._project(r["project_id"])["data_date"] == "2026-01-23"
    assert svc.baseline_list(r["project_id"]) and svc.cost_summary(r["project_id"])["total"]["budget_cost"] == 120000
    # CSV table: activities + logic + progress. A table carries calendar NAMES only, so the target
    # calendar must exist with the same definition (JSON/MSPDI carry the definition themselves).
    cp = svc.export(pid, "csv", tmp_path / "s.csv")["path"]
    r = svc.import_file(cp, name="RT-CSV")
    assert r["n_errors"] == 0 and r["links"] == 14
    svc.upsert_calendar(r["project_id"], "Site 6d", week_mask="6d", holidays="2026-01-13")
    svc.schedule(r["project_id"], data_date="2026-01-23")
    got = acts_of(svc, r["project_id"])
    for code, a in ref.items():
        for k in ("start", "finish", "duration", "total_float", "predecessors", "pct", "status"):
            assert got[code][k] == a[k], (code, k, got[code][k], a[k])
    # a hand-written table with Thai headers aliases, merge mode
    table = tmp_path / "t.csv"
    table.write_text("ID,Name,WBS,Duration,Predecessors\nX1,งานเตรียม,9,3,\nX2,งานติดตั้ง,9.1,4,X1FS+1\n", encoding="utf-8")
    r = svc.import_file(str(table), name="Imported", mode="merge")
    x = acts_of(svc, r["project_id"])
    assert x["X2"]["predecessors"] == "X1FS+1" and x["X2"]["wbs"] == "9.1"
    assert x["X2"]["start"] > x["X1"]["finish"]
    assert [w["code"] for w in svc.list_wbs(r["project_id"])] == ["9", "9.1"]
    bad = tmp_path / "bad.csv"
    bad.write_text("id,name,duration,predecessors\nB1,x,2,NOPE\n", encoding="utf-8")
    r = svc.import_file(str(bad), name="Bad")
    assert r["n_errors"] == 1 and "NOPE" in r["errors"][0]["error"]


def test_service_mspdi_roundtrip(svc, tmp_path):
    pid = build_demo(svc)
    svc.schedule(pid)
    svc.baseline_save(pid)
    svc.update_progress(pid, [{"code": "A100", "actual_finish": "2026-01-14"}, {"code": "A200", "pct": 40}], data_date="2026-01-23")
    svc.resource_add(pid, "Technician", "TECH", "labor", "h", 4, 500)
    svc.assign(pid, "I200", "TECH", 240)
    svc.add_activity(pid, "C100", "Concrete", wbs="3", duration=2, constraint_type="start_on_or_after", constraint_date="2026-05-04")
    svc.schedule(pid)
    ref = acts_of(svc, pid)
    xp = svc.export(pid, "mspdi", tmp_path / "s.xml")["path"]
    txt = open(xp, encoding="utf-8").read()
    assert 'xmlns="http://schemas.microsoft.com/project"' in txt and "<StatusDate>2026-01-23T08:00:00</StatusDate>" in txt
    r = svc.import_file(xp, name="RT-MSPDI")
    assert r["n_activities"] == 13 and r["n_logic"] == 14 and r["baseline"] and r["n_assignments"] == 1
    got = acts_of(svc, r["project_id"])
    for code, a in ref.items():
        for k in ("start", "finish", "duration", "total_float", "critical", "predecessors", "pct", "status", "calendar", "constraint"):
            assert got[code][k] == a[k], (code, k, got[code][k], a[k])
    assert svc._project(r["project_id"])["data_date"] == "2026-01-23"
    assert {c["name"]: c["week_mask"] for c in svc.list_calendars(r["project_id"])}["Site 6d"] == "1111110"
    assert svc.baseline_list(r["project_id"])[0]["finish"] == "2026-04-06"


def test_render_outputs(svc):
    pid = build_demo(svc, name="โรงงาน XYZ – HVAC")
    svc.schedule(pid)
    svc.baseline_save(pid)
    svc.update_progress(pid, [{"code": "A100", "actual_finish": "2026-01-14"}, {"code": "A200", "pct": 40}], data_date="2026-01-23")
    res = svc.gantt(pid, fmt="both", baseline="BL1", show_logic=True)
    assert os.path.getsize(res["png"]) > 20_000
    html = open(res["html"], encoding="utf-8").read()
    for needle in ('class="gantt"', "Data date 23-Jan-26", "Baseline variance", "S-curve", "Install chiller"):
        assert needle in html, needle
    x = svc.export(pid, "xlsx")["path"]
    assert os.path.getsize(x) > 5_000
    from openpyxl import load_workbook
    wb = load_workbook(x)
    assert wb["Activities"].max_row >= 13 and wb["Summary"]["B3"].value == "โรงงาน XYZ – HVAC"
    c = svc.export(pid, "csv")["path"]
    rows = list(csv.DictReader(open(c, encoding="utf-8")))
    assert len(rows) == 12 and rows[0]["id"] == "A100"


def test_export_pdf(svc, tmp_path):
    pid = build_demo(svc, name="โรงงาน XYZ – PDF")
    svc.schedule(pid)
    out = tmp_path / "report.pdf"
    res = svc.export(pid, "pdf", out, doc_no="PLAN-002", notes=["ข้อสมมติที่ 1", "Second line"])
    assert res["format"] == "pdf" and res["n_activities"] == 12 and res["n_pages"] >= 4 and res["draft"] is True
    raw = open(out, "rb").read()
    assert raw.startswith(b"%PDF") and raw.count(b"/Type /Page") >= res["n_pages"]
    assert re.search(rb"/MediaBox \[ 0 0 1190\.5\d* 841\.8\d* \]", raw)     # A3 landscape Gantt page
    assert svc.export(pid, "pdf", tmp_path / "final.pdf", draft=False)["draft"] is False


def test_scurve_and_evm(svc):
    from pmsched import scurve

    pid = build_demo(svc, name="S-Curve demo")
    svc.schedule(pid)
    # A100 = 5 wd Mon 05 - Fri 09 Jan 2026 · A200 = 10 wd 12 - 23 Jan · A300 = milestone Mon 26 Jan
    scurve.set_activity_cost(svc, pid, "A100", budget=1000)
    scurve.set_activity_cost(svc, pid, "A200", budget=3000)
    scurve.set_activity_cost(svc, pid, "A300", budget=500)
    assert svc.cost_summary(pid)["total"]["budget_cost"] == 4500            # visible through the normal cost model
    assert len(svc.resource_list(pid)) == 1                                  # one shared COST resource
    with pytest.raises(ValueError):
        scurve.set_activity_cost(svc, pid, "A100", budget=-5)

    d = scurve.scurve(svc, pid, baseline=None)                               # data date = plan start (1st working day of A100)
    assert d["bac"] == 4500 and d["pv"] == 200 and d["n_loaded"] == 3        # 1000 / 5 working days
    assert d["daily"][-1]["pv"] == 4500                                      # everything planned before the project finish
    jan = [m for m in d["monthly"] if m["month"] == "2026-01"][0]
    assert jan["pv_cum"] == 4500 and jan["pv_month"] == 4500

    svc.update_progress(pid, [{"code": "A100", "pct": 50}], data_date="2026-01-07")   # Wed: 3 of 5 working days of A100
    scurve.set_activity_cost(svc, pid, "A100", actual=400)
    d = scurve.scurve(svc, pid)
    assert d["pv"] == 600 and d["ev"] == 500 and d["ac"] == 400              # 1000 x 3/5 · 1000 x 50% · actual
    assert d["spi"] == round(500 / 600, 3) and d["cpi"] == 1.25 and d["eac"] == 3600 and d["vac"] == 900
    assert d["planned_pct"] == round(600 / 4500 * 100, 1) and d["earned_pct"] == round(500 / 4500 * 100, 1)

    svc.baseline_save(pid, "BL1")
    svc.update_activity(pid, "A200", duration=20)
    svc.schedule(pid)
    with_bl = scurve.scurve(svc, pid, baseline="BL1")                        # baseline keeps the original planned dates
    assert with_bl["finish"] == d["finish"] and with_bl["pv"] == 600
    cur = {i["code"]: i for i in scurve.items_for(svc, pid)}                 # current schedule: A200 now ends later
    base = {i["code"]: i for i in scurve.items_for(svc, pid, "BL1")}
    assert cur["A200"]["finish"] == "2026-02-06" and base["A200"]["finish"] == "2026-01-23"
    png = scurve.render_png(with_bl, svc.output_dir / "scurve.png")
    assert png.exists() and png.stat().st_size > 5000


def test_mcp_server():
    from pmsched import mcp_server
    mcp = mcp_server.build_server()

    async def run():
        tools = await mcp.list_tools()
        names = {t.name for t in tools}
        assert {"help", "project_create", "activity_add", "schedule", "activities", "gantt", "import_schedule"} <= names
        assert len(names) >= 30
        res = await mcp.call_tool("help", {"topic": "logic"})
        return names, res

    names, res = asyncio.run(run())
    text = res[0][0].text if isinstance(res, tuple) else res[0].text
    assert "Predecessor syntax" in text


def test_cli_smoke(tmp_path, capsys):
    from pmsched.cli import main
    db = tmp_path / "cli.db"
    assert main(["--db", str(db), "project", "create", "CLI Demo", "--plan-start", "2026-01-05"]) == 0
    pid = json.loads(capsys.readouterr().out)["id"]
    assert main(["--db", str(db), "act", "add", str(pid), "A1", "--name", "First", "--duration", "3"]) == 0
    capsys.readouterr()
    assert main(["--db", str(db), "act", "add", str(pid), "A2", "Second", "--duration", "2", "--preds", "A1FS"]) == 0
    added = json.loads(capsys.readouterr().out)
    assert added["links"] == [{"id": added["links"][0]["id"], "pred": "A1", "succ": "A2", "type": "FS", "lag": 0.0}]
    assert main(["--db", str(db), "schedule", str(pid)]) == 0
    log = json.loads(capsys.readouterr().out)
    assert log["finish"] == "2026-01-09"
    assert main(["--db", str(db), "--table", "act", "list", str(pid)]) == 0
    out = capsys.readouterr().out
    assert "A1" in out and "A2" in out
    assert main(["--db", str(db), "project", "show", "nope"]) == 1
    assert "not found" in capsys.readouterr().out
