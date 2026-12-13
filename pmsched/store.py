"""SQLite persistence: schema and connection factory."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(
  id INTEGER PRIMARY KEY,
  name TEXT UNIQUE NOT NULL,
  description TEXT DEFAULT '',
  plan_start TEXT NOT NULL,
  must_finish_by TEXT,
  data_date TEXT,
  status TEXT DEFAULT 'planned',
  critical_method TEXT DEFAULT 'longest_path',
  default_calendar_id INTEGER,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS calendars(
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  week_mask TEXT NOT NULL DEFAULT '1111100',
  holidays TEXT DEFAULT '[]',
  exception_workdays TEXT DEFAULT '[]',
  UNIQUE(project_id, name)
);
CREATE TABLE IF NOT EXISTS wbs(
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  code TEXT NOT NULL,
  name TEXT NOT NULL,
  parent_id INTEGER REFERENCES wbs(id) ON DELETE CASCADE,
  sort_order INTEGER DEFAULT 0,
  UNIQUE(project_id, code)
);
CREATE TABLE IF NOT EXISTS activities(
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  wbs_id INTEGER REFERENCES wbs(id) ON DELETE SET NULL,
  code TEXT NOT NULL,
  name TEXT NOT NULL,
  type TEXT DEFAULT 'task',
  status TEXT DEFAULT 'not_started',
  duration REAL DEFAULT 1,
  remaining_duration REAL,
  pct_complete REAL DEFAULT 0,
  pct_type TEXT DEFAULT 'duration',
  actual_start TEXT,
  actual_finish TEXT,
  calendar_id INTEGER REFERENCES calendars(id),
  constraint_type TEXT,
  constraint_date TEXT,
  responsible TEXT,
  notes TEXT DEFAULT '',
  weight REAL,
  sort_order INTEGER DEFAULT 0,
  created_at TEXT,
  updated_at TEXT,
  early_start TEXT, early_finish TEXT, late_start TEXT, late_finish TEXT,
  total_float REAL, free_float REAL, is_critical INTEGER DEFAULT 0, scheduled_at TEXT,
  UNIQUE(project_id, code)
);
CREATE INDEX IF NOT EXISTS idx_act_project ON activities(project_id);
CREATE TABLE IF NOT EXISTS relations(
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  pred_id INTEGER NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
  succ_id INTEGER NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
  rel_type TEXT NOT NULL DEFAULT 'FS',
  lag REAL NOT NULL DEFAULT 0,
  created_at TEXT,
  UNIQUE(pred_id, succ_id, rel_type)
);
CREATE TABLE IF NOT EXISTS resources(
  id INTEGER PRIMARY KEY,
  project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
  code TEXT,
  name TEXT NOT NULL,
  rtype TEXT DEFAULT 'labor',
  unit TEXT DEFAULT 'h',
  max_per_day REAL,
  rate REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS assignments(
  id INTEGER PRIMARY KEY,
  activity_id INTEGER NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
  resource_id INTEGER NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
  budget_units REAL DEFAULT 0,
  actual_units REAL DEFAULT 0,
  UNIQUE(activity_id, resource_id)
);
CREATE TABLE IF NOT EXISTS baselines(
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  created_at TEXT,
  data_date TEXT,
  UNIQUE(project_id, name)
);
CREATE TABLE IF NOT EXISTS baseline_activities(
  baseline_id INTEGER NOT NULL REFERENCES baselines(id) ON DELETE CASCADE,
  activity_id INTEGER NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
  code TEXT, name TEXT, wbs_code TEXT, duration REAL,
  planned_start TEXT, planned_finish TEXT, total_float REAL, pct_complete REAL,
  PRIMARY KEY(baseline_id, activity_id)
);
"""


def connect(db_path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15, detect_types=0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn
