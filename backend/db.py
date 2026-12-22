"""SQLite persistence for historical metrics and screen state events."""

import sqlite3
import time

from backend.config import DB_PATH


def init_db() -> None:
    """Initialize required SQLite tables if they do not exist."""
    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS metrics (
                    ts INTEGER PRIMARY KEY,
                    cpu REAL,
                    ram REAL,
                    temp REAL,
                    watts REAL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS screen_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER NOT NULL,
                    state TEXT NOT NULL,
                    source TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS system_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    level TEXT NOT NULL,
                    target TEXT NOT NULL,
                    detail TEXT NOT NULL
                )
                """
            )
    except sqlite3.Error:
        pass


def insert_metric_point(
    cpu: float | None,
    ram: float | None,
    temp: float | None,
    watts: float | None,
    ts: int | None = None,
) -> None:
    """Insert a metric snapshot and prune records older than 24 hours."""
    now = int(time.time()) if ts is None else int(ts)
    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO metrics (ts, cpu, ram, temp, watts) VALUES (?, ?, ?, ?, ?)",
                (now, cpu, ram, temp, watts),
            )
            conn.execute("DELETE FROM metrics WHERE ts < ?", (now - 86400,))
    except sqlite3.Error:
        pass


def read_history(hours: int) -> list[dict]:
    """Query historical metric points within the last 1..24 hours."""
    clamped_hours = max(1, min(24, int(hours)))
    cutoff = int(time.time()) - clamped_hours * 3600
    try:
        with sqlite3.connect(DB_PATH) as conn:
            rows = conn.execute(
                "SELECT ts, cpu, ram, temp, watts FROM metrics WHERE ts >= ? ORDER BY ts ASC",
                (cutoff,),
            ).fetchall()
        return [
            {"ts": r[0], "cpu": r[1], "ram": r[2], "temp": r[3], "watts": r[4]}
            for r in rows
        ]
    except sqlite3.Error:
        return []


def insert_screen_event(state: str, source: str, ts: int | None = None) -> None:
    """Insert a display power transition and retain only the latest 200 events."""
    now = int(time.time()) if ts is None else int(ts)
    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "INSERT INTO screen_events (ts, state, source) VALUES (?, ?, ?)",
                (now, state, source),
            )
            conn.execute(
                "DELETE FROM screen_events WHERE id NOT IN ("
                "SELECT id FROM screen_events ORDER BY id DESC LIMIT 200"
                ")"
            )
    except sqlite3.Error:
        pass


def read_screen_events(limit: int = 20) -> list[dict]:
    """Return the most recent screen transition events."""
    try:
        with sqlite3.connect(DB_PATH) as conn:
            rows = conn.execute(
                "SELECT ts, state, source FROM screen_events ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [{"ts": r[0], "state": r[1], "source": r[2]} for r in rows]
    except sqlite3.Error:
        return []


def insert_system_event(
    kind: str, level: str, target: str, detail: str, ts: int | None = None
) -> None:
    """Insert a server or container lifecycle event and retain latest 300 entries."""
    now = int(time.time()) if ts is None else int(ts)
    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "INSERT INTO system_events (ts, kind, level, target, detail) VALUES (?, ?, ?, ?, ?)",
                (now, kind, level, target, detail),
            )
            conn.execute(
                "DELETE FROM system_events WHERE id NOT IN ("
                "SELECT id FROM system_events ORDER BY id DESC LIMIT 300"
                ")"
            )
    except sqlite3.Error:
        pass


def read_system_events(limit: int = 30) -> list[dict]:
    """Return the most recent server and container lifecycle events."""
    try:
        with sqlite3.connect(DB_PATH) as conn:
            rows = conn.execute(
                "SELECT ts, kind, level, target, detail FROM system_events ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [
            {"ts": r[0], "kind": r[1], "level": r[2], "target": r[3], "detail": r[4]}
            for r in rows
        ]
    except sqlite3.Error:
        return []
