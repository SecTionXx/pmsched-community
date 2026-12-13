"""S-Curve and Earned Value maths on top of a cost-loaded schedule.

Pure logic (`build_curve`) plus a collector that reads one project through `service.Service`.
An activity's money lives in the existing resource model: budget_units x rate of its assignments. The web UI writes a
per-activity THB value as an assignment on the auto-created non-labour resource `COST` (rate 1 THB), so cost loaded from
the UI, from the MCP tools and from an XLSX import all end in the same tables.

Rules (day level, like the rest of pmsched):
    PV(d) = sum(budget_i * frac_i(d)), frac_i(d) = working days of activity i from its start to d
            divided by its working days from start to finish (0 before, 1 after; milestone = 1 on its date)
    EV(data date) = sum(budget_i * pct_i / 100)          AC(data date) = sum(actual_i)
    SPI = EV / PV, CPI = EV / AC, EAC = BAC / CPI, VAC = BAC - EAC
Planned dates come from the selected baseline when there is one, otherwise from the current schedule.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from .calendar import to_date

COST_CODE = "COST"
COST_NAME = "Cost (THB)"
TH_MONTHS = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]


# ------------------------------------------------------------------ pure logic
def build_curve(items: list, data_date) -> dict:
    """items: [{code, start, finish, budget, actual, pct, cal}] with ISO dates (or None when unscheduled) and a WorkCalendar."""
    dd = to_date(data_date)
    sched = [i for i in items if i.get("start") and i.get("finish")]
    sched_ids = {id(i) for i in sched}
    bac = sum(float(i.get("budget") or 0) for i in items)
    ev = sum(float(i.get("budget") or 0) * float(i.get("pct") or 0) / 100.0 for i in items)
    ac = sum(float(i.get("actual") or 0) for i in items)
    out = {"data_date": dd.isoformat(), "bac": round(bac, 2), "ev": round(ev, 2), "ac": round(ac, 2),
           "n_loaded": sum(1 for i in items if float(i.get("budget") or 0)),
           "unscheduled_budget": round(sum(float(i.get("budget") or 0) for i in items if id(i) not in sched_ids), 2),
           "start": None, "finish": None, "pv": 0.0, "spi": None, "cpi": None, "eac": None, "vac": None,
           "planned_pct": None, "earned_pct": None, "daily": [], "monthly": []}
    if not sched:
        return out
    x0 = min(to_date(i["start"]) for i in sched)
    x1 = max(to_date(i["finish"]) for i in sched)
    n = (x1 - x0).days + 1
    inc = [0.0] * n
    for i in sched:
        b = float(i.get("budget") or 0)
        if not b:
            continue
        s, f = to_date(i["start"]), to_date(i["finish"])
        cal = i["cal"]
        days = [s + timedelta(days=k) for k in range((f - s).days + 1)]
        wd = [d for d in days if cal.is_workday(d)] or [s]
        for d in wd:
            inc[(d - x0).days] += b / len(wd)
    cum, pv_at = 0.0, 0.0
    daily = []
    for k in range(n):
        d = x0 + timedelta(days=k)
        cum += inc[k]
        if d <= dd:
            pv_at = cum
        daily.append({"date": d.isoformat(), "pv": round(cum, 2)})
    if dd > x1:
        pv_at = cum
    pv = round(pv_at, 2)
    out.update({"start": x0.isoformat(), "finish": x1.isoformat(), "pv": pv, "daily": daily})
    out["spi"] = round(ev / pv, 3) if pv > 0 else None
    out["cpi"] = round(ev / ac, 3) if ac > 0 else None
    out["eac"] = round(bac / out["cpi"], 2) if out["cpi"] else None
    out["vac"] = round(bac - out["eac"], 2) if out["eac"] is not None else None
    out["planned_pct"] = round(pv / bac * 100, 1) if bac else None
    out["earned_pct"] = round(ev / bac * 100, 1) if bac else None
    # monthly table: PV at each month end, EV/AC on the data-date month
    by_month = defaultdict(float)
    for row in daily:
        by_month[row["date"][:7]] = round(row["pv"], 2)          # last day of the month wins = month-end cumulative
    prev, m = 0.0, date(x0.year, x0.month, 1)
    while m <= x1:
        key = m.isoformat()[:7]
        cum_m = by_month.get(key, prev)
        y, mo = m.year, m.month
        out["monthly"].append({"month": key, "label": f"{TH_MONTHS[mo - 1]} {y + 543}",
                               "pv_month": round(cum_m - prev, 2), "pv_cum": cum_m,
                               "is_data_date": key == dd.isoformat()[:7],
                               "ev": round(ev, 2) if key == dd.isoformat()[:7] else None,
                               "ac": round(ac, 2) if key == dd.isoformat()[:7] else None})
        prev, m = cum_m, date(y + (mo == 12), mo % 12 + 1, 1)
    return out


# ------------------------------------------------------------------ through a Service
def cost_items(svc, project) -> dict:
    """activity row id -> {budget, actual} in money (all resources of the activity)."""
    pid = svc._project(project)["id"]
    out = defaultdict(lambda: {"budget": 0.0, "actual": 0.0})
    for x in svc._all("SELECT x.activity_id, r.rate, x.budget_units, x.actual_units FROM assignments x "
                      "JOIN resources r ON r.id=x.resource_id JOIN activities a ON a.id=x.activity_id WHERE a.project_id=?", (pid,)):
        g = out[x["activity_id"]]
        g["budget"] += float(x["budget_units"] or 0) * float(x["rate"] or 0)
        g["actual"] += float(x["actual_units"] or 0) * float(x["rate"] or 0)
    return {k: {a: round(b, 2) for a, b in v.items()} for k, v in out.items()}


def set_activity_cost(svc, project, code, budget=None, actual=None) -> dict:
    """Write an activity's THB value (budget and/or actual). 0 clears the budget; negative values are rejected."""
    pid = svc._project(project)["id"]
    vals = {"budget": budget, "actual": actual}
    for k, v in vals.items():
        if v is not None and (isinstance(v, bool) or float(v) < 0):
            raise ValueError(f"{k} must be a number >= 0")
    r = svc._one("SELECT id FROM resources WHERE project_id=? AND code=? COLLATE NOCASE", (pid, COST_CODE))
    if not r:
        r = svc.resource_add(pid, COST_NAME, code=COST_CODE, rtype="nonlabor", unit="THB", rate=1)
    b = float(budget) if budget is not None else None
    if b is not None and b == 0 and actual is None:
        svc.unassign(pid, code, COST_CODE)
        return {"activity": code, "budget": 0.0, "actual": cost_items(svc, pid).get(svc._activity_row(pid, code)["id"], {"actual": 0.0})["actual"]}
    a = svc._activity_row(pid, code)
    if actual is not None and budget is None:                                # keep the budget when only the actual is written
        budget = cost_items(svc, pid).get(a["id"], {"budget": 0.0})["budget"]
    res = svc.assign(pid, code, COST_CODE, float(budget or 0.0), actual)
    return {"activity": code, "budget": float(res["budget_units"]), "actual": float(res["actual_units"])}


def items_for(svc, project, baseline=None) -> list:
    pid = svc._project(project)["id"]
    bl = svc._baseline_map(pid, baseline) if baseline else {}
    costs = cost_items(svc, pid)
    pc = svc._project(pid)
    cal_cache = {}

    def cal_of(cid):
        if cid not in cal_cache:
            cal_cache[cid] = svc._calendar_obj(cid or pc["default_calendar_id"])
        return cal_cache[cid]

    items = []
    for a in svc._all("SELECT * FROM activities WHERE project_id=? ORDER BY sort_order, code", (pid,)):
        b = bl.get(a["id"]) if bl else None
        s = b["planned_start"] if b else a["early_start"]
        f = b["planned_finish"] if b else a["early_finish"]
        c = costs.get(a["id"], {"budget": 0.0, "actual": 0.0})
        items.append({"code": a["code"], "name": a["name"], "wbs_id": a["wbs_id"], "start": s, "finish": f,
                      "budget": c["budget"], "actual": c["actual"], "pct": float(a["pct_complete"] or 0), "cal": cal_of(a["calendar_id"])})
    return items


def scurve(svc, project, baseline=None) -> dict:
    p = svc._project(project)
    data = build_curve(items_for(svc, p["id"], baseline), p["data_date"] or p["plan_start"])
    data.update({"project": p["name"], "project_id": p["id"], "baseline": baseline or None})
    return data


# ------------------------------------------------------------------ output
def render_png(data: dict, path) -> Path:
    """PNG of the S-Curve (project colours) for chat / reports."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    from .gantt import _setup_fonts
    from .textutil import fmt_be

    _setup_fonts()
    fig, ax = plt.subplots(figsize=(11, 5.2), dpi=160)
    fig.patch.set_facecolor("white")
    daily = data["daily"]
    xs = [to_date(r["date"]) for r in daily]
    ys = [r["pv"] for r in daily]
    ax.fill_between(xs, ys, color="#DBEFF6", alpha=0.8)
    ax.plot(xs, ys, color="#153451", lw=2.4, label="Planned Value (PV) — แผน")
    dd = to_date(data["data_date"])
    if data["pv"] is not None and xs and xs[0] <= dd <= xs[-1]:
        ax.plot([dd], [data["pv"]], "o", color="#153451", ms=7)
        ax.axvline(dd, color="#00B050", ls="--", lw=1.2)
        ax.annotate(f"Data date {fmt_be(dd)}", (dd, max(ys) * 0.97 if ys else 0), xytext=(6, 0), textcoords="offset points",
                    fontsize=9, color="#008000", fontweight="bold")
    if data["ev"]:
        ax.plot([dd], [data["ev"]], "s", color="#126D74", ms=8, label="Earned Value (EV) — ผลงานจริง")
    if data["ac"]:
        ax.plot([dd], [data["ac"]], "^", color="#6E7B8B", ms=8, label="Actual Cost (AC) — ต้นทุนจริง")
    ax.set_title(f"S-Curve — {data.get('project', '')}", loc="left", fontsize=13, color="#153451", fontweight="bold")
    k = data
    sub = (f"Planned {k['planned_pct']}%  ·  Earned {k['earned_pct']}%  ·  SPI {k['spi'] if k['spi'] is not None else '–'}  ·  "
           f"CPI {k['cpi'] if k['cpi'] is not None else '–'}  ·  Budget {k['bac']:,.0f} THB")
    ax.text(0, 1.015, sub, transform=ax.transAxes, fontsize=9.5, color="#476174", va="bottom")
    ax.xaxis.set_major_locator(mdates.MonthLocator())
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.grid(axis="y", color="#DCE6EB")
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.spines["left"].set_color("#989AA5")
    ax.spines["bottom"].set_color("#989AA5")
    ax.tick_params(colors="#476174", labelsize=9)
    if data["ev"] or data["ac"]:
        ax.legend(loc="upper left", fontsize=9, frameon=False)
    fig.tight_layout()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return path
