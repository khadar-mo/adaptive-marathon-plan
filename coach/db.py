"""One private SQLite file for everything: runs, races, sessions, check-ins."""
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS strava_runs (
    id INTEGER PRIMARY KEY, name TEXT, sport_type TEXT, start_utc TEXT, start_local TEXT NOT NULL,
    local_date TEXT NOT NULL, distance_m REAL NOT NULL, moving_s REAL, elapsed_s REAL, elevation_m REAL,
    avg_hr REAL, is_race INTEGER NOT NULL DEFAULT 0, detail_at TEXT, raw TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS strava_runs_date ON strava_runs(local_date);
CREATE TABLE IF NOT EXISTS strava_best_efforts (
    run_id INTEGER NOT NULL REFERENCES strava_runs(id) ON DELETE CASCADE, name TEXT NOT NULL,
    distance_m REAL NOT NULL, elapsed_s REAL NOT NULL, PRIMARY KEY (run_id, name)
);
CREATE TABLE IF NOT EXISTS garmin_runs (
    id TEXT PRIMARY KEY, source TEXT NOT NULL DEFAULT 'garmin', name TEXT, start_local TEXT NOT NULL,
    local_date TEXT NOT NULL, distance_m REAL NOT NULL, moving_s REAL, avg_hr REAL, raw TEXT
);
CREATE TABLE IF NOT EXISTS sync_log (
    id INTEGER PRIMARY KEY, source TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
    state TEXT NOT NULL, detail TEXT, added INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS races (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, race_date TEXT NOT NULL, goal_s INTEGER NOT NULL,
    runs_per_week INTEGER, long_run_day INTEGER NOT NULL DEFAULT 6, peak_km REAL,
    active INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS weeks (
    race_id INTEGER NOT NULL REFERENCES races(id) ON DELETE CASCADE, week_start TEXT NOT NULL,
    days TEXT, runs INTEGER, total_km REAL, materialised INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (race_id, week_start)
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY, race_id INTEGER NOT NULL REFERENCES races(id) ON DELETE CASCADE,
    week_start TEXT NOT NULL, day TEXT NOT NULL, sport TEXT NOT NULL, kind TEXT NOT NULL, km REAL NOT NULL,
    spec TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'planned', feel TEXT, note TEXT,
    edited INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS sessions_week ON sessions(race_id, week_start);
CREATE TABLE IF NOT EXISTS checkins (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, from_date TEXT NOT NULL, to_date TEXT NOT NULL,
    note TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, race_id INTEGER NOT NULL REFERENCES races(id) ON DELETE CASCADE,
    name TEXT NOT NULL, event_date TEXT NOT NULL, distance_m REAL NOT NULL, result_s REAL
);
"""
RACE_COLUMNS = {"approach": "TEXT NOT NULL DEFAULT 'standard'", "max_days": "INTEGER NOT NULL DEFAULT 6",
                "strength_per_week": "INTEGER NOT NULL DEFAULT 2", "plan_start": "TEXT"}
# What each week asked for when it was pinned (or last rebuilt), and the plan's level that week.
WEEK_COLUMNS = {"planned_km": "REAL", "level_km": "REAL", "pinned_on": "TEXT"}
RACE_FIELDS = ("name", "race_date", "goal_s", "long_run_day", "peak_km", "approach", "max_days", "strength_per_week")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_path():
    return Path(os.environ.get("PLAN_DB_PATH", "plan.sqlite3"))


@contextmanager
def connect(path):
    path = Path(path)
    if not path.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(SCHEMA)
        have = {row["name"] for row in db.execute("PRAGMA table_info(races)")}
        for column, definition in RACE_COLUMNS.items():
            if column not in have:
                db.execute(f"ALTER TABLE races ADD COLUMN {column} {definition}")
        have = {row["name"] for row in db.execute("PRAGMA table_info(weeks)")}
        for column, definition in WEEK_COLUMNS.items():
            if column not in have:
                db.execute(f"ALTER TABLE weeks ADD COLUMN {column} {definition}")
        # Plans made before plan_start existed began on the Monday of the week they were created.
        db.execute("UPDATE races SET plan_start = date(substr(created_at, 1, 10), '-6 days', 'weekday 1') "
                   "WHERE plan_start IS NULL")
        with db:
            yield db


# ---------------------------------------------------------------- races

def _race(row):
    if not row:
        return None
    race = {**dict(row), "race_date": date.fromisoformat(row["race_date"])}
    race["plan_start"] = date.fromisoformat(race["plan_start"]) if race.get("plan_start") else None
    return race


def races(db):
    return [_race(row) for row in db.execute("SELECT * FROM races ORDER BY race_date")]


def active_race(db):
    return _race(db.execute("SELECT * FROM races WHERE active=1").fetchone())


def get_race(db, race_id):
    return _race(db.execute("SELECT * FROM races WHERE id=?", (race_id,)).fetchone())


def save_race(db, race_id, values, plan_start=None):
    """Create (race_id None) or update a race. A new plan starts on `plan_start`, the Monday it was made."""
    row = {**values, "race_date": values["race_date"].isoformat()}
    if race_id is None:
        db.execute("UPDATE races SET active=0")
        start = (plan_start or date.today()).isoformat()
        return db.execute(f"INSERT INTO races ({', '.join(RACE_FIELDS)}, active, created_at, plan_start) VALUES "
                          f"({', '.join('?' * len(RACE_FIELDS))}, 1, ?, date(?, '-6 days', 'weekday 1'))",
                          (*(row[f] for f in RACE_FIELDS), now(), start)).lastrowid
    db.execute(f"UPDATE races SET {', '.join(f + '=?' for f in RACE_FIELDS)} WHERE id=?",
               (*(row[f] for f in RACE_FIELDS), race_id))
    return race_id


def activate_race(db, race_id):
    if get_race(db, race_id):
        db.execute("UPDATE races SET active = (id = ?)", (race_id,))


def delete_race(db, race_id):
    db.execute("DELETE FROM races WHERE id=?", (race_id,))
    if not active_race(db):
        db.execute("UPDATE races SET active=1 WHERE id=(SELECT id FROM races ORDER BY race_date DESC LIMIT 1)")


# ---------------------------------------------------------------- weeks and sessions

def week_rows(db, race_id):
    result = {}
    for row in db.execute("SELECT * FROM weeks WHERE race_id=?", (race_id,)):
        result[date.fromisoformat(row["week_start"])] = {
            "days": json.loads(row["days"]) if row["days"] is not None else None, "runs": row["runs"],
            "total_km": row["total_km"], "materialised": bool(row["materialised"]), "planned_km": row["planned_km"],
            "level_km": row["level_km"], "pinned_on": date.fromisoformat(row["pinned_on"]) if row["pinned_on"] else None}
    return result


def set_week(db, race_id, week_start, **fields):
    db.execute("INSERT OR IGNORE INTO weeks (race_id, week_start) VALUES (?,?)", (race_id, week_start.isoformat()))
    for name, value in fields.items():
        if name == "days" and value is not None:
            value = json.dumps(sorted(value))
        if name == "pinned_on" and value is not None:
            value = value.isoformat()
        db.execute(f"UPDATE weeks SET {name}=? WHERE race_id=? AND week_start=?", (value, race_id, week_start.isoformat()))


def _session(row):
    return {**json.loads(row["spec"]), "id": row["id"], "day": date.fromisoformat(row["day"]),
            "week_start": date.fromisoformat(row["week_start"]), "sport": row["sport"], "kind": row["kind"],
            "km": row["km"], "status": row["status"], "feel": row["feel"], "note": row["note"], "edited": bool(row["edited"])}


def sessions(db, race_id, week_start=None):
    if week_start is None:
        rows = db.execute("SELECT * FROM sessions WHERE race_id=? ORDER BY day, sport", (race_id,))
    else:
        rows = db.execute("SELECT * FROM sessions WHERE race_id=? AND week_start=? ORDER BY day, sport",
                          (race_id, week_start.isoformat()))
    return [_session(row) for row in rows]


def get_session(db, session_id):
    row = db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
    return _session(row) if row else None


def add_session(db, race_id, week_start, day, session, *, edited=False):
    spec = {k: v for k, v in session.items() if k not in ("id", "day", "week_start", "status", "feel", "note", "edited")}
    return db.execute("INSERT INTO sessions (race_id, week_start, day, sport, kind, km, spec, edited) VALUES (?,?,?,?,?,?,?,?)",
                      (race_id, week_start.isoformat(), day.isoformat(), session["sport"], session["kind"], session["km"],
                       json.dumps(spec), int(edited))).lastrowid


def update_session(db, session_id, **fields):
    for name, value in fields.items():
        if name == "day":
            value = value.isoformat()
        if name == "spec":
            value = json.dumps(value)
        db.execute(f"UPDATE sessions SET {name}=? WHERE id=?", (value, session_id))


def delete_session(db, session_id):
    db.execute("DELETE FROM sessions WHERE id=?", (session_id,))


def delete_week(db, race_id, week_start):
    db.execute("DELETE FROM sessions WHERE race_id=? AND week_start=?", (race_id, week_start.isoformat()))


def delete_planned(db, race_id, week_start, from_day, *, keep_edited=True):
    """Remove sessions not yet done from `from_day` on. Sessions the runner placed or changed stay unless asked."""
    db.execute("DELETE FROM sessions WHERE race_id=? AND week_start=? AND day>=? AND status='planned'"
               + (" AND edited=0" if keep_edited else ""), (race_id, week_start.isoformat(), from_day.isoformat()))


def adjust_planned(db, race_id, week_start, delta_km):
    """A session edit changes what the week asks for by `delta_km` (only once the week has a stored figure)."""
    if delta_km:
        db.execute("UPDATE weeks SET planned_km = planned_km + ? WHERE race_id=? AND week_start=? AND planned_km IS NOT NULL",
                   (delta_km, race_id, week_start.isoformat()))


# ---------------------------------------------------------------- check-ins and events

def _dated(row, *names):
    return {**dict(row), **{name: date.fromisoformat(row[name]) for name in names}}


def checkins(db, since=None):
    rows = db.execute("SELECT * FROM checkins WHERE to_date >= ? ORDER BY from_date", ((since or date.min).isoformat(),))
    return [_dated(row, "from_date", "to_date") for row in rows]


def add_checkin(db, kind, from_date, to_date, note):
    return db.execute("INSERT INTO checkins (kind, from_date, to_date, note, created_at) VALUES (?,?,?,?,?)",
                      (kind, from_date.isoformat(), to_date.isoformat(), note, now())).lastrowid


def get_checkin(db, checkin_id):
    row = db.execute("SELECT * FROM checkins WHERE id=?", (checkin_id,)).fetchone()
    return _dated(row, "from_date", "to_date") if row else None


def delete_checkin(db, checkin_id):
    db.execute("DELETE FROM checkins WHERE id=?", (checkin_id,))


def events(db, race_id):
    return [_dated(row, "event_date") for row in
            db.execute("SELECT * FROM events WHERE race_id=? ORDER BY event_date", (race_id,))]


def get_event(db, event_id):
    row = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
    return _dated(row, "event_date") if row else None


def save_event(db, event_id, race_id, name, event_date, distance_m, result_s):
    if event_id is None:
        return db.execute("INSERT INTO events (race_id, name, event_date, distance_m, result_s) VALUES (?,?,?,?,?)",
                          (race_id, name, event_date.isoformat(), distance_m, result_s)).lastrowid
    db.execute("UPDATE events SET name=?, event_date=?, distance_m=?, result_s=? WHERE id=?",
               (name, event_date.isoformat(), distance_m, result_s, event_id))
    return event_id


def delete_event(db, event_id):
    db.execute("DELETE FROM events WHERE id=?", (event_id,))


# ---------------------------------------------------------------- sync log

def start_sync(db, source):
    return db.execute("INSERT INTO sync_log (source, started_at, state) VALUES (?,?,'running')", (source, now())).lastrowid


def finish_sync(db, sync_id, state, detail, added=0, updated=0):
    db.execute("UPDATE sync_log SET finished_at=?, state=?, detail=?, added=?, updated=? WHERE id=?",
               (now(), state, detail, added, updated, sync_id))


def last_sync(db, source):
    row = db.execute("SELECT * FROM sync_log WHERE source=? ORDER BY id DESC LIMIT 1", (source,)).fetchone()
    return dict(row) if row else None
