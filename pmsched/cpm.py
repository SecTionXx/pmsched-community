"""CPM scheduling engine (calendar-aware, day-level).

Semantics (kept close to Primavera P6):
* Dates are whole days. Duration = working days on the activity calendar.
* Early dates come from a forward pass that starts at the data date (unstarted work
  cannot be scheduled before it). Completed work is fixed at its actual dates and
  in-progress work keeps its actual start (retained logic).
* Late dates come from a backward pass from the project horizon (= must-finish-by,
  or the latest early finish). Total float is counted in working days on the
  activity calendar; a violated constraint shows up as negative float.
* Lag is measured in working days on the predecessor's calendar, then rolled to a
  working day of the successor.
* Critical = longest path (driving relationships walked back from the project
  finish) by default, or total float <= threshold when configured.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from .calendar import WorkCalendar, iso, to_date

REL_TYPES = ("FS", "SS", "FF", "SF")
_REL_ALIASES = {
    "FINISH-TO-START": "FS", "START-TO-START": "SS", "FINISH-TO-FINISH": "FF", "START-TO-FINISH": "SF",
    "F-S": "FS", "S-S": "SS", "F-F": "FF", "S-F": "SF", "F2S": "FS", "S2S": "SS", "F2F": "FF", "S2F": "SF",
}

CONSTRAINT_TYPES = (
    "start_on_or_after",     # P6 "Start On or After"  (early start constraint)
    "finish_on_or_before",   # P6 "Finish On or Before" (late finish constraint)
    "start_on",              # zero float on start
    "finish_on",             # zero float on finish
    "start_on_or_before",    # P6 "Start On or Before"
    "finish_on_or_after",    # P6 "Finish On or After"
    "mandatory_start",
    "mandatory_finish",
    "as_late_as_possible",
)
_CONSTRAINT_ALIASES = {
    "START ON OR AFTER": "start_on_or_after", "SNET": "start_on_or_after",
    "START NO EARLIER THAN": "start_on_or_after", "EARLY START": "start_on_or_after",
    "FINISH ON OR BEFORE": "finish_on_or_before", "FNLT": "finish_on_or_before",
    "FINISH NO LATER THAN": "finish_on_or_before", "LATE FINISH": "finish_on_or_before",
    "START ON OR BEFORE": "start_on_or_before", "SNLT": "start_on_or_before", "START NO LATER THAN": "start_on_or_before",
    "FINISH ON OR AFTER": "finish_on_or_after", "FNET": "finish_on_or_after", "FINISH NO EARLIER THAN": "finish_on_or_after",
    "START ON": "start_on", "MSO": "start_on", "MUST START ON": "start_on",
    "FINISH ON": "finish_on", "MFO": "finish_on", "MUST FINISH ON": "finish_on",
    "MANDATORY START": "mandatory_start", "MANDATORY FINISH": "mandatory_finish",
    "AS LATE AS POSSIBLE": "as_late_as_possible", "ALAP": "as_late_as_possible",
    "LATE AS POSSIBLE": "as_late_as_possible",
}


class ScheduleError(ValueError):
    """Invalid schedule input (cycle, unknown reference, bad type)."""


def norm_rel_type(v) -> str:
    s = str(v or "FS").strip().upper().replace("_", "-").replace(" ", "-")
    s = _REL_ALIASES.get(s, s)
    if s not in REL_TYPES:
        raise ScheduleError(f"relationship type must be one of {REL_TYPES}, got {v!r}")
    return s


def norm_constraint(v):
    """Normalise a constraint name; None/''/'none'/'asap' -> None (no constraint)."""
    if v is None:
        return None
    s = str(v).strip().upper().replace("_", " ").replace("-", " ")
    s = " ".join(s.split())
    if s in ("", "NONE", "NULL", "ASAP", "AS SOON AS POSSIBLE", "NO CONSTRAINT"):
        return None
    key = _CONSTRAINT_ALIASES.get(s)
    if key:
        return key
    snake = s.lower().replace(" ", "_")
    if snake in CONSTRAINT_TYPES:
        return snake
    raise ScheduleError(f"unknown constraint {v!r}; use one of {', '.join(CONSTRAINT_TYPES)}")


def _ceil(x) -> int:
    return int(math.ceil(round(float(x), 6)))


@dataclass
class Act:
    """Scheduler input for one activity."""
    id: int
    code: str
    name: str = ""
    type: str = "task"              # task | start_milestone | finish_milestone | loe
    status: str = "not_started"     # not_started | in_progress | completed
    duration: float = 1.0           # original duration in working days
    remaining: float | None = None  # remaining duration (in_progress only)
    pct: float = 0.0
    actual_start: date | None = None
    actual_finish: date | None = None
    calendar: WorkCalendar = field(default_factory=WorkCalendar)
    constraint_type: str | None = None
    constraint_date: date | None = None

    @property
    def is_milestone(self) -> bool:
        return self.type in ("start_milestone", "finish_milestone") or not self.duration


@dataclass
class Rel:
    id: int
    pred_id: int
    succ_id: int
    rel_type: str = "FS"
    lag: float = 0.0


@dataclass
class ActResult:
    id: int
    early_start: date
    early_finish: date
    late_start: date
    late_finish: date
    total_float: float
    free_float: float
    critical: bool
    driving: list
    remaining: float
    violations: list

    def to_dict(self, code: str | None = None) -> dict:
        d = {
            "early_start": iso(self.early_start), "early_finish": iso(self.early_finish),
            "late_start": iso(self.late_start), "late_finish": iso(self.late_finish),
            "total_float": self.total_float, "free_float": self.free_float,
            "critical": self.critical, "remaining": self.remaining,
        }
        if code is not None:
            d["code"] = code
        if self.violations:
            d["violations"] = self.violations
        return d


@dataclass
class Schedule:
    results: dict
    order: list
    log: dict

    def __getitem__(self, activity_id) -> ActResult:
        return self.results[activity_id]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _remaining(a: Act) -> float:
    if a.status == "completed" or a.is_milestone:
        return 0.0
    if a.status == "in_progress":
        r = a.remaining if a.remaining is not None else a.duration * (1.0 - a.pct / 100.0)
        return max(0.0, float(r))
    return max(0.0, float(a.duration))


def _finish(cal: WorkCalendar, es: date, rem: float) -> date:
    """Finish date for an activity starting es with rem working days remaining."""
    if rem <= 0:
        return es
    return cal.add_workdays(es, _ceil(rem) - 1)


def _slack(cal: WorkCalendar, a: date, b: date) -> float:
    """Signed working days from a to b (+n: b is n working days after a)."""
    if a == b:
        return 0.0
    if a < b:
        return float(cal.workdays_between(a, b) - 1)
    return -float(cal.workdays_between(b, a) - 1)


def _find_cycle(by_id, rels) -> list | None:
    """Iterative DFS over the remaining nodes; returns one concrete loop [a, b, ..., a] or None."""
    succ = defaultdict(list)
    for r in rels:
        if r.pred_id in by_id and r.succ_id in by_id:
            succ[r.pred_id].append(r.succ_id)
    color = {i: 0 for i in by_id}          # 0 white, 1 gray (on stack), 2 black
    parent = {}
    for start in by_id:
        if color[start]:
            continue
        color[start] = 1
        stack = [(start, iter(succ[start]))]
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                color[node] = 2
                stack.pop()
                continue
            if color[nxt] == 0:
                color[nxt] = 1
                parent[nxt] = node
                stack.append((nxt, iter(succ[nxt])))
            elif color[nxt] == 1:
                path = [nxt, node]
                while path[-1] != nxt:
                    path.append(parent[path[-1]])
                return list(reversed(path))
    return None


def _topo_order(by_id: dict, rels: list) -> list:
    succ = defaultdict(list)
    indeg = {i: 0 for i in by_id}
    for r in rels:
        succ[r.pred_id].append(r.succ_id)
        indeg[r.succ_id] += 1
    queue = [i for i in by_id if indeg[i] == 0]
    order = []
    while queue:
        n = queue.pop(0)
        order.append(n)
        for s in succ[n]:
            indeg[s] -= 1
            if indeg[s] == 0:
                queue.append(s)
    if len(order) != len(by_id):
        remaining = {i for i in by_id if i not in set(order)}
        loop = _find_cycle(remaining, rels)
        names = " -> ".join(by_id[i].code for i in loop) if loop else ", ".join(by_id[i].code for i in remaining)
        raise ScheduleError(f"logic loop (circular relationship): {names}")
    return order


def _fwd_bound(r: Rel, p: Act, pf, s: Act, rem_s: float) -> date:
    """Earliest start the relationship r allows on the successor s (a working day of s)."""
    pc, sc = p.calendar, s.calendar
    if r.rel_type == "FS":
        return sc.roll_forward(pc.add_workdays(pc.next_workday(pf.early_finish), r.lag))
    if r.rel_type == "SS":
        return sc.roll_forward(pc.add_workdays(pf.early_start, r.lag))
    anchor = pf.early_finish if r.rel_type == "FF" else pf.early_start
    ef_min = sc.roll_forward(pc.add_workdays(anchor, r.lag))
    k = _ceil(rem_s) - 1
    return sc.add_workdays(ef_min, -k) if k > 0 else ef_min


def _bwd_bound(r: Rel, p: Act, sb, rem_p: float) -> date:
    """Latest finish the relationship r allows on the predecessor p, from the
    successor's LATE dates (backward pass). Result is a working day of p.
    The successor date is first rolled BACK onto p's calendar (it is an upper bound)."""
    pc = p.calendar
    if r.rel_type == "FS":
        base = pc.roll_back(sb.late_start)
        return pc.roll_back(pc.add_workdays(base, -r.lag) - timedelta(days=1))
    k = _ceil(rem_p) - 1
    if r.rel_type == "SS":
        ls_max = pc.add_workdays(pc.roll_back(sb.late_start), -r.lag)
    elif r.rel_type == "FF":
        return pc.add_workdays(pc.roll_back(sb.late_finish), -r.lag)
    else:  # SF: successor finish >= predecessor start + lag
        ls_max = pc.add_workdays(pc.roll_back(sb.late_finish), -r.lag)
    return pc.add_workdays(ls_max, k) if k > 0 else ls_max


def _ff_bound(r: Rel, pf, sf) -> tuple:
    """Free float: how far the predecessor may slip before this successor's EARLY dates move.
    pf/sf are the forward-pass results of predecessor/successor; the predecessor's calendar is used via r's owner (passed as pc by caller).
    Returns (anchor_on_p, bound_on_p); the slack between them is the free float."""
    if r.rel_type == "FS":
        return pf.early_finish, sf.early_start
    if r.rel_type == "SS":
        return pf.early_start, sf.early_start
    if r.rel_type == "FF":
        return pf.early_finish, sf.early_finish
    return pf.early_start, sf.early_finish


# ---------------------------------------------------------------------------
# main entry
# ---------------------------------------------------------------------------
def run_schedule(acts: list, rels: list, data_date, floor_start=None, must_finish_by=None,
                 critical_method: str = "longest_path", project_calendar: WorkCalendar | None = None,
                 float_threshold: float = 0.0) -> Schedule:
    """Schedule the network. Returns a Schedule with per-activity results and a log."""
    if not acts:
        raise ScheduleError("no activities to schedule")
    dd = to_date(data_date)
    floor = to_date(floor_start) if floor_start else dd
    by_id = {a.id: a for a in acts}
    if len(by_id) != len(acts):
        raise ScheduleError("duplicate activity ids")
    for a in acts:
        a.constraint_type = norm_constraint(a.constraint_type)  # validates unknown names
        if a.constraint_type not in (None, "as_late_as_possible") and not a.constraint_date:
            raise ScheduleError(f"activity {a.code}: constraint {a.constraint_type} needs a constraint date")
    norm_rels = []
    seen = set()
    for r in rels:
        if r.pred_id not in by_id or r.succ_id not in by_id:
            raise ScheduleError("relationship references an unknown activity")
        if r.pred_id == r.succ_id:
            raise ScheduleError(f"activity {by_id[r.pred_id].code} cannot be its own predecessor")
        key = (r.pred_id, r.succ_id, norm_rel_type(r.rel_type))
        if key in seen:
            continue
        seen.add(key)
        norm_rels.append(Rel(r.id, r.pred_id, r.succ_id, key[2], float(r.lag or 0.0)))

    order = _topo_order(by_id, norm_rels)
    preds = defaultdict(list)
    succs = defaultdict(list)
    for r in norm_rels:
        preds[r.succ_id].append(r)
        succs[r.pred_id].append(r)

    fwd, bwd = {}, {}
    pinned: dict = {}
    for _ in range(4):  # "as late as possible" needs a second pass to push successors
        fwd = _forward(by_id, order, preds, dd, floor, pinned)
        horizon = to_date(must_finish_by) if must_finish_by else max(f.early_finish for f in fwd.values())
        bwd = _backward(by_id, order, succs, fwd, horizon)
        alaps = [a.id for a in acts if a.constraint_type == "as_late_as_possible" and a.status != "completed"
                 and not (a.status == "in_progress" and a.actual_start)]
        new_pinned = {i: bwd[i].late_start for i in alaps}
        if new_pinned == pinned:
            break
        pinned = new_pinned

    results, critical = {}, set()
    if critical_method == "total_float":
        critical = {i for i, b in bwd.items()
                    if b.total_float <= float_threshold and by_id[i].type != "loe" and by_id[i].status != "completed"}
    else:
        finishers = [a.id for a in acts if not succs[a.id]]
        if finishers:
            max_ef = max(fwd[i].early_finish for i in finishers)
            stack = [i for i in finishers if fwd[i].early_finish == max_ef]
            while stack:
                i = stack.pop()
                if i in critical:
                    continue
                critical.add(i)
                for src in fwd[i].driving:
                    if isinstance(src, str) and src.startswith("rel:"):
                        rel = next(r for r in norm_rels if r.id == int(src[4:]))
                        stack.append(rel.pred_id)
        critical = {i for i in critical if by_id[i].type != "loe"}

    for a in acts:
        f, b = fwd[a.id], bwd[a.id]
        results[a.id] = ActResult(
            id=a.id, early_start=f.early_start, early_finish=f.early_finish,
            late_start=b.late_start, late_finish=b.late_finish,
            total_float=b.total_float, free_float=b.free_float,
            critical=a.id in critical, driving=list(f.driving),
            remaining=f.remaining, violations=list(f.violations),
        )

    # ---- log ---------------------------------------------------------------
    cal = project_calendar or WorkCalendar()
    start = min(f.early_start for f in fwd.values())
    finish = max(f.early_finish for f in fwd.values())
    mfb = to_date(must_finish_by) if must_finish_by else None
    violations = []
    for a in acts:
        for v in results[a.id].violations:
            violations.append({"code": a.code, "message": v})
    neg = sorted((a for a in acts if results[a.id].total_float < 0), key=lambda a: results[a.id].total_float)
    log = {
        "data_date": iso(dd),
        "start": iso(start),
        "finish": iso(finish),
        "duration_workdays": cal.workdays_between(start, finish) if start <= finish else 0,
        "duration_calendar_days": (finish - start).days + 1,
        "must_finish_by": iso(mfb),
        "finish_vs_must_finish_by": (cal.workdays_between(mfb, finish) - 1) if mfb and finish > mfb
        else (-cal.workdays_between(finish, mfb) + 1) if mfb and finish < mfb else 0,
        "counts": {
            "total": len(acts),
            "not_started": sum(1 for a in acts if a.status == "not_started"),
            "in_progress": sum(1 for a in acts if a.status == "in_progress"),
            "completed": sum(1 for a in acts if a.status == "completed"),
            "milestones": sum(1 for a in acts if by_id[a.id].is_milestone),
        },
        "critical": len(critical),
        "critical_method": critical_method,
        "critical_activities": [a.code for a in acts if a.id in critical],
        "negative_float": [{"code": a.code, "total_float": results[a.id].total_float} for a in neg],
        "constraint_violations": violations,
        "out_of_sequence": [a.code for a in acts if results[a.id].violations and a.status == "in_progress"],
        "open_ends": {
            "no_predecessor": [a.code for a in acts if not preds[a.id] and a.status != "completed"],
            "no_successor": [a.code for a in acts if not succs[a.id] and a.status != "completed"],
        },
    }
    return Schedule(results=results, order=order, log=log)


# ---------------------------------------------------------------------------
# passes
# ---------------------------------------------------------------------------
class _F:
    __slots__ = ("early_start", "early_finish", "remaining", "driving", "violations")

    def __init__(self, es, ef, rem, driving, violations):
        self.early_start, self.early_finish, self.remaining = es, ef, rem
        self.driving, self.violations = driving, violations


class _B:
    __slots__ = ("late_start", "late_finish", "total_float", "free_float")

    def __init__(self, ls, lf, tf, ff):
        self.late_start, self.late_finish, self.total_float, self.free_float = ls, lf, tf, ff


def _start_for_finish(cal: WorkCalendar, target: date, rem: float) -> date:
    ef = cal.roll_back(target)
    return ef if rem <= 0 else cal.add_workdays(ef, -(_ceil(rem) - 1))


def _forward(by_id, order, preds, dd, floor, pinned) -> dict:
    fwd = {}
    for aid in order:
        a = by_id[aid]
        cal = a.calendar
        rem = _remaining(a)
        ct, cd = a.constraint_type, a.constraint_date
        if a.status == "completed":
            es = a.actual_start or cal.roll_forward(floor)
            ef = a.actual_finish or es
            fwd[aid] = _F(es, ef, 0.0, ["actual"], [])
            continue
        if a.status == "in_progress" and a.actual_start:
            es = a.actual_start
            # like P6: the remaining duration is laid out from the data date, never in the past
            anchor = max(es, cal.roll_forward(max(dd, floor)))
            ef = _finish(cal, anchor, rem)
            viol = []
            for r in preds[aid]:
                b = _fwd_bound(r, by_id[r.pred_id], fwd[r.pred_id], a, rem)
                if b > es:
                    viol.append(f"out-of-sequence: logic allows start {iso(b)} but actual start is {iso(es)}")
            fwd[aid] = _F(es, ef, rem, ["actual_start"], viol)
            continue
        floor_d = cal.roll_forward(max(dd, floor))
        cands = [(floor_d, "data_date")]
        hard = None   # mandatory constraints are hard dates: they override logic (P6 behaviour)
        if ct in ("start_on", "start_on_or_after") and cd:
            cands.append((cal.roll_forward(cd), "constraint"))
        elif ct == "mandatory_start" and cd:
            hard = cal.roll_forward(cd)
        if ct in ("finish_on", "finish_on_or_after") and cd:
            cands.append((_start_for_finish(cal, cd, rem), "constraint"))
        elif ct == "mandatory_finish" and cd:
            hard = _start_for_finish(cal, cd, rem)
        for r in preds[aid]:
            cands.append((_fwd_bound(r, by_id[r.pred_id], fwd[r.pred_id], a, rem), f"rel:{r.id}"))
        if aid in pinned:   # as-late-as-possible: late start, but never before the data date
            cands.append((cal.roll_forward(max(pinned[aid], dd, floor)), "as_late_as_possible"))
        if hard is not None:
            best, driving = hard, ["constraint"]
        else:
            best = max(d for d, _ in cands)
            driving = [s for d, s in cands if d == best]
        ef = _finish(cal, best, rem)
        viol = []
        if ct in ("start_on", "start_on_or_before", "mandatory_start") and cd and best > cal.roll_forward(cd):
            viol.append(f"starts {iso(best)}, after {ct.replace('_', ' ')} {iso(to_date(cd))}")
        if ct in ("finish_on", "mandatory_finish") and cd and ef != cal.roll_back(cd):
            viol.append(f"finishes {iso(ef)}, not on {ct.replace('_', ' ')} {iso(to_date(cd))}")
        if ct == "finish_on_or_before" and cd and ef > cal.roll_back(cd):
            viol.append(f"finishes {iso(ef)}, after finish on or before {iso(to_date(cd))}")
        if ct == "finish_on_or_after" and cd and ef < cal.roll_back(cd):
            viol.append(f"finishes {iso(ef)}, before finish on or after {iso(to_date(cd))}")
        if hard is not None:
            logic_best = max((d for d, s in cands if s.startswith("rel:")), default=None)
            if logic_best is not None and hard < logic_best:
                viol.append(f"mandatory constraint {iso(hard)} overrides logic (predecessors allow {iso(logic_best)})")
        fwd[aid] = _F(best, ef, rem, driving, viol)
    return fwd


def _backward(by_id, order, succs, fwd, horizon) -> dict:
    bwd = {}
    for aid in reversed(order):
        a = by_id[aid]
        cal = a.calendar
        f = fwd[aid]
        rem = f.remaining
        if a.status == "completed":
            bwd[aid] = _B(f.early_start, f.early_finish, 0.0, 0.0)
            continue
        lf = cal.roll_back(horizon)
        ct, cd = a.constraint_type, a.constraint_date
        if ct in ("finish_on", "finish_on_or_before", "mandatory_finish") and cd:
            lf = min(lf, cal.roll_back(cd))
        if ct in ("start_on", "mandatory_start", "start_on_or_before") and cd:
            lf = min(lf, _finish(cal, cal.roll_forward(cd), rem))
        ff_bound = None
        for r in succs[aid]:
            ub = _bwd_bound(r, a, bwd[r.succ_id], rem)          # total float: successor late dates
            lf = min(lf, ub)
            anchor, other = _ff_bound(r, f, fwd[r.succ_id])   # free float: successor early dates
            other = cal.add_workdays(other, -r.lag) if r.lag else other
            if r.rel_type == "FS":
                other = cal.roll_back(other - timedelta(days=1))
            ff_bound = _slack(cal, anchor, other) if ff_bound is None else min(ff_bound, _slack(cal, anchor, other))
        lf = cal.roll_back(lf)
        ls = lf if rem <= 0 else cal.add_workdays(lf, -(_ceil(rem) - 1))
        tf = _slack(cal, f.early_finish, lf)
        ff = tf if ff_bound is None else min(tf, ff_bound)
        bwd[aid] = _B(ls, lf, tf, ff)
    return bwd
