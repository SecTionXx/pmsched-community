"""Business operations on top of SQLite.

Covers projects, calendars, WBS, activities, logic, scheduling, progress updates,
baselines, resources/costs, table import and the glue to the renderers/exporters.
The CLI and the MCP server are thin wrappers over this class.
"""
from __future__ import annotations

import csv
import json
import logging
import os
import re
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from .calendar import WorkCalendar, iso, opt_date, parse_week_mask, to_date, week_mask_label
from .cpm import REL_TYPES, Act, Rel, norm_constraint, norm_rel_type, run_schedule
from .store import connect

log = logging.getLogger("pmsched")

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = Path(os.environ.get("PMSCHED_COMMUNITY_DB") or (ROOT / "data" / "pmsched.db"))
DEFAULT_OUTPUT = Path(os.environ.get("PMSCHED_COMMUNITY_OUTPUT") or (ROOT / "output"))

PROJECT_STATUSES = ("planned", "active", "completed", "on_hold")
ACTIVITY_TYPES = ("task", "start_milestone", "finish_milestone", "loe")
CRITICAL_METHODS = ("longest_path", "total_float")
EXPORT_FORMATS = ("xlsx", "csv", "json", "mspdi", "pdf")


class PMError(ValueError):
    """User-facing error: bad reference, invalid value, ..."""


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(s)).strip("-").lower() or "project"


def _jsonable(v):
    if isinstance(v, (date, datetime)):
        return v.isoformat()[:10]
    if isinstance(v, (list, dict, tuple)):
        return json.dumps(v)
    return v


def _nat_key(s):
    """Natural sort key so WBS 1.2 sorts before 1.10."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(s))]


_TYPE_ALIASES = {
    "task": "task", "tt": "task", "task dependent": "task", "": "task", "none": "task",
    "start_milestone": "start_milestone", "start milestone": "start_milestone", "start": "start_milestone", "sm": "start_milestone",
    "finish_milestone": "finish_milestone", "finish milestone": "finish_milestone", "milestone": "finish_milestone",
    "ms": "finish_milestone", "fm": "finish_milestone", "finish": "finish_milestone",
    "loe": "loe", "level of effort": "loe", "level_of_effort": "loe",
}
_STATUS_ALIASES = {
    "not_started": "not_started", "not started": "not_started", "notstarted": "not_started", "ns": "not_started", "planned": "not_started",
    "in_progress": "in_progress", "in progress": "in_progress", "started": "in_progress", "ip": "in_progress", "ongoing": "in_progress",
    "completed": "completed", "complete": "completed", "done": "completed", "finished": "completed", "c": "completed",
}


def norm_activity_type(v) -> str:
    s = " ".join(str(v or "task").strip().lower().replace("_", " ").split())
    t = _TYPE_ALIASES.get(s)
    if not t:
        raise PMError(f"activity type must be one of {ACTIVITY_TYPES}, got {v!r}")
    return t


def norm_status(v) -> str:
    s = " ".join(str(v or "").strip().lower().replace("_", " ").split())
    t = _STATUS_ALIASES.get(s)
    if not t:
        raise PMError(f"status must be one of {tuple(_STATUS_ALIASES[k] for k in ('not_started', 'in_progress', 'completed'))}, got {v!r}")
    return t


def _date_list(v) -> list:
    """Parse a list of dates from a list or a comma/semicolon/newline separated string; ranges A..B expand."""
    if v is None:
        return []
    items = v if isinstance(v, (list, tuple)) else re.split(r"[,;\n]+", str(v))
    out = []
    for item in items:
        item = str(item).strip()
        if not item:
            continue
        if ".." in item:
            a, b = (to_date(x) for x in item.split("..", 1))
            d = a
            while d <= b:
                out.append(d)
                d += timedelta(days=1)
        else:
            out.append(to_date(item))
    return out


class Service:
    """All operations. One instance per process (CLI command / MCP server)."""

    def __init__(self, db_path=None, output_dir=None):
        self.db_path = Path(db_path or DEFAULT_DB)
        self.output_dir = Path(output_dir or DEFAULT_OUTPUT)
        self.conn = connect(self.db_path)
        self._cal_cache: dict = {}

    def close(self):
        self.conn.close()

    # ------------------------------------------------------------------ db helpers
    def _one(self, sql, params=()):
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def _all(self, sql, params=()):
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def _run(self, sql, params=()):
        cur = self.conn.execute(sql, params)
        self.conn.commit()
        return cur

    def _insert(self, table: str, data: dict) -> int:
        cols = ", ".join(data)
        qs = ", ".join("?" for _ in data)
        cur = self.conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({qs})", tuple(_jsonable(v) for v in data.values()))
        self.conn.commit()
        return cur.lastrowid

    def _update(self, table: str, row_id: int, data: dict):
        if not data:
            return
        sets = ", ".join(f"{k}=?" for k in data)
        self.conn.execute(f"UPDATE {table} SET {sets} WHERE id=?", tuple(_jsonable(v) for v in data.values()) + (row_id,))
        self.conn.commit()

    # ------------------------------------------------------------------ projects
    def create_project(self, name, plan_start=None, description="", must_finish_by=None,
                       critical_method="longest_path", status="planned") -> dict:
        name = str(name or "").strip()
        if not name:
            raise PMError("project name is required")
        if self._one("SELECT id FROM projects WHERE name=? COLLATE NOCASE", (name,)):
            raise PMError(f"project {name!r} already exists")
        ps = to_date(plan_start) if plan_start else date.today()
        if critical_method not in CRITICAL_METHODS:
            raise PMError(f"critical_method must be one of {CRITICAL_METHODS}")
        if status not in PROJECT_STATUSES:
            raise PMError(f"status must be one of {PROJECT_STATUSES}")
        ts = _now()
        pid = self._insert("projects", {
            "name": name, "description": description or "", "plan_start": ps,
            "must_finish_by": opt_date(must_finish_by), "data_date": ps, "status": status,
            "critical_method": critical_method, "created_at": ts, "updated_at": ts,
        })
        std_id = self._insert("calendars", {"project_id": pid, "name": "Standard", "week_mask": "1111100", "holidays": "[]", "exception_workdays": "[]"})
        self._insert("calendars", {"project_id": pid, "name": "6-Day", "week_mask": "1111110", "holidays": "[]", "exception_workdays": "[]"})
        self._update("projects", pid, {"default_calendar_id": std_id})
        return self.get_project(pid, include_wbs=False)

    def _project(self, ref) -> dict:
        if isinstance(ref, dict):
            return ref
        row = None
        if isinstance(ref, int):
            row = self._one("SELECT * FROM projects WHERE id=?", (ref,))
        elif isinstance(ref, str) and ref.strip():
            row = self._one("SELECT * FROM projects WHERE name=? COLLATE NOCASE", (ref.strip(),))
            if row is None and ref.strip().isdigit():
                row = self._one("SELECT * FROM projects WHERE id=?", (int(ref),))
        if row is None:
            raise PMError(f"project {ref!r} not found")
        return row

    def list_projects(self) -> list:
        return [self._project_summary(p) for p in self._all("SELECT * FROM projects ORDER BY name COLLATE NOCASE")]

    def _pct(self, rows) -> float:
        tw = tp = 0.0
        for r in rows:
            w = r.get("weight") if r.get("weight") is not None else (r.get("duration") or 0)
            w = float(w or 0)
            if w <= 0:
                continue
            tw += w
            tp += w * float(r.get("pct_complete") or 0)
        if tw <= 0:
            vals = [float(r.get("pct_complete") or 0) for r in rows]
            return round(sum(vals) / len(vals), 1) if vals else 0.0
        return round(tp / tw, 1)

    def _project_summary(self, p) -> dict:
        pid = p["id"]
        agg = self._one(
            "SELECT COUNT(*) n, COALESCE(SUM(status='completed'),0) done, COALESCE(SUM(status='in_progress'),0) prog, "
            "COALESCE(SUM(is_critical),0) crit, MIN(early_start) s, MAX(early_finish) f, MAX(scheduled_at) sched, "
            "COALESCE(SUM(total_float<0),0) neg FROM activities WHERE project_id=?", (pid,))
        rows = self._all("SELECT duration, weight, pct_complete FROM activities WHERE project_id=?", (pid,))
        cal = self._calendar_obj(p["default_calendar_id"]) if p["default_calendar_id"] else WorkCalendar()
        s, f = opt_date(agg["s"]), opt_date(agg["f"])
        return {
            "id": pid, "name": p["name"], "description": p["description"], "status": p["status"],
            "plan_start": p["plan_start"], "data_date": p["data_date"], "must_finish_by": p["must_finish_by"],
            "critical_method": p["critical_method"],
            "n_activities": agg["n"], "n_completed": agg["done"], "n_in_progress": agg["prog"],
            "n_critical": agg["crit"], "n_negative_float": agg["neg"],
            "start": iso(s), "finish": iso(f),
            "duration_workdays": (cal.workdays_between(s, f) if s and f and s <= f else None),
            "pct_complete": self._pct(rows) if rows else 0.0,
            "scheduled_at": agg["sched"],
        }

    def get_project(self, ref, include_wbs=True) -> dict:
        p = self._project(ref)
        pid = p["id"]
        out = self._project_summary(p)
        cal_row = self._one("SELECT name FROM calendars WHERE id=?", (p["default_calendar_id"],)) if p["default_calendar_id"] else None
        out["default_calendar"] = cal_row["name"] if cal_row else None
        out["calendars"] = [c["name"] for c in self.list_calendars(pid)]
        out["baselines"] = [b["name"] for b in self.baseline_list(pid)]
        out["n_resources"] = self._one("SELECT COUNT(*) n FROM resources WHERE project_id=?", (pid,))["n"]
        if include_wbs:
            out["wbs"] = self.wbs_tree(pid)
        return out

    def update_project(self, ref, **fields) -> dict:
        p = self._project(ref)
        pid = p["id"]
        data = {}
        for k, v in fields.items():
            if v is None:
                continue
            if k in ("plan_start", "data_date"):
                data[k] = to_date(v)
            elif k == "must_finish_by":
                data[k] = opt_date(v) or ""
                if not data[k]:
                    data[k] = None
            elif k == "status":
                if v not in PROJECT_STATUSES:
                    raise PMError(f"status must be one of {PROJECT_STATUSES}")
                data[k] = v
            elif k == "critical_method":
                if v not in CRITICAL_METHODS:
                    raise PMError(f"critical_method must be one of {CRITICAL_METHODS}")
                data[k] = v
            elif k in ("name", "description"):
                data[k] = str(v)
        if not data:
            raise PMError("no recognised project fields to update")
        if "name" in data:
            other = self._one("SELECT id FROM projects WHERE name=? COLLATE NOCASE AND id<>?", (data["name"], pid))
            if other:
                raise PMError(f"project {data['name']!r} already exists")
        if "plan_start" in data and p["data_date"] == p["plan_start"] and "data_date" not in data:
            data["data_date"] = data["plan_start"]
        data["updated_at"] = _now()
        self._update("projects", pid, data)
        return self._project_summary(self._project(pid))

    def delete_project(self, ref) -> dict:
        p = self._project(ref)
        self._run("DELETE FROM projects WHERE id=?", (p["id"],))
        self._cal_cache.clear()
        return {"deleted": p["name"], "id": p["id"]}

    # ------------------------------------------------------------------ calendars
    def upsert_calendar(self, project, name, week_mask=None, holidays=None, add_holidays=None,
                        exception_workdays=None, add_exception_workdays=None, set_default=False) -> dict:
        p = self._project(project)
        pid = p["id"]
        name = str(name or "").strip()
        if not name:
            raise PMError("calendar name is required")
        row = self._one("SELECT * FROM calendars WHERE project_id=? AND name=? COLLATE NOCASE", (pid, name))
        if row:
            cur_h = set(json.loads(row["holidays"] or "[]"))
            cur_e = set(json.loads(row["exception_workdays"] or "[]"))
            if holidays is not None:
                cur_h = set(iso(d) for d in _date_list(holidays))
            if add_holidays is not None:
                cur_h |= set(iso(d) for d in _date_list(add_holidays))
            if exception_workdays is not None:
                cur_e = set(iso(d) for d in _date_list(exception_workdays))
            if add_exception_workdays is not None:
                cur_e |= set(iso(d) for d in _date_list(add_exception_workdays))
            mask = parse_week_mask(week_mask) if week_mask else row["week_mask"]
            self._update("calendars", row["id"], {"week_mask": mask, "holidays": json.dumps(sorted(cur_h)),
                                                  "exception_workdays": json.dumps(sorted(cur_e))})
            cid = row["id"]
        else:
            cid = self._insert("calendars", {
                "project_id": pid, "name": name,
                "week_mask": parse_week_mask(week_mask) if week_mask else "1111100",
                "holidays": json.dumps(sorted(set(iso(d) for d in _date_list(holidays) + _date_list(add_holidays)))),
                "exception_workdays": json.dumps(sorted(set(iso(d) for d in _date_list(exception_workdays) + _date_list(add_exception_workdays)))),
            })
        if set_default:
            self._update("projects", pid, {"default_calendar_id": cid, "updated_at": _now()})
        self._cal_cache.clear()
        return self.calendar_get(cid)

    def _calendar_row(self, pid, ref) -> dict:
        row = None
        if isinstance(ref, int):
            row = self._one("SELECT * FROM calendars WHERE project_id=? AND id=?", (pid, ref))
        elif isinstance(ref, str):
            row = self._one("SELECT * FROM calendars WHERE project_id=? AND name=? COLLATE NOCASE", (pid, ref.strip()))
            if row is None and ref.strip().isdigit():
                row = self._one("SELECT * FROM calendars WHERE project_id=? AND id=?", (pid, int(ref)))
        if row is None:
            raise PMError(f"calendar {ref!r} not found in project {pid}")
        return row

    def calendar_get(self, cal_id) -> dict:
        row = self._one("SELECT * FROM calendars WHERE id=?", (cal_id,))
        if not row:
            raise PMError(f"calendar {cal_id!r} not found")
        out = dict(row)
        out["holidays"] = json.loads(row["holidays"] or "[]")
        out["exception_workdays"] = json.loads(row["exception_workdays"] or "[]")
        out["week_days"] = week_mask_label(row["week_mask"])
        return out

    def list_calendars(self, project) -> list:
        pid = self._project(project)["id"]
        rows = self._all("SELECT * FROM calendars WHERE project_id=? ORDER BY name COLLATE NOCASE", (pid,))
        p = self._one("SELECT default_calendar_id FROM projects WHERE id=?", (pid,))
        usage = {r["calendar_id"]: r["n"] for r in self._all(
            "SELECT calendar_id, COUNT(*) n FROM activities WHERE project_id=? AND calendar_id IS NOT NULL GROUP BY calendar_id", (pid,))}
        out = []
        for r in rows:
            out.append({"id": r["id"], "name": r["name"], "week_mask": r["week_mask"], "week_days": week_mask_label(r["week_mask"]),
                        "n_holidays": len(json.loads(r["holidays"] or "[]")), "holidays": json.loads(r["holidays"] or "[]"),
                        "exception_workdays": json.loads(r["exception_workdays"] or "[]"),
                        "n_activities": usage.get(r["id"], 0), "is_default": r["id"] == (p["default_calendar_id"] if p else None)})
        return out

    def _calendar_obj(self, cal_id) -> WorkCalendar:
        if cal_id in self._cal_cache:
            return self._cal_cache[cal_id]
        row = self._one("SELECT * FROM calendars WHERE id=?", (cal_id,))
        cal = WorkCalendar.from_dict({**dict(row), "holidays": json.loads(row["holidays"] or "[]"),
                                      "exception_workdays": json.loads(row["exception_workdays"] or "[]")}) if row else WorkCalendar()
        self._cal_cache[cal_id] = cal
        return cal

    # ------------------------------------------------------------------ WBS
    def _wbs_index(self, pid) -> dict:
        rows = self._all("SELECT * FROM wbs WHERE project_id=?", (pid,))
        children = defaultdict(list)
        for r in rows:
            children[r["parent_id"]].append(r)
        for k in children:
            children[k].sort(key=lambda r: (r["sort_order"] or 0, _nat_key(r["code"])))
        order, parents, pos = [], {}, {}
        counter = 0

        def walk(parent_id, level, chain):
            nonlocal counter
            for r in children.get(parent_id, []):
                ch = chain + [r["id"]]
                parents[r["id"]] = ch
                pos[r["id"]] = counter
                counter += 1
                order.append((r, level))
                walk(r["id"], level + 1, ch)

        walk(None, 0, [])
        return {"order": order, "parents": parents, "pos": pos, "by_code": {r["code"].lower(): r for r in rows}}

    def add_wbs(self, project, code, name=None, parent=None) -> dict:
        pid = self._project(project)["id"]
        code = str(code or "").strip()
        if not code:
            raise PMError("wbs code is required")
        if self._one("SELECT id FROM wbs WHERE project_id=? AND code=? COLLATE NOCASE", (pid, code)):
            raise PMError(f"wbs {code!r} already exists")
        parent_id = None
        if parent:
            prow = self._wbs_row(pid, parent)
            parent_id = prow["id"]
        elif "." in code:
            # dotted code without an explicit parent: attach to the parent code when it exists
            prow = self._one("SELECT * FROM wbs WHERE project_id=? AND code=? COLLATE NOCASE", (pid, code.rsplit(".", 1)[0]))
            if prow:
                parent_id = prow["id"]
        wid = self._insert("wbs", {"project_id": pid, "code": code, "name": name or code, "parent_id": parent_id,
                                   "sort_order": self._one("SELECT COUNT(*) n FROM wbs WHERE project_id=?", (pid,))["n"]})
        return {"id": wid, "code": code, "name": name or code, "parent": (self._one("SELECT code FROM wbs WHERE id=?", (parent_id,)) or {}).get("code") if parent_id else None}

    def _ensure_wbs(self, pid, code, name=None) -> int:
        """Return wbs id for code, creating the code (and dotted parents like 1.2.3) when missing."""
        code = str(code).strip()
        row = self._one("SELECT * FROM wbs WHERE project_id=? AND code=? COLLATE NOCASE", (pid, code))
        if row:
            return row["id"]
        parent_id = None
        if "." in code:
            parent_id = self._ensure_wbs(pid, code.rsplit(".", 1)[0])
        n = self._one("SELECT COUNT(*) n FROM wbs WHERE project_id=?", (pid,))["n"]
        return self._insert("wbs", {"project_id": pid, "code": code, "name": name or code, "parent_id": parent_id, "sort_order": n})

    def _wbs_row(self, pid, ref) -> dict:
        row = None
        if isinstance(ref, int):
            row = self._one("SELECT * FROM wbs WHERE project_id=? AND id=?", (pid, ref))
        elif isinstance(ref, str):
            row = self._one("SELECT * FROM wbs WHERE project_id=? AND code=? COLLATE NOCASE", (pid, ref.strip()))
            if row is None and ref.strip().isdigit():
                row = self._one("SELECT * FROM wbs WHERE project_id=? AND id=?", (pid, int(ref)))
        if row is None:
            raise PMError(f"wbs {ref!r} not found in project {pid}")
        return row

    def wbs_tree(self, project, with_rollup=True) -> list:
        pid = self._project(project)["id"]
        idx = self._wbs_index(pid)
        acts = self._all("SELECT * FROM activities WHERE project_id=? AND wbs_id IS NOT NULL", (pid,))
        by_wbs = defaultdict(list)
        for a in acts:
            by_wbs[a["wbs_id"]].append(a)
        kids = defaultdict(list)
        for wid, chain in idx["parents"].items():
            if len(chain) >= 2:
                kids[chain[-2]].append(wid)
        pcal = self._project_calendar(pid)
        nodes = {}
        out = []
        for r, level in idx["order"]:
            group = list(by_wbs.get(r["id"], []))
            for wid, ch in idx["parents"].items():
                if len(ch) >= 2 and r["id"] in ch[:-1]:
                    group.extend(by_wbs.get(wid, []))
            starts = [opt_date(a["early_start"]) for a in group if a["early_start"]]
            finishes = [opt_date(a["early_finish"]) for a in group if a["early_finish"]]
            s, f = (min(starts) if starts else None), (max(finishes) if finishes else None)
            node = {"id": r["id"], "code": r["code"], "name": r["name"], "level": level, "n_activities": len(group),
                    "pct": self._pct(group) if group else 0.0,
                    "critical": any(a["is_critical"] for a in group), "children": []}
            if with_rollup:
                node.update({"start": iso(s), "finish": iso(f),
                             "duration": (pcal.workdays_between(s, f) if s and f and s <= f else None)})
            nodes[r["id"]] = node
            parent_id = r["parent_id"]
            if parent_id in nodes:
                nodes[parent_id]["children"].append(node)
            else:
                out.append(node)
        return out

    def list_wbs(self, project) -> list:
        """Flat list in display order."""
        def flat(nodes, acc):
            for n in nodes:
                acc.append({k: v for k, v in n.items() if k != "children"})
                flat(n["children"], acc)
            return acc
        return flat(self.wbs_tree(project), [])

    def update_wbs(self, project, code, name=None, parent=None, sort_order=None) -> dict:
        pid = self._project(project)["id"]
        row = self._wbs_row(pid, code)
        data = {}
        if name is not None:
            data["name"] = str(name)
        if sort_order is not None:
            data["sort_order"] = int(sort_order)
        if parent is not None:
            prow = self._wbs_row(pid, parent)
            if prow["id"] == row["id"]:
                raise PMError("wbs node cannot be its own parent")
            data["parent_id"] = prow["id"]
        self._update("wbs", row["id"], data)
        return {"id": row["id"], "code": row["code"], "name": data.get("name", row["name"])}

    def delete_wbs(self, project, code) -> dict:
        pid = self._project(project)["id"]
        row = self._wbs_row(pid, code)
        n = self._one("SELECT COUNT(*) n FROM wbs WHERE project_id=? AND (id=? OR parent_id=?)", (pid, row["id"], row["id"]))["n"]
        self._run("UPDATE activities SET wbs_id=NULL WHERE wbs_id IN (SELECT id FROM wbs WHERE id=? OR parent_id=?)", (row["id"], row["id"]))
        self._run("DELETE FROM wbs WHERE id=?", (row["id"],))
        return {"deleted": row["code"], "n_wbs_deleted": n}

    # ------------------------------------------------------------------ activities
    def _activity_row(self, pid, ref, raise_=True):
        row = None
        if isinstance(ref, int):
            row = self._one("SELECT * FROM activities WHERE project_id=? AND id=?", (pid, ref))
        elif isinstance(ref, str):
            row = self._one("SELECT * FROM activities WHERE project_id=? AND code=? COLLATE NOCASE", (pid, ref.strip()))
            if row is None and ref.strip().isdigit():
                row = self._one("SELECT * FROM activities WHERE project_id=? AND id=?", (pid, int(ref)))
        if row is None and raise_:
            raise PMError(f"activity {ref!r} not found in project {pid}")
        return row

    def _logic_maps(self, pid):
        rels = self._all("SELECT r.*, p.code pcode, s.code scode FROM relations r JOIN activities p ON p.id=r.pred_id JOIN activities s ON s.id=r.succ_id WHERE r.project_id=?", (pid,))
        preds, succs = defaultdict(list), defaultdict(list)
        for r in rels:
            preds[r["succ_id"]].append(r)
            succs[r["pred_id"]].append(r)
        return preds, succs

    @staticmethod
    def _logic_str(items, code_key):
        parts = []
        for r in sorted(items, key=lambda x: x[code_key]):
            lag = float(r["lag"] or 0)
            parts.append(f"{r[code_key]}{r['rel_type']}{lag:+g}" if lag else f"{r[code_key]}{r['rel_type']}")
        return ", ".join(parts)

    def _parse_logic_spec(self, pid, spec):
        """'A100' | 'A100FS+2' | 'A100 SS 3' | dict -> (code, type|None, lag|None)."""
        if isinstance(spec, dict):
            return str(spec.get("code") or spec.get("id") or spec.get("pred")), spec.get("type"), spec.get("lag")
        s = str(spec).strip()
        if self._activity_row(pid, s, raise_=False):
            return s, None, None
        parts = s.replace(",", " ").split()
        if len(parts) >= 2 and parts[1].upper() in REL_TYPES:
            return parts[0], parts[1], (parts[2] if len(parts) > 2 else None)
        m = re.match(r"^(.*?)(FS|SS|FF|SF)([+-]\d+)?$", s, re.I)
        if m:
            return m.group(1), m.group(2), m.group(3)
        return s, None, None

    def add_activity(self, project, code, name=None, wbs=None, duration=1, type="task", predecessors=None,
                     calendar=None, constraint_type=None, constraint_date=None, responsible=None, notes="",
                     weight=None, pct=0, sort_order=None, auto_wbs=False, actual_start=None, actual_finish=None,
                     remaining=None, status=None) -> dict:
        p = self._project(project)
        pid = p["id"]
        code = str(code or "").strip()
        if not code:
            raise PMError("activity code is required")
        if self._one("SELECT id FROM activities WHERE project_id=? AND code=? COLLATE NOCASE", (pid, code)):
            raise PMError(f"activity {code!r} already exists in project {p['name']}")
        atype = norm_activity_type(type)
        duration = max(0.0, float(duration or 0))
        if atype in ("start_milestone", "finish_milestone"):
            duration = 0.0
        wbs_id = None
        if wbs:
            wbs_id = self._ensure_wbs(pid, wbs) if auto_wbs else self._wbs_row(pid, wbs)["id"]
        cal_id = self._calendar_row(pid, calendar)["id"] if calendar else None
        ct = norm_constraint(constraint_type) if constraint_type else None
        cd = opt_date(constraint_date) if (ct and constraint_date) else None
        if ct and ct != "as_late_as_possible" and not cd:
            raise PMError(f"constraint {ct} needs a constraint_date")
        if not ct and constraint_date:
            ct, cd = "start_on_or_after", opt_date(constraint_date)
        prog = {}
        self._apply_progress({"duration": duration, "pct_complete": 0.0, "remaining_duration": None, "early_start": None,
                              "early_finish": None, "actual_start": None, "actual_finish": None}, prog,
                             {"pct": pct, "actual_start": actual_start, "actual_finish": actual_finish,
                              "remaining": remaining, "status": status})
        ts = _now()
        aid = self._insert("activities", {
            "project_id": pid, "wbs_id": wbs_id, "code": code, "name": name or code, "type": atype,
            "status": prog.get("status", "not_started"), "duration": duration,
            "remaining_duration": prog.get("remaining_duration"), "pct_complete": prog.get("pct_complete", 0.0),
            "actual_start": prog.get("actual_start"), "actual_finish": prog.get("actual_finish"),
            "calendar_id": cal_id, "constraint_type": ct, "constraint_date": cd, "responsible": responsible,
            "notes": notes or "", "weight": weight, "sort_order": (int(sort_order) if sort_order is not None else self._one(
                "SELECT COUNT(*) n FROM activities WHERE project_id=?", (pid,))["n"]),
            "created_at": ts, "updated_at": ts,
        })
        links = []
        for spec in (predecessors or []):
            links.append(self.add_logic(pid, spec, aid))
        out = self._activity_dict(self._activity_row(pid, aid), 0)
        out["links"] = links
        return out

    def add_logic(self, project, pred, succ, rel_type=None, lag=None) -> dict:
        pid = self._project(project)["id"]
        pcode, emb_type, emb_lag = self._parse_logic_spec(pid, pred)
        prow = self._activity_row(pid, pcode)
        srow = self._activity_row(pid, succ)
        if prow["id"] == srow["id"]:
            raise PMError(f"activity {prow['code']} cannot precede itself")
        rt = norm_rel_type(rel_type or emb_type or "FS")
        lg = float(lag if lag is not None else (emb_lag if emb_lag is not None else 0))
        existing = self._one("SELECT id, lag FROM relations WHERE pred_id=? AND succ_id=? AND rel_type=?", (prow["id"], srow["id"], rt))
        rid = existing["id"] if existing else self._insert("relations", {
            "project_id": pid, "pred_id": prow["id"], "succ_id": srow["id"], "rel_type": rt, "lag": lg, "created_at": _now()})
        if existing and float(existing["lag"] or 0) != lg:
            self._update("relations", rid, {"lag": lg})
        return {"id": rid, "pred": prow["code"], "succ": srow["code"], "type": rt, "lag": lg}

    def remove_logic(self, project, pred, succ, rel_type=None) -> dict:
        pid = self._project(project)["id"]
        pcode, emb_type, _ = self._parse_logic_spec(pid, pred)
        prow = self._activity_row(pid, pcode)
        srow = self._activity_row(pid, succ)
        rt = norm_rel_type(rel_type or emb_type) if (rel_type or emb_type) else None
        if rt:
            cur = self._run("DELETE FROM relations WHERE pred_id=? AND succ_id=? AND rel_type=?", (prow["id"], srow["id"], rt))
        else:
            cur = self._run("DELETE FROM relations WHERE pred_id=? AND succ_id=?", (prow["id"], srow["id"]))
        return {"removed": cur.rowcount, "pred": prow["code"], "succ": srow["code"]}

    def update_activity(self, project, code, **fields) -> dict:
        pid = self._project(project)["id"]
        row = self._activity_row(pid, code)
        data = {}
        simple = {"name": "name", "responsible": "responsible", "notes": "notes", "sort_order": "sort_order"}
        for k, v in fields.items():
            if k in simple and v is not None:
                data[simple[k]] = int(v) if k == "sort_order" else str(v)
        if "weight" in fields:
            data["weight"] = None if fields["weight"] in (None, "", "none") else float(fields["weight"])
        if fields.get("duration") is not None:
            data["duration"] = max(0.0, float(fields["duration"]))
        if fields.get("type") is not None:
            atype = norm_activity_type(fields["type"])
            data["type"] = atype
            if atype in ("start_milestone", "finish_milestone"):
                data["duration"] = 0.0
        if fields.get("wbs") is not None:
            if fields["wbs"] in ("", "none", None):
                data["wbs_id"] = None
            else:
                data["wbs_id"] = self._ensure_wbs(pid, fields["wbs"]) if fields.get("auto_wbs") else self._wbs_row(pid, fields["wbs"])["id"]
        if fields.get("calendar") is not None:
            data["calendar_id"] = None if fields["calendar"] in ("", "none") else self._calendar_row(pid, fields["calendar"])["id"]
        if "constraint_type" in fields or "constraint_date" in fields:
            ct = norm_constraint(fields.get("constraint_type")) if fields.get("constraint_type") not in (None, "") else None
            cd = opt_date(fields.get("constraint_date")) if fields.get("constraint_date") else None
            if ct and ct != "as_late_as_possible" and not cd:
                cd = opt_date(row["constraint_date"])
                if not cd:
                    raise PMError(f"constraint {ct} needs a constraint_date")
            if not ct and cd:
                ct = "start_on_or_after"
            data["constraint_type"] = ct
            data["constraint_date"] = cd if ct else None
        progress_keys = {"pct", "pct_complete", "remaining", "remaining_duration", "status", "actual_start", "actual_finish"}
        if progress_keys & set(fields):
            self._apply_progress(row, data, fields)
        if "predecessors" in fields or "remove_predecessors" in fields:
            data["updated_at"] = _now()
            self._update("activities", row["id"], data)
            data = {}
            if fields.get("remove_predecessors"):
                for spec in (fields.get("predecessors") or []):       # resolve first: a bad code must not destroy the existing logic
                    self._activity_row(pid, self._parse_logic_spec(pid, spec)[0])
                self._run("DELETE FROM relations WHERE succ_id=?", (row["id"],))
            for spec in (fields.get("predecessors") or []):
                self.add_logic(pid, spec, row["id"])
        if data:
            data["updated_at"] = _now()
            self._update("activities", row["id"], data)
        return self._activity_dict(self._activity_row(pid, row["id"]), 0)

    def _apply_progress(self, row, data, fields):
        D = float(data.get("duration", row["duration"]) or 0)
        status_in = norm_status(fields["status"]) if fields.get("status") else None
        a_s = opt_date(fields.get("actual_start"))
        a_f = opt_date(fields.get("actual_finish"))
        pct = fields.get("pct", fields.get("pct_complete"))
        rem = fields.get("remaining", fields.get("remaining_duration"))
        pct = max(0.0, min(100.0, float(pct))) if pct is not None else None
        rem = max(0.0, float(rem)) if rem is not None else None
        if a_f is not None or status_in == "completed" or (pct is not None and pct >= 100):
            status = "completed"
            a_f = a_f or opt_date(row["actual_finish"]) or opt_date(row["early_finish"]) or date.today()
            a_s = a_s or opt_date(row["actual_start"]) or opt_date(row["early_start"]) or a_f
            data.update({"status": "completed", "pct_complete": 100.0, "remaining_duration": 0.0,
                         "actual_start": a_s, "actual_finish": a_f})
            return
        if status_in == "not_started":
            data.update({"status": "not_started", "pct_complete": 0.0, "remaining_duration": None,
                         "actual_start": None, "actual_finish": None})
            return
        started = a_s is not None or status_in == "in_progress" or (pct is not None and pct > 0) or (rem is not None and rem < D)
        if not started:
            if pct is not None:
                data["pct_complete"] = pct
            if rem is not None:
                data["remaining_duration"] = rem
            return
        a_s = a_s or opt_date(row["actual_start"]) or opt_date(row["early_start"]) or date.today()
        if pct is not None:
            r = D * (1 - pct / 100) if rem is None else rem
        elif rem is not None:
            pct = ((D - rem) / D * 100) if D > 0 else (100.0 if rem == 0 else 0.0)
            r = rem
        else:
            pct = float(row["pct_complete"] or 0)
            r = float(row["remaining_duration"]) if row["remaining_duration"] is not None else D * (1 - pct / 100)
        data.update({"status": "in_progress", "pct_complete": pct, "remaining_duration": max(0.0, r),
                     "actual_start": a_s, "actual_finish": None})

    def delete_activity(self, project, code) -> dict:
        pid = self._project(project)["id"]
        row = self._activity_row(pid, code)
        n = self._one("SELECT COUNT(*) n FROM relations WHERE pred_id=? OR succ_id=?", (row["id"], row["id"]))["n"]
        self._run("DELETE FROM activities WHERE id=?", (row["id"],))
        return {"deleted": row["code"], "n_logic_removed": n}

    def _activity_dict(self, a, level=0, preds=None, succs=None) -> dict:
        ct = f"{a['constraint_type']} {a['constraint_date']}".strip() if a["constraint_type"] else None
        return {
            "kind": "activity", "id": a["id"], "code": a["code"], "name": a["name"], "level": level,
            "type": a["type"], "status": a["status"], "duration": a["duration"], "remaining": a["remaining_duration"],
            "pct": a["pct_complete"], "start": a["early_start"], "finish": a["early_finish"],
            "late_start": a["late_start"], "late_finish": a["late_finish"], "total_float": a["total_float"],
            "free_float": a["free_float"], "critical": bool(a["is_critical"]), "constraint": ct,
            "actual_start": a["actual_start"], "actual_finish": a["actual_finish"],
            "responsible": a["responsible"], "calendar_id": a["calendar_id"], "weight": a["weight"],
            "pred_detail": [{"code": x["pcode"], "type": x["rel_type"], "lag": x["lag"]} for x in (preds or [])],
            "predecessors": self._logic_str(preds, "pcode") if preds is not None else "",
            "successors": self._logic_str(succs, "scode") if succs is not None else "",
            "wbs_id": a["wbs_id"], "notes": a["notes"],
        }

    def list_activities(self, project, wbs=None, critical_only=False, status=None, types=None, window_start=None,
                        window_finish=None, include_completed=True, max_rows=300, offset=0) -> dict:
        pid = self._project(project)["id"]
        idx = self._wbs_index(pid)
        preds, succs = self._logic_maps(pid)
        rows = self._all("SELECT * FROM activities WHERE project_id=?", (pid,))
        rows.sort(key=lambda r: (idx["pos"].get(r["wbs_id"], 10**9), r["sort_order"] or 0, _nat_key(r["code"])))
        out = []
        ws, wf = opt_date(window_start), opt_date(window_finish)
        wbs_ids = None
        if wbs:
            wrow = self._wbs_row(pid, wbs)
            wbs_ids = {wrow["id"]} | {wid for wid, ch in idx["parents"].items() if wrow["id"] in ch}
        for a in rows:
            if wbs_ids is not None and a["wbs_id"] not in wbs_ids:
                continue
            if critical_only and not a["is_critical"]:
                continue
            if status and a["status"] != norm_status(status):
                continue
            if not include_completed and a["status"] == "completed":
                continue
            if types and a["type"] not in types:
                continue
            if ws or wf:
                s, f = opt_date(a["early_start"]), opt_date(a["early_finish"])
                if s is None or (wf and s > wf) or (ws and f < ws):
                    continue
            out.append(self._activity_dict(a, preds=preds.get(a["id"], []), succs=succs.get(a["id"], [])))
        total = len(out)
        page = out[offset: offset + max_rows] if max_rows else out[offset:]
        for d in page:
            d["wbs"] = (self._one("SELECT code FROM wbs WHERE id=?", (d["wbs_id"],)) or {}).get("code") if d.get("wbs_id") else None
            d.pop("wbs_id", None)
            d["calendar"] = (self._one("SELECT name FROM calendars WHERE id=?", (d["calendar_id"],)) or {}).get("name") if d.get("calendar_id") else None
            d.pop("calendar_id", None)
        return {"total": total, "returned": len(page), "offset": offset, "truncated": total > offset + len(page), "activities": page}

    def activity_get(self, project, code) -> dict:
        pid = self._project(project)["id"]
        a = self._activity_row(pid, code)
        preds, succs = self._logic_maps(pid)
        d = self._activity_dict(a, preds=preds.get(a["id"], []), succs=succs.get(a["id"], []))
        d["predecessor_detail"] = [{"code": r["pcode"], "type": r["rel_type"], "lag": r["lag"]} for r in preds.get(a["id"], [])]
        d["successor_detail"] = [{"code": r["scode"], "type": r["rel_type"], "lag": r["lag"]} for r in succs.get(a["id"], [])]
        d["project"] = self._project(pid)["name"]
        return d

    # ------------------------------------------------------------------ scheduling
    def _project_calendar(self, pid) -> WorkCalendar:
        p = self._one("SELECT default_calendar_id FROM projects WHERE id=?", (pid,))
        return self._calendar_obj(p["default_calendar_id"]) if p and p["default_calendar_id"] else WorkCalendar()

    def _to_act(self, r, cal) -> Act:
        return Act(
            id=r["id"], code=r["code"], name=r["name"], type=r["type"], status=r["status"],
            duration=float(r["duration"] or 0), remaining=r["remaining_duration"], pct=float(r["pct_complete"] or 0),
            actual_start=opt_date(r["actual_start"]), actual_finish=opt_date(r["actual_finish"]), calendar=cal,
            constraint_type=(norm_constraint(r["constraint_type"]) if r["constraint_type"] else None),
            constraint_date=opt_date(r["constraint_date"]),
        )

    def schedule(self, project, data_date=None, autocompute_actuals=False) -> dict:
        p = self._project(project)
        pid = p["id"]
        if data_date is not None:
            self.update_project(pid, data_date=data_date)
            p = self._project(pid)
        dd = to_date(p["data_date"] or p["plan_start"])
        if autocompute_actuals:
            self._autocompute(pid, dd)
        rows = self._all("SELECT * FROM activities WHERE project_id=? ORDER BY sort_order, code", (pid,))
        if not rows:
            raise PMError(f"project {p['name']!r} has no activities")
        default_cal = p["default_calendar_id"]
        acts = [self._to_act(r, self._calendar_obj(r["calendar_id"] or default_cal)) for r in rows]
        rels = [Rel(r["id"], r["pred_id"], r["succ_id"], r["rel_type"], r["lag"])
                for r in self._all("SELECT * FROM relations WHERE project_id=?", (pid,))]
        sch = run_schedule(acts, rels, dd, floor_start=to_date(p["plan_start"]), must_finish_by=p["must_finish_by"],
                           critical_method=p["critical_method"], project_calendar=self._project_calendar(pid))
        ts = _now()
        self.conn.executemany(
            "UPDATE activities SET early_start=?, early_finish=?, late_start=?, late_finish=?, total_float=?, free_float=?, "
            "is_critical=?, scheduled_at=? WHERE id=?",
            [(iso(r.early_start), iso(r.early_finish), iso(r.late_start), iso(r.late_finish), r.total_float, r.free_float,
              int(r.critical), ts, aid) for aid, r in sch.results.items()])
        self.conn.commit()
        self._update("projects", pid, {"updated_at": ts})
        log = dict(sch.log)
        log["n_negative_float"] = len(sch.log["negative_float"])
        log["n_constraint_violations"] = len(sch.log["constraint_violations"])
        log["project"] = p["name"]
        log["project_id"] = pid
        summ = self._project_summary(self._project(pid))
        log["pct_complete"] = summ["pct_complete"]
        return log

    def _autocompute(self, pid, dd):
        """P6-style 'auto-compute actuals': planned finish before data date -> completed; spanning -> in progress by time."""
        ts = _now()
        rows = self._all("SELECT * FROM activities WHERE project_id=? AND status<>'completed' AND early_start IS NOT NULL", (pid,))
        p = self._one("SELECT default_calendar_id FROM projects WHERE id=?", (pid,))
        updates = []
        for r in rows:
            es, ef = opt_date(r["early_start"]), opt_date(r["early_finish"])
            cal = self._calendar_obj(r["calendar_id"] or p["default_calendar_id"])
            if ef < dd:
                updates.append(("completed", 100.0, 0.0, iso(es), iso(ef), ts, r["id"]))
            elif es <= dd:
                d = float(r["duration"] or 0)
                pct = 100.0 if d <= 0 else round(min(100.0, cal.workdays_between(es, dd) / d * 100), 1)
                updates.append(("in_progress", pct, d * (1 - pct / 100), iso(es), None, ts, r["id"]))
        if updates:
            self.conn.executemany(
                "UPDATE activities SET status=?, pct_complete=?, remaining_duration=?, actual_start=?, actual_finish=?, updated_at=? WHERE id=?",
                updates)
            self.conn.commit()

    def schedule_report(self, project) -> dict:
        """Statistics from the last stored schedule (no recomputation)."""
        p = self._project(project)
        pid = p["id"]
        rows = self._all("SELECT * FROM activities WHERE project_id=? ORDER BY sort_order, code", (pid,))
        if not rows:
            raise PMError("project has no activities")
        sched = [r["scheduled_at"] for r in rows if r["scheduled_at"]]
        if not sched:
            raise PMError("project has not been scheduled yet - call schedule first")
        acts = [r for r in rows if r["early_start"]]
        start = min(opt_date(r["early_start"]) for r in acts)
        finish = max(opt_date(r["early_finish"]) for r in acts)
        mfb = opt_date(p["must_finish_by"])
        cal = self._project_calendar(pid)
        neg = sorted([r for r in rows if r["total_float"] is not None and r["total_float"] < 0], key=lambda r: r["total_float"])
        return {
            "project": p["name"], "project_id": pid, "data_date": p["data_date"], "scheduled_at": max(sched),
            "start": iso(start), "finish": iso(finish),
            "duration_workdays": cal.workdays_between(start, finish) if start <= finish else None,
            "must_finish_by": iso(mfb),
            "finish_vs_must_finish_by": ((cal.workdays_between(mfb, finish) - 1) if finish > mfb else -(cal.workdays_between(finish, mfb) - 1)) if mfb else None,
            "counts": {"total": len(rows),
                       "not_started": sum(1 for r in rows if r["status"] == "not_started"),
                       "in_progress": sum(1 for r in rows if r["status"] == "in_progress"),
                       "completed": sum(1 for r in rows if r["status"] == "completed"),
                       "milestones": sum(1 for r in rows if r["duration"] == 0)},
            "critical": sum(1 for r in rows if r["is_critical"]),
            "critical_method": p["critical_method"],
            "negative_float": [{"code": r["code"], "total_float": r["total_float"], "finish": r["early_finish"]} for r in neg],
            "pct_complete": self._pct(rows),
            "open_ends": self.open_ends(pid),
        }

    def open_ends(self, project) -> dict:
        pid = self._project(project)["id"]
        preds, succs = self._logic_maps(pid)
        rows = self._all("SELECT id, code FROM activities WHERE project_id=? AND status<>'completed'", (pid,))
        return {"no_predecessor": [r["code"] for r in rows if not preds.get(r["id"])],
                "no_successor": [r["code"] for r in rows if not succs.get(r["id"])]}

    def critical_path(self, project) -> dict:
        pid = self._project(project)["id"]
        rows = self._all("SELECT * FROM activities WHERE project_id=? AND is_critical=1 ORDER BY early_start, code", (pid,))
        if not rows:
            sched = self._one("SELECT MAX(scheduled_at) s FROM activities WHERE project_id=?", (pid,))
            if not sched or not sched["s"]:
                raise PMError("project has not been scheduled yet - call schedule first")
        preds, _ = self._logic_maps(pid)
        chain = []
        for r in rows:
            driving = [x for x in preds.get(r["id"], []) if self._one("SELECT is_critical FROM activities WHERE id=?", (x["pred_id"],))["is_critical"]]
            chain.append({"code": r["code"], "name": r["name"], "start": r["early_start"], "finish": r["early_finish"],
                          "duration": r["duration"], "status": r["status"],
                          "driving_predecessors": [f"{x['pcode']}{x['rel_type']}{float(x['lag'] or 0):+g}" if x["lag"] else f"{x['pcode']}{x['rel_type']}" for x in driving]})
        finish = max((r["early_finish"] for r in rows), default=None)
        return {"project": self._project(pid)["name"], "method": self._project(pid)["critical_method"],
                "n": len(rows), "project_finish": finish, "activities": chain}

    def lookahead(self, project, weeks=2, data_date=None) -> dict:
        p = self._project(project)
        pid = p["id"]
        dd = to_date(data_date) if data_date else to_date(p["data_date"] or p["plan_start"])
        end = dd + timedelta(days=max(1, int(weeks)) * 7 - 1)
        preds, _ = self._logic_maps(pid)
        rows = self._all("SELECT * FROM activities WHERE project_id=? AND status<>'completed' AND early_start IS NOT NULL ORDER BY early_start, code", (pid,))
        out = []
        for r in rows:
            s, f = opt_date(r["early_start"]), opt_date(r["early_finish"])
            if f < dd or s > end:
                continue
            blocked = [x["pcode"] for x in preds.get(r["id"], [])
                       if self._one("SELECT status FROM activities WHERE id=?", (x["pred_id"],))["status"] != "completed"]
            if r["status"] == "in_progress":
                cat = "in_progress"
            elif s < dd:
                cat = "overdue_start"          # planned start already passed, activity not started
            elif f <= end:
                cat = "starts_and_finishes"
            else:
                cat = "starting"
            out.append({"code": r["code"], "name": r["name"], "category": cat, "start": iso(s), "finish": iso(f),
                        "remaining": r["remaining_duration"], "pct": r["pct_complete"], "critical": bool(r["is_critical"]),
                        "total_float": r["total_float"], "responsible": r["responsible"], "blocked_by": blocked})
        return {"project": p["name"], "data_date": iso(dd), "window_end": iso(end), "weeks": int(weeks),
                "n": len(out), "activities": out}

    def update_progress(self, project, updates, data_date=None, reschedule=True) -> dict:
        pid = self._project(project)["id"]
        if not updates:
            raise PMError("updates list is empty")
        done = []
        for u in updates:
            if not isinstance(u, dict):
                raise PMError("each update must be an object with 'code' plus progress fields")
            code = u.get("code") or u.get("id") or u.get("activity")
            fields = {k: v for k, v in u.items() if k not in ("code", "id", "activity")}
            r = self.update_activity(pid, code, **fields)
            done.append({k: r[k] for k in ("code", "status", "pct", "remaining", "actual_start", "actual_finish")})
        log = self.schedule(pid, data_date=data_date) if reschedule else None
        return {"updated": done, "schedule": log}

    # ------------------------------------------------------------------ baselines
    def baseline_save(self, project, name="BL1", overwrite=True) -> dict:
        pid = self._project(project)["id"]
        name = str(name or "BL1").strip()
        rows = self._all("SELECT * FROM activities WHERE project_id=? AND early_start IS NOT NULL", (pid,))
        if not rows:
            raise PMError("schedule the project before saving a baseline")
        row = self._one("SELECT id FROM baselines WHERE project_id=? AND name=? COLLATE NOCASE", (pid, name))
        if row and not overwrite:
            raise PMError(f"baseline {name!r} exists (use overwrite=true)")
        bid = row["id"] if row else self._insert("baselines", {"project_id": pid, "name": name, "created_at": _now(),
                                                                 "data_date": self._project(pid)["data_date"]})
        if row:
            self._run("DELETE FROM baseline_activities WHERE baseline_id=?", (bid,))
        wcode = {w["id"]: w["code"] for w in self._all("SELECT id, code FROM wbs WHERE project_id=?", (pid,))}
        self.conn.executemany(
            "INSERT OR REPLACE INTO baseline_activities(baseline_id, activity_id, code, name, wbs_code, duration, planned_start, planned_finish, total_float, pct_complete) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(bid, r["id"], r["code"], r["name"], wcode.get(r["wbs_id"]), r["duration"], r["early_start"], r["early_finish"], r["total_float"], r["pct_complete"]) for r in rows])
        self.conn.commit()
        return {"baseline": name, "n_activities": len(rows), "saved_at": _now()}

    def baseline_list(self, project) -> list:
        pid = self._project(project)["id"]
        rows = self._all("SELECT b.*, (SELECT COUNT(*) FROM baseline_activities x WHERE x.baseline_id=b.id) n, "
                         "(SELECT MIN(planned_start) FROM baseline_activities x WHERE x.baseline_id=b.id) s, "
                         "(SELECT MAX(planned_finish) FROM baseline_activities x WHERE x.baseline_id=b.id) f "
                         "FROM baselines b WHERE project_id=? ORDER BY b.id", (pid,))
        return [{"name": r["name"], "created_at": r["created_at"], "data_date": r["data_date"], "n_activities": r["n"], "start": r["s"], "finish": r["f"]} for r in rows]

    def _baseline_map(self, pid, name) -> dict:
        b = self._one("SELECT id FROM baselines WHERE project_id=? AND name=? COLLATE NOCASE", (pid, name))
        if not b:
            raise PMError(f"baseline {name!r} not found; saved: {[x['name'] for x in self.baseline_list(pid)]}")
        return {r["activity_id"]: dict(r) for r in self._all("SELECT * FROM baseline_activities WHERE baseline_id=?", (b["id"],))}

    def baseline_compare(self, project, name="BL1") -> dict:
        p = self._project(project)
        pid = p["id"]
        bl = self._baseline_map(pid, name)
        rows = self._all("SELECT * FROM activities WHERE project_id=? ORDER BY sort_order, code", (pid,))
        cal = self._project_calendar(pid)
        items, late, early, ontime, missing = [], 0, 0, 0, []
        earned_w = earned = planned_w = planned = 0.0
        dd = to_date(p["data_date"] or p["plan_start"])
        for r in rows:
            b = bl.get(r["id"])
            if not b:
                missing.append(r["code"])
                continue
            bs, bf = opt_date(b["planned_start"]), opt_date(b["planned_finish"])
            cs, cf = opt_date(r["early_start"]), opt_date(r["early_finish"])
            sv = (cal.workdays_between(bs, cs) - 1) if cs and bs and cs >= bs else (-(cal.workdays_between(cs, bs) - 1) if cs and bs else None)
            fv = (cal.workdays_between(bf, cf) - 1) if cf and bf and cf >= bf else (-(cal.workdays_between(cf, bf) - 1) if cf and bf else None)
            if fv is None:
                pass
            elif fv > 0:
                late += 1
            elif fv < 0:
                early += 1
            else:
                ontime += 1
            w = float(r["weight"]) if r["weight"] is not None else float(r["duration"] or 0)
            if w > 0 and bs and bf:
                earned_w += w
                earned += w * float(r["pct_complete"] or 0)
                bd = max(1.0, cal.workdays_between(bs, bf))
                ppct = 100.0 if dd >= bf else (0.0 if dd < bs else round(cal.workdays_between(bs, dd) / bd * 100, 2))
                planned_w += w
                planned += w * ppct
            items.append({"code": r["code"], "name": r["name"], "status": r["status"], "duration": r["duration"],
                          "baseline_start": iso(bs), "baseline_finish": iso(bf), "start": iso(cs), "finish": iso(cf),
                          "start_variance": sv, "finish_variance": fv,
                          "baseline_pct": b["pct_complete"], "pct": r["pct_complete"],
                          "baseline_float": b["total_float"], "total_float": r["total_float"]})
        cur_fin = max((opt_date(x["finish"]) for x in items if x["finish"]), default=None)
        bl_fin = max((opt_date(x["baseline_finish"]) for x in items if x["baseline_finish"]), default=None)
        fin_var = (cal.workdays_between(bl_fin, cur_fin) - 1) if cur_fin and bl_fin and cur_fin >= bl_fin else (-(cal.workdays_between(cur_fin, bl_fin) - 1) if cur_fin and bl_fin else None)
        return {"project": p["name"], "baseline": name, "data_date": iso(dd), "n_compared": len(items),
                "project_baseline_finish": iso(bl_fin), "project_current_finish": iso(cur_fin),
                "project_finish_variance": fin_var,
                "counts": {"late": late, "on_time": ontime, "early": early},
                "spi": round(earned / planned, 3) if planned > 0 else None,
                "earned_pct": round(earned / earned_w, 1) if earned_w > 0 else None,
                "planned_pct": round(planned / earned_w, 1) if earned_w > 0 else None,
                "not_in_baseline": missing, "activities": items}

    def baseline_delete(self, project, name) -> dict:
        pid = self._project(project)["id"]
        b = self._one("SELECT id FROM baselines WHERE project_id=? AND name=? COLLATE NOCASE", (pid, name))
        if not b:
            raise PMError(f"baseline {name!r} not found")
        self._run("DELETE FROM baselines WHERE id=?", (b["id"],))
        return {"deleted": name}

    # ------------------------------------------------------------------ resources & cost
    def resource_add(self, project, name, code=None, rtype="labor", unit="h", max_per_day=None, rate=0) -> dict:
        pid = self._project(project)["id"]
        name = str(name).strip()
        if not name:
            raise PMError("resource name is required")
        code = (code or name).strip()
        if self._one("SELECT id FROM resources WHERE project_id=? AND (code=? COLLATE NOCASE OR name=? COLLATE NOCASE)", (pid, code, name)):
            raise PMError(f"resource {code!r} already exists")
        rtype = "nonlabor" if str(rtype or "labor").lower() in ("nonlabor", "non-labor", "non labor", "material", "n") else "labor"
        rid = self._insert("resources", {"project_id": pid, "code": code, "name": name, "rtype": rtype, "unit": unit or "h",
                                         "max_per_day": float(max_per_day) if max_per_day is not None else None, "rate": float(rate or 0)})
        return self._one("SELECT * FROM resources WHERE id=?", (rid,))

    def resource_list(self, project) -> list:
        return self._all("SELECT * FROM resources WHERE project_id=? ORDER BY code", (self._project(project)["id"],))

    def resource_update(self, project, ref, **fields) -> dict:
        """Update name / code / rtype / unit / rate / max_per_day of a resource (max_per_day 'none' or '' clears it)."""
        row = self._resource_row(self._project(project)["id"], ref)
        data = {}
        for k in ("name", "code", "unit"):
            if fields.get(k):
                data[k] = str(fields[k]).strip()
        if fields.get("rtype"):
            data["rtype"] = "nonlabor" if str(fields["rtype"]).lower() in ("nonlabor", "non-labor", "non labor", "material", "n") else "labor"
        if fields.get("rate") is not None:
            data["rate"] = float(fields["rate"])
        if "max_per_day" in fields:
            data["max_per_day"] = None if fields["max_per_day"] in (None, "", "none") else float(fields["max_per_day"])
        if data:
            self._update("resources", row["id"], data)
        return self._one("SELECT * FROM resources WHERE id=?", (row["id"],))

    def resource_delete(self, project, ref) -> dict:
        row = self._resource_row(self._project(project)["id"], ref)
        n = self._one("SELECT COUNT(*) n FROM assignments WHERE resource_id=?", (row["id"],))["n"]
        self._run("DELETE FROM resources WHERE id=?", (row["id"],))
        return {"deleted": row["code"], "n_assignments_removed": n}

    def _resource_row(self, pid, ref) -> dict:
        row = None
        if isinstance(ref, int):
            row = self._one("SELECT * FROM resources WHERE project_id=? AND id=?", (pid, ref))
        elif isinstance(ref, str):
            row = self._one("SELECT * FROM resources WHERE project_id=? AND (code=? COLLATE NOCASE OR name=? COLLATE NOCASE)", (pid, ref.strip(), ref.strip()))
            if row is None and ref.strip().isdigit():
                row = self._one("SELECT * FROM resources WHERE project_id=? AND id=?", (pid, int(ref)))
        if row is None:
            raise PMError(f"resource {ref!r} not found")
        return row

    def assign(self, project, activity, resource, budget_units, actual_units=None) -> dict:
        pid = self._project(project)["id"]
        a = self._activity_row(pid, activity)
        r = self._resource_row(pid, resource)
        x = self._one("SELECT * FROM assignments WHERE activity_id=? AND resource_id=?", (a["id"], r["id"]))
        data = {"budget_units": float(budget_units or 0)}
        if actual_units is not None:
            data["actual_units"] = float(actual_units)
        if x:
            if actual_units is None:
                data["actual_units"] = x["actual_units"]
            self._update("assignments", x["id"], data)
            xid = x["id"]
        else:
            data.update({"activity_id": a["id"], "resource_id": r["id"], "actual_units": float(actual_units or 0)})
            xid = self._insert("assignments", data)
        return {"id": xid, "activity": a["code"], "resource": r["code"], "budget_units": data["budget_units"], "actual_units": data["actual_units"]}

    def unassign(self, project, activity, resource) -> dict:
        pid = self._project(project)["id"]
        a = self._activity_row(pid, activity)
        r = self._resource_row(pid, resource)
        cur = self._run("DELETE FROM assignments WHERE activity_id=? AND resource_id=?", (a["id"], r["id"]))
        return {"removed": cur.rowcount, "activity": a["code"], "resource": r["code"]}

    def cost_summary(self, project) -> dict:
        pid = self._project(project)["id"]
        idx = self._wbs_index(pid)
        wname = {r["id"]: (r["code"], r["name"]) for r, _ in idx["order"]}
        rows = self._all("SELECT a.code acode, a.name aname, a.wbs_id, r.code rcode, r.name rname, r.rtype, r.unit, r.rate, r.max_per_day, "
                         "x.budget_units, x.actual_units FROM assignments x JOIN activities a ON a.id=x.activity_id "
                         "JOIN resources r ON r.id=x.resource_id WHERE a.project_id=?", (pid,))
        by_r, by_w = defaultdict(lambda: {"budget_units": 0.0, "actual_units": 0.0, "budget_cost": 0.0, "actual_cost": 0.0}), \
            defaultdict(lambda: {"budget_cost": 0.0, "actual_cost": 0.0, "n_activities": 0})
        tot = {"budget_cost": 0.0, "actual_cost": 0.0, "n_assignments": 0}
        seen_w = set()
        for x in rows:
            bc = float(x["budget_units"] or 0) * float(x["rate"] or 0)
            ac = float(x["actual_units"] or 0) * float(x["rate"] or 0)
            g = by_r[x["rcode"]]
            g["budget_units"] += float(x["budget_units"] or 0)
            g["actual_units"] += float(x["actual_units"] or 0)
            g["budget_cost"] += bc
            g["actual_cost"] += ac
            for wid in idx["parents"].get(x["wbs_id"], []) if x["wbs_id"] else []:
                by_w[wid]["budget_cost"] += bc
                by_w[wid]["actual_cost"] += ac
                if (wid, x["acode"]) not in seen_w:
                    seen_w.add((wid, x["acode"]))
                    by_w[wid]["n_activities"] += 1
            tot["budget_cost"] += bc
            tot["actual_cost"] += ac
            tot["n_assignments"] += 1
        return {
            "total": {k: round(v, 2) for k, v in tot.items()},
            "by_resource": [{"resource": k, "rtype": next(x["rtype"] for x in rows if x["rcode"] == k),
                             "unit": next(x["unit"] for x in rows if x["rcode"] == k), **{a: round(b, 2) for a, b in v.items()}} for k, v in sorted(by_r.items())],
            "by_wbs": [{"wbs": wname[w][0], "name": wname[w][1], **{a: round(b, 2) for a, b in v.items()}} for w, v in by_w.items() if w in wname],
        }

    def resource_usage(self, project, resource=None) -> dict:
        pid = self._project(project)["id"]
        rows = self._all("SELECT a.id, a.code acode, a.early_start, a.early_finish, a.calendar_id, r.code rcode, r.name rname, r.max_per_day, r.unit, x.budget_units "
                         "FROM assignments x JOIN activities a ON a.id=x.activity_id JOIN resources r ON r.id=x.resource_id WHERE a.project_id=?", (pid,))
        if resource:
            rrow = self._resource_row(pid, resource)
            rows = [x for x in rows if x["rcode"] == rrow["code"]]
        pcal = self._project_calendar(pid)
        per_day_total = defaultdict(float)
        per_day_res = defaultdict(lambda: defaultdict(float))
        for x in rows:
            s, f = opt_date(x["early_start"]), opt_date(x["early_finish"])
            if not s or not f or not x["budget_units"]:
                continue
            cal = self._calendar_obj(x["calendar_id"]) if x["calendar_id"] else pcal
            days = max(1, cal.workdays_between(s, f))
            per = float(x["budget_units"]) / days
            for d in cal.workdays(s, f):
                per_day_total[d] += per
                per_day_res[x["rcode"]][d] += per
        weeks = sorted({d - timedelta(days=d.weekday()) for d in per_day_total})
        weekly = [{"week": iso(w), "units": round(sum(v for d, v in per_day_total.items() if w <= d < w + timedelta(days=7)), 1)} for w in weeks]
        overload = []
        maxes = {x["rcode"]: (x["max_per_day"], x["unit"]) for x in rows}
        for rc, days in per_day_res.items():
            mx = maxes.get(rc, (None, None))[0]
            if mx:
                overload.extend({"resource": rc, "date": iso(d), "units": round(v, 1), "max_per_day": mx} for d, v in sorted(days.items()) if v > mx + 1e-9)
        return {"weekly": weekly, "over_allocation": overload[:200], "n_over_allocation_days": len(overload)}

    # ------------------------------------------------------------------ gantt rows (shared by renderers)
    def gantt_rows(self, project, baseline=None) -> dict:
        p = self._project(project)
        pid = p["id"]
        idx = self._wbs_index(pid)
        acts = self._all("SELECT * FROM activities WHERE project_id=?", (pid,))
        by_wbs = defaultdict(list)
        for a in acts:
            by_wbs[a["wbs_id"]].append(a)
        for k in by_wbs:
            by_wbs[k].sort(key=lambda r: (r["sort_order"] or 0, _nat_key(r["code"])))
        pcal = self._project_calendar(pid)
        preds, succs = self._logic_maps(pid)
        cal_name = {c["id"]: c["name"] for c in self._all("SELECT id, name FROM calendars WHERE project_id=?", (pid,))}
        bl = self._baseline_map(pid, baseline) if baseline else {}
        bl_fin = max((opt_date(b["planned_finish"]) for b in bl.values()), default=None)
        rows = []

        def group_of(wid):
            g = list(by_wbs.get(wid, []))
            for w, ch in idx["parents"].items():
                if len(ch) >= 2 and wid in ch[:-1]:
                    g.extend(by_wbs.get(w, []))
            return g

        def wbs_row(code, name, level, group, wid=None):
            s = min((opt_date(a["early_start"]) for a in group if a["early_start"]), default=None)
            f = max((opt_date(a["early_finish"]) for a in group if a["early_finish"]), default=None)
            return {"kind": "wbs", "id": wid, "code": code, "name": name, "level": level, "n_activities": len(group),
                    "start": iso(s), "finish": iso(f),
                    "duration": (pcal.workdays_between(s, f) if s and f and s <= f else None),
                    "pct": self._pct(group) if group else 0.0, "critical": any(a["is_critical"] for a in group),
                    "total_float": min((a["total_float"] for a in group if a["total_float"] is not None), default=None)}

        for r, level in idx["order"]:
            rows.append(wbs_row(r["code"], r["name"], level, group_of(r["id"]), r["id"]))
            for a in by_wbs.get(r["id"], []):
                d = self._activity_dict(a, level + 1, preds.get(a["id"], []), succs.get(a["id"], []))
                d["wbs"] = r["code"]
                d["calendar"] = cal_name.get(a["calendar_id"])
                if a["id"] in bl:
                    d["baseline"] = {"start": bl[a["id"]]["planned_start"], "finish": bl[a["id"]]["planned_finish"], "pct": bl[a["id"]]["pct_complete"]}
                rows.append(d)
        if by_wbs.get(None):
            rows.append(wbs_row("", "(No WBS)", 0, by_wbs[None]))
            for a in by_wbs[None]:
                d = self._activity_dict(a, 1, preds.get(a["id"], []), succs.get(a["id"], []))
                d["wbs"] = None
                d["calendar"] = cal_name.get(a["calendar_id"])
                rows.append(d)
        summ = self._project_summary(p)
        summ["baseline"] = baseline if baseline else None
        summ["baseline_finish"] = iso(bl_fin) if bl_fin else None
        return {"project": summ, "rows": rows}

    # ------------------------------------------------------------------ output paths
    def _out_path(self, project, suffix, ext) -> Path:
        p = self._project(project)
        d = self.output_dir / _slug(p["name"])
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{_slug(p['name'])}_{suffix}_{datetime.now().strftime('%Y%m%d-%H%M')}.{ext}"

    def gantt(self, project, fmt="png", baseline=None, show_logic=False, path=None, weeks_ahead=None) -> dict:
        data = self.gantt_rows(project, baseline=baseline)
        out = {}
        if fmt in ("png", "both"):
            from .gantt import render_png
            out["png"] = str(render_png(data, path or self._out_path(project, "gantt", "png"), show_logic=show_logic))
        if fmt in ("html", "both"):
            from .html_report import render_html
            out["html"] = str(render_html(data, path or self._out_path(project, "gantt", "html"), show_logic=show_logic,
                                          compare=(self.baseline_compare(project, baseline) if baseline else None)))
        if not out:
            raise PMError(f"fmt must be png, html or both (got {fmt!r})")
        return out

    # ------------------------------------------------------------------ import / export
    def export(self, project, fmt="xlsx", path=None, **opts) -> dict:
        """fmt: xlsx | csv | json | mspdi | pdf. pdf takes the options of pdf_report.export_pdf (baseline, logic, doc_no,
        rev, draft, customer, prepared_by, notes, issued)."""
        p = self._project(project)
        fmt = str(fmt or "xlsx").lower()
        if fmt not in EXPORT_FORMATS:
            raise PMError(f"format must be one of {EXPORT_FORMATS}")
        if fmt == "json":
            return self.export_json(p, path)
        if fmt == "pdf":
            from .pdf_report import export_pdf
            return export_pdf(self, p, path, **opts)
        if fmt == "mspdi":
            from .mspdi import export_mspdi
            out = path or self._out_path(p["id"], "schedule", "xml")
            export_mspdi(self, p["id"], out)
            return {"format": "mspdi", "path": str(out), "n_activities": self._one("SELECT COUNT(*) n FROM activities WHERE project_id=?", (p["id"],))["n"]}
        data = self.gantt_rows(p["id"])
        acts = [r for r in data["rows"] if r["kind"] == "activity"]
        out = path or self._out_path(p["id"], "schedule", fmt)
        if fmt == "xlsx":
            from .io_xlsx import export_xlsx
            export_xlsx(data, out, self)
        else:
            with open(out, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["id", "name", "wbs", "duration", "type", "status", "pct", "predecessors", "constraint_type", "constraint_date",
                            "responsible", "notes", "calendar", "start", "finish", "total_float", "critical", "actual_start", "actual_finish"])
                for r in acts:
                    ct = (r["constraint"] or "").split(" ", 1)
                    w.writerow([r["code"], r["name"], r.get("wbs") or "", r["duration"], r["type"], r["status"], r["pct"], r["predecessors"],
                                ct[0] if ct and ct[0] else "", ct[1] if len(ct) > 1 else "", r["responsible"] or "", r["notes"] or "",
                                r.get("calendar") or "", r["start"], r["finish"], r["total_float"], "Y" if r["critical"] else "",
                                r.get("actual_start") or "", r.get("actual_finish") or ""])
        return {"format": fmt, "path": str(out), "n_activities": len(acts)}

    def export_json(self, project, path=None) -> dict:
        p = self._project(project)
        pid = p["id"]
        dump = {
            "format": "pmsched/json", "version": 1, "exported_at": _now(),
            "project": {k: v for k, v in p.items()},
            "calendars": [self.calendar_get(c["id"]) for c in self.list_calendars(pid)],
            "wbs": [{k: v for k, v in w.items()} for w in self._all("SELECT * FROM wbs WHERE project_id=? ORDER BY id", (pid,))],
            "activities": self._all("SELECT * FROM activities WHERE project_id=? ORDER BY id", (pid,)),
            "relations": self._all("SELECT pred_id, succ_id, rel_type, lag FROM relations WHERE project_id=? ORDER BY id", (pid,)),
            "resources": self.resource_list(pid),
            "assignments": self._all("SELECT * FROM assignments WHERE activity_id IN (SELECT id FROM activities WHERE project_id=?)", (pid,)),
            "baselines": [],
        }
        for b in self.baseline_list(pid):
            bm = self._baseline_map(pid, b["name"])
            dump["baselines"].append({"name": b["name"], "created_at": b["created_at"], "data_date": b["data_date"],
                                      "activities": [{"code": v["code"], "planned_start": v["planned_start"], "planned_finish": v["planned_finish"],
                                                      "duration": v["duration"], "total_float": v["total_float"], "pct_complete": v["pct_complete"]} for v in bm.values()]})
        out = Path(path or self._out_path(pid, "backup", "json"))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(dump, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        return {"format": "json", "path": str(out), "n_activities": len(dump["activities"])}

    def import_file(self, path, project=None, mode="replace", fmt=None, name=None, schedule=True) -> dict:
        path = Path(path)
        if not path.exists():
            raise PMError(f"file not found: {path}")
        fmt = (fmt or path.suffix.lstrip(".")).lower()
        if fmt in ("xml", "mspdi", "mpp"):
            from .mspdi import import_mspdi
            return import_mspdi(self, path, project=project, name=name, mode=mode, schedule=schedule)
        if fmt == "json":
            res = self.import_json(path, name=name or project, replace=(project is not None))
        else:
            rows = self._read_table(path, fmt)
            res = self.import_rows(project, rows, mode=mode, name=name)
        if schedule and self._one("SELECT COUNT(*) n FROM activities WHERE project_id=?", (res["project_id"],))["n"]:
            try:
                log = self.schedule(res["project_id"])
                res["schedule"] = {k: log[k] for k in ("start", "finish", "critical", "duration_workdays", "n_negative_float") if k in log}
            except (PMError, ValueError) as e:
                res["schedule_error"] = str(e)
        return res

    @staticmethod
    def _read_table(path, fmt) -> list:
        if fmt in ("xlsx", "xlsm"):
            from openpyxl import load_workbook
            wb = load_workbook(str(path), read_only=True, data_only=True)
            ws = wb.worksheets[0]
            it = ws.iter_rows(values_only=True)
            header = [str(h).strip().lower() if h is not None else "" for h in next(it)]
            out = []
            for r in it:
                if all(v is None for v in r):
                    continue
                out.append({header[i]: r[i] for i in range(min(len(header), len(r))) if header[i]})
            return out
        with open(path, newline="", encoding="utf-8-sig") as fh:
            return [{(k or "").strip().lower(): v for k, v in r.items()} for r in csv.DictReader(fh)]

    _HEADER_ALIASES = {
        "id": ("id", "code", "activity_id", "activity id", "activity code", "act id", "p6_id", "p6 id", "task id", "task_id"),
        "name": ("name", "activity", "activity name", "description", "task", "title", "activity_name"),
        "wbs": ("wbs", "wbs_code", "wbs code", "group", "phase", "discipline", "category"),
        "duration": ("duration", "dur", "days", "original duration", "od", "duration_days"),
        "predecessors": ("predecessors", "predecessor", "preds", "pred", "logic", "links", "ties", "predecessor(s)", "predecessors "),
        "type": ("type", "activity type", "activity_type"),
        "status": ("status", "state"),
        "pct": ("pct", "%", "percent", "percent_complete", "progress", "% complete", "complete", "percent complete"),
        "remaining": ("remaining", "remaining_duration", "rd", "remain", "remaining duration"),
        "constraint_type": ("constraint_type", "constraint", "constraint type"),
        "constraint_date": ("constraint_date", "constraint date"),
        "responsible": ("responsible", "owner", "assignee", "by"),
        "notes": ("notes", "note", "remark", "remarks", "comment", "comments"),
        "calendar": ("calendar", "cal"),
        "weight": ("weight", "wt"),
        "actual_start": ("actual_start", "actual start", "started"),
        "actual_finish": ("actual_finish", "actual finish", "finished"),
        "sort_order": ("sort_order", "sort order", "seq", "sequence", "no", "row"),
    }

    def import_rows(self, project, rows, mode="replace", name=None) -> dict:
        """Create activities from table rows (csv/xlsx). Requires columns id + name; wbs nodes are auto-created."""
        canon = {alias: k for k, aliases in self._HEADER_ALIASES.items() for alias in aliases}
        recs, errors = [], []
        for i, raw in enumerate(rows, start=2):
            r = {canon.get((k or "").strip(), k): v for k, v in raw.items()}
            code = r.get("id")
            if code is None or str(code).strip() == "":
                if any(v not in (None, "") for v in r.values()):
                    errors.append({"row": i, "error": "missing id"})
                continue
            recs.append((i, r, str(code).strip()))
        if not recs:
            raise PMError(f"no usable rows found (need an 'id' column); errors: {errors[:5]}")
        if project is None:
            starts = []
            for _, r, _ in recs:
                try:
                    if r.get("start") not in (None, ""):
                        starts.append(to_date(str(r["start"])[:10]))
                except ValueError:
                    pass
            project = self.create_project(name or "Imported schedule", plan_start=min(starts) if starts else None)["id"]
        p = self._project(project)
        pid = p["id"]
        if mode == "replace":
            self._run("DELETE FROM activities WHERE project_id=?", (pid,))
        existing = {r["code"].lower(): r for r in self._all("SELECT id, code FROM activities WHERE project_id=?", (pid,))}
        created = updated = 0
        cal_names = {c["name"].lower() for c in self.list_calendars(pid)}
        for i, r, code in recs:
            fields = {"name": str(r.get("name") or code)}
            try:
                if r.get("wbs") not in (None, ""):
                    fields["wbs"] = str(r["wbs"]).strip()
                    fields["auto_wbs"] = True
                if r.get("duration") not in (None, ""):
                    fields["duration"] = float(r["duration"])
                if r.get("type") not in (None, ""):
                    fields["type"] = str(r["type"])
                if r.get("calendar") not in (None, ""):
                    cal = str(r["calendar"]).strip()
                    if cal.lower() not in cal_names:
                        self.upsert_calendar(pid, cal)
                        cal_names.add(cal.lower())
                    fields["calendar"] = cal
                if r.get("constraint_type") not in (None, "") or r.get("constraint_date") not in (None, ""):
                    fields["constraint_type"] = r.get("constraint_type") or "start_on_or_after"
                    fields["constraint_date"] = r.get("constraint_date")
                for k in ("responsible", "notes", "weight", "sort_order"):
                    if r.get(k) not in (None, ""):
                        fields[k] = r[k]
                for k in ("pct", "remaining", "status", "actual_start", "actual_finish"):
                    if r.get(k) not in (None, ""):
                        fields[k] = r[k]
                if ("pct" in fields or "status" in fields) and "actual_start" not in fields and r.get("start") not in (None, ""):
                    fields["actual_start"] = str(r["start"])[:10]
                if code.lower() in existing:
                    self.update_activity(pid, existing[code.lower()]["id"], **fields)
                    updated += 1
                else:
                    self.add_activity(pid, code, **fields)
                    created += 1
            except (PMError, ValueError) as e:
                errors.append({"row": i, "id": code, "error": str(e)})
        links = 0
        for i, r, code in recs:
            spec = r.get("predecessors")
            if spec in (None, ""):
                continue
            for part in re.split(r"[;\n,]+", str(spec)):
                part = part.strip()
                if not part:
                    continue
                try:
                    self.add_logic(pid, part, code)
                    links += 1
                except (PMError, ValueError) as e:
                    errors.append({"row": i, "id": code, "predecessor": part, "error": str(e)})
        return {"project": p["name"], "project_id": pid, "mode": mode, "created": created, "updated": updated,
                "links": links, "errors": errors[:50], "n_errors": len(errors)}

    def import_json(self, path, name=None, replace=True) -> dict:
        dump = json.loads(Path(path).read_text(encoding="utf-8"))
        if dump.get("format") != "pmsched/json":
            raise PMError("not a pmsched JSON export")
        src = dump["project"]
        target_name = name or src["name"]
        existing = self._one("SELECT * FROM projects WHERE name=? COLLATE NOCASE", (target_name,))
        if existing and not replace:
            raise PMError(f"project {target_name!r} exists")
        if existing:
            self._run("DELETE FROM projects WHERE id=?", (existing["id"],))
        ts = _now()
        pid = self._insert("projects", {"name": target_name, "description": src.get("description") or "", "plan_start": src["plan_start"],
                                        "must_finish_by": src.get("must_finish_by"), "data_date": src.get("data_date") or src["plan_start"],
                                        "status": src.get("status") or "planned", "critical_method": src.get("critical_method") or "longest_path",
                                        "created_at": ts, "updated_at": ts})
        cal_ids = {}
        for c in dump["calendars"]:
            cal_ids[str(c["id"])] = self._insert("calendars", {"project_id": pid, "name": c["name"], "week_mask": c["week_mask"],
                                                                 "holidays": json.dumps(c.get("holidays") or []), "exception_workdays": json.dumps(c.get("exception_workdays") or [])})
        if not cal_ids:
            cal_ids["x"] = self._insert("calendars", {"project_id": pid, "name": "Standard", "week_mask": "1111100", "holidays": "[]", "exception_workdays": "[]"})
        self._update("projects", pid, {"default_calendar_id": cal_ids.get(str(src.get("default_calendar_id")), next(iter(cal_ids.values())))})
        wbs_ids, old2new_act = {}, {}
        for w in sorted(dump["wbs"], key=lambda w: w["id"]):
            wbs_ids[str(w["id"])] = self._insert("wbs", {"project_id": pid, "code": w["code"], "name": w["name"], "parent_id": wbs_ids.get(str(w["parent_id"])) if w["parent_id"] else None, "sort_order": w["sort_order"]})
        for a in dump["activities"]:
            nid = self._insert("activities", {"project_id": pid, "wbs_id": wbs_ids.get(str(a["wbs_id"])) if a["wbs_id"] else None,
                                              "code": a["code"], "name": a["name"], "type": a["type"], "status": a["status"], "duration": a["duration"],
                                              "remaining_duration": a["remaining_duration"], "pct_complete": a["pct_complete"], "pct_type": a.get("pct_type") or "duration",
                                              "actual_start": a["actual_start"], "actual_finish": a["actual_finish"],
                                              "calendar_id": cal_ids.get(str(a["calendar_id"])) if a["calendar_id"] else None,
                                              "constraint_type": a["constraint_type"], "constraint_date": a["constraint_date"], "responsible": a["responsible"],
                                              "notes": a.get("notes") or "", "weight": a["weight"], "sort_order": a["sort_order"] or 0, "created_at": ts, "updated_at": ts})
            old2new_act[str(a["id"])] = nid
        n_rel = 0
        for r in dump["relations"]:
            if str(r["pred_id"]) in old2new_act and str(r["succ_id"]) in old2new_act:
                self._insert("relations", {"project_id": pid, "pred_id": old2new_act[str(r["pred_id"])], "succ_id": old2new_act[str(r["succ_id"])], "rel_type": r["rel_type"], "lag": r["lag"]})
                n_rel += 1
        res_ids = {}
        for r in dump.get("resources", []):
            res_ids[str(r["id"])] = self._insert("resources", {"project_id": pid, "code": r.get("code"), "name": r["name"], "rtype": r.get("rtype") or "labor", "unit": r.get("unit") or "h", "max_per_day": r.get("max_per_day"), "rate": r.get("rate") or 0})
        for x in dump.get("assignments", []):
            if str(x["activity_id"]) in old2new_act and str(x["resource_id"]) in res_ids:
                self._insert("assignments", {"activity_id": old2new_act[str(x["activity_id"])], "resource_id": res_ids[str(x["resource_id"])], "budget_units": x.get("budget_units") or 0, "actual_units": x.get("actual_units") or 0})
        for b in dump.get("baselines", []):
            bid = self._insert("baselines", {"project_id": pid, "name": b["name"], "created_at": b.get("created_at") or ts, "data_date": b.get("data_date")})
            codes = {a["code"]: a["id"] for a in dump["activities"]}
            for ba in b.get("activities", []):
                old = codes.get(ba["code"])
                if old is not None:
                    self._insert("baseline_activities", {"baseline_id": bid, "activity_id": old2new_act[str(old)], "code": ba["code"],
                                                         "planned_start": ba["planned_start"], "planned_finish": ba["planned_finish"], "duration": ba["duration"],
                                                         "total_float": ba["total_float"], "pct_complete": ba["pct_complete"]})
        self._cal_cache.clear()
        return {"project": target_name, "project_id": pid, "n_activities": len(old2new_act), "n_relations": n_rel,
                "n_wbs": len(wbs_ids), "n_baselines": len(dump.get("baselines", []))}
