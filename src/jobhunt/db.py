"""Estado único en SQLite."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS companies (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  norm_name TEXT NOT NULL UNIQUE,
  segment INTEGER,
  ats TEXT,
  slug TEXT,
  domain TEXT,
  status TEXT NOT NULL DEFAULT 'proposed',   -- active | proposed | rejected | unlisted (sin portal público)
  origin TEXT,
  note TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY,
  dedup_key TEXT NOT NULL UNIQUE,
  company TEXT NOT NULL,
  company_norm TEXT NOT NULL,
  title TEXT NOT NULL,
  location TEXT,
  remote INTEGER,
  url TEXT,
  apply_url TEXT,
  ats TEXT,
  description TEXT,
  posted_at TEXT,
  sources TEXT NOT NULL DEFAULT '[]',
  primary_source TEXT,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  missing_runs INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'new',
  state_reason TEXT,
  segment INTEGER,
  flags TEXT NOT NULL DEFAULT '[]',
  extra TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_jobs_state ON jobs(state);
CREATE INDEX IF NOT EXISTS ix_jobs_company ON jobs(company_norm);

CREATE TABLE IF NOT EXISTS job_sightings (
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  source TEXT NOT NULL,
  source_id TEXT NOT NULL,
  scope TEXT,                      -- p.ej. slug del board o id del hilo de HN
  last_run_id INTEGER,
  PRIMARY KEY (source, source_id)
);

CREATE TABLE IF NOT EXISTS job_events (
  id INTEGER PRIMARY KEY,
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  from_state TEXT,
  to_state TEXT NOT NULL,
  reason TEXT,
  at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scores (
  job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
  score INTEGER NOT NULL,
  justification TEXT,
  matches TEXT,
  gaps TEXT,
  model TEXT,
  at TEXT NOT NULL,
  profile_hash TEXT,               -- perfil con el que se puntuó: si cambia, se vuelve a puntuar
  desc_hash TEXT                   -- descripción con la que se puntuó: si cambia el aviso, también
);

CREATE TABLE IF NOT EXISTS contacts (
  id INTEGER PRIMARY KEY,
  job_id INTEGER REFERENCES jobs(id),
  company_norm TEXT NOT NULL,
  kind TEXT NOT NULL,              -- referral | hiring
  name TEXT,
  role TEXT,
  email TEXT,
  email_status TEXT,               -- published | verified | unverified
  origin TEXT,
  profile_url TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS materials (
  id INTEGER PRIMARY KEY,
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  kind TEXT NOT NULL,              -- cv | answers | email | linkedin_referral | linkedin_note | followup
  content TEXT,
  path TEXT,
  judge_ok INTEGER,
  judge_notes TEXT,
  attempts INTEGER NOT NULL DEFAULT 1,
  target TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deliveries (
  id INTEGER PRIMARY KEY,
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  company_norm TEXT NOT NULL,
  channel TEXT NOT NULL,           -- ats | email | followup
  status TEXT NOT NULL,            -- sent | shadow | uncertain | failed
  recipient TEXT,
  payload TEXT,
  thread_id TEXT,
  screenshot TEXT,
  reason TEXT,
  at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS open_tabs (       -- formularios que quedaron abiertos en Chrome para el candidato
  job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
  target_id TEXT NOT NULL,
  url TEXT,
  opened_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS manual_queue (
  id INTEGER PRIMARY KEY,
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  channel TEXT NOT NULL,
  reason TEXT NOT NULL,
  link TEXT,
  details TEXT,
  resolved INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS connections (
  id INTEGER PRIMARY KEY,
  first_name TEXT,
  last_name TEXT,
  profile_url TEXT UNIQUE,
  email TEXT,
  company TEXT,
  company_norm TEXT,
  position TEXT,
  connected_on TEXT
);
CREATE INDEX IF NOT EXISTS ix_connections_company ON connections(company_norm);

CREATE TABLE IF NOT EXISTS llm_costs (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL,
  model TEXT NOT NULL,
  purpose TEXT,
  input_tokens INTEGER,
  output_tokens INTEGER,
  cost_usd REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  stats TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS source_runs (
  run_id INTEGER NOT NULL REFERENCES runs(id),
  source TEXT NOT NULL,
  fetched INTEGER NOT NULL DEFAULT 0,
  error TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(scores)")}
    for col in ("profile_hash", "desc_hash"):
        if col not in cols:   # bases creadas antes de que existieran estas columnas
            conn.execute(f"ALTER TABLE scores ADD COLUMN {col} TEXT")
    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    conn.commit()


def dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def loads(s: str | None, default: Any = None) -> Any:
    if not s:
        return default
    return json.loads(s)


def table_names(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]


def rows(conn: sqlite3.Connection, sql: str, params: Iterable[Any] = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, tuple(params))]
