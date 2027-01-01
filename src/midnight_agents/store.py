"""The SQLite database behind the timeline."""
from __future__ import annotations

import contextlib
import fcntl
import json
import re
import sqlite3
import time

from .snapshots import data_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  root TEXT NOT NULL,
  transcript TEXT,
  title TEXT,
  started_at REAL NOT NULL,
  ended_at REAL,
  start_tree TEXT NOT NULL,
  head_tree TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS redirects (
  session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
  ticket TEXT NOT NULL,
  message TEXT NOT NULL,
  status TEXT NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS steps (
  id INTEGER PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('prompt','tool','outside','rewind')),
  tool TEXT,
  tool_use_id TEXT,
  agent_id TEXT,
  summary TEXT NOT NULL DEFAULT '',
  input TEXT,
  output TEXT,
  state TEXT NOT NULL CHECK (state IN ('running','ok','failed','stopped')),
  started_at REAL NOT NULL,
  ended_at REAL,
  tree_before TEXT NOT NULL,
  tree_after TEXT NOT NULL,
  UNIQUE (session_id, seq)
);
CREATE UNIQUE INDEX IF NOT EXISTS steps_tool_use ON steps(session_id, tool_use_id)
  WHERE tool_use_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS files (
  step_id INTEGER NOT NULL REFERENCES steps(id) ON DELETE CASCADE,
  path TEXT NOT NULL,
  status TEXT NOT NULL,
  added INTEGER NOT NULL,
  removed INTEGER NOT NULL,
  PRIMARY KEY (step_id, path)
);
CREATE INDEX IF NOT EXISTS files_path ON files(path);
CREATE TABLE IF NOT EXISTS test_runs (
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  tree TEXT NOT NULL,
  command TEXT NOT NULL,
  passed INTEGER NOT NULL,
  seconds REAL NOT NULL,
  output TEXT NOT NULL,
  ran_at REAL NOT NULL,
  PRIMARY KEY (session_id, tree, command)
);
"""

# Raise this when blame starts running tests differently, so old results are not reused.
TEST_RUNNER = 1

# Steps are numbered when they finish. Until then they sort last, under a placeholder number.
UNFINISHED = 1_000_000_000
NEXT = f"(SELECT COALESCE(MAX(seq), 0) + 1 FROM steps WHERE session_id = ? AND seq < {UNFINISHED})"

MAX_TEXT = 8000
SECRETS = re.compile(
    r"sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|AKIA[0-9A-Z]{16}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]+"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S)
NAMED_SECRET = re.compile(
    r"(?i)((?:api[_-]?key|secret|token|password|passwd)[\"']?\s*[=:]\s*[\"']?)([^\s\"',;]{8,})")


def redact(text: str) -> str:
    return NAMED_SECRET.sub(r"\1[hidden]", SECRETS.sub("[hidden]", text))


def clean(value) -> str:
    """Text for the database: likely secrets hidden, long output cut."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = redact(text)
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + f"\n… {len(text) - MAX_TEXT:,} more characters not kept"
    return text


@contextlib.contextmanager
def storage_lock(exclusive=False):
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (folder / "storage.lock").open("a") as lock:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(lock, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Midnight storage is busy. Stop recording and try again.") from None
        yield folder


@contextlib.contextmanager
def connect(timeout=20):
    with storage_lock() as folder, contextlib.closing(sqlite3.connect(folder / "midnight.db", timeout=timeout)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(SCHEMA)
        if db.execute("PRAGMA user_version").fetchone()[0] < TEST_RUNNER:
            with db:
                db.execute("DELETE FROM test_runs")
                db.execute(f"PRAGMA user_version = {TEST_RUNNER}")
        with db:
            yield db


def add_step(db, session_id: str, kind: str, before: str, after: str, *, tool=None, tool_use_id=None,
             agent_id=None, summary="", input=None, output=None, state="ok") -> int:
    now = time.time()
    number = NEXT if state != "running" else (
        f"(SELECT MAX(COALESCE(MAX(seq), 0) + 1, {UNFINISHED}) FROM steps WHERE session_id = ?)")
    return db.execute(
        f"""INSERT INTO steps (session_id, seq, kind, tool, tool_use_id, agent_id, summary, input, output,
                              state, started_at, ended_at, tree_before, tree_after)
           VALUES (?, {number}, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (session_id, session_id, kind, tool, tool_use_id, agent_id, clean(summary)[:300],
         None if input is None else clean(input), None if output is None else clean(output),
         state, now, None if state == "running" else now, before, after),
    ).lastrowid


def deny_tool(db, session_id: str, tool_id: str, message: str) -> None:
    # A denied tool may never produce a PostToolUse event.
    db.execute(f"""UPDATE steps SET state = 'stopped', ended_at = ?, output = ?, seq = {NEXT}
                   WHERE session_id = ? AND tool_use_id = ? AND state = 'running'""",
               (time.time(), clean(message), session_id, session_id, tool_id))


def add_files(db, step_id: int, changes, counts) -> None:
    db.executemany(
        "INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?)",
        [(step_id, c.path, c.status, *counts.get(c.path, (0, 0))) for c in changes])


def session(db, prefix: str | None = None, root: str | None = None):
    """A session by id prefix, or the latest one."""
    if prefix:
        exact = db.execute("SELECT * FROM sessions WHERE id = ?", (prefix,)).fetchone()
        if exact:
            return exact
        rows = db.execute("SELECT * FROM sessions WHERE substr(id, 1, ?) = ?", (len(prefix), prefix)).fetchall()
        if len(rows) > 1:
            raise LookupError(f"More than one session starts with {prefix}.")
    else:
        where, args = ("WHERE root = ?", (root,)) if root else ("", ())
        rows = db.execute(f"SELECT * FROM sessions {where} ORDER BY started_at DESC LIMIT 1", args).fetchall()
    if not rows:
        raise LookupError("No recorded session found." if not prefix else f"No session starts with {prefix}.")
    return rows[0]


def steps(db, session_id: str):
    return db.execute("SELECT * FROM steps WHERE session_id = ? ORDER BY seq", (session_id,)).fetchall()


def step(db, session_id: str, seq: int):
    row = db.execute("SELECT * FROM steps WHERE session_id = ? AND seq = ?", (session_id, seq)).fetchone()
    if row is None:
        raise LookupError(f"This session has no step {seq}.")
    return row
