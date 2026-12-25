"""SQLite persistence for historical metrics and screen state events."""

from contextlib import contextmanager
import sqlite3
import time
from typing import Iterator

from backend.config import DB_PATH


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection, commit/rollback on exit, and always close it."""
    conn = sqlite3.connect(DB_PATH)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    """Initialize required SQLite tables if they do not exist."""
    try:
        with _connect() as conn:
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
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS network_devices (
                    mac TEXT PRIMARY KEY,
                    ip TEXT NOT NULL,
                    vendor TEXT NOT NULL DEFAULT '',
                    nickname TEXT NOT NULL DEFAULT '',
                    known INTEGER NOT NULL DEFAULT 0,
                    online INTEGER NOT NULL DEFAULT 1,
                    first_seen INTEGER NOT NULL,
                    last_seen INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS internet_outages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at INTEGER NOT NULL,
                    ended_at INTEGER,
                    duration_sec INTEGER,
                    detail TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS speed_tests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER NOT NULL,
                    download_mbps REAL,
                    upload_mbps REAL,
                    ping_ms REAL,
                    server TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS router_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER NOT NULL,
                    source_ip TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    tag TEXT NOT NULL DEFAULT '',
                    message TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_router_logs_sev_id ON router_logs(severity, id DESC)"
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
        with _connect() as conn:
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
        with _connect() as conn:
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
        with _connect() as conn:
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
        with _connect() as conn:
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
        with _connect() as conn:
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
        with _connect() as conn:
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


def _row_to_device(row: tuple) -> dict:
    return {
        "mac": row[0],
        "ip": row[1],
        "vendor": row[2] or "",
        "nickname": row[3] or "",
        "known": bool(row[4]),
        "online": bool(row[5]),
        "first_seen": int(row[6]),
        "last_seen": int(row[7]),
    }


def count_network_devices() -> int:
    """Return total number of cataloged LAN devices."""
    try:
        with _connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM network_devices").fetchone()
            return int(row[0]) if row else 0
    except sqlite3.Error:
        return 0


def upsert_network_device(
    mac: str,
    ip: str,
    vendor: str = "",
    online: bool = True,
    ts: int | None = None,
) -> tuple[bool, dict]:
    """Insert or update a LAN device, preserving nickname, known flag, and first_seen."""
    now = int(time.time()) if ts is None else int(ts)
    online_int = 1 if online else 0
    clean_vendor = (vendor or "").strip()
    with _connect() as conn:
        existing = conn.execute(
            "SELECT mac, ip, vendor, nickname, known, online, first_seen, last_seen "
            "FROM network_devices WHERE mac = ?",
            (mac,),
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO network_devices "
                "(mac, ip, vendor, nickname, known, online, first_seen, last_seen) "
                "VALUES (?, ?, ?, '', 0, ?, ?, ?)",
                (mac, ip, clean_vendor, online_int, now, now),
            )
            return True, {
                "mac": mac,
                "ip": ip,
                "vendor": clean_vendor,
                "nickname": "",
                "known": False,
                "online": bool(online_int),
                "first_seen": now,
                "last_seen": now,
            }
        final_vendor = clean_vendor if clean_vendor else (existing[2] or "")
        conn.execute(
            "UPDATE network_devices SET ip = ?, vendor = ?, online = ?, last_seen = ? WHERE mac = ?",
            (ip, final_vendor, online_int, now, mac),
        )
        return False, {
            "mac": mac,
            "ip": ip,
            "vendor": final_vendor,
            "nickname": existing[3] or "",
            "known": bool(existing[4]),
            "online": bool(online_int),
            "first_seen": int(existing[6]),
            "last_seen": now,
        }


def mark_stale_devices_offline(
    seen_macs: set[str],
    offline_after_sec: int = 180,
    now: int | None = None,
) -> int:
    """Mark online devices not seen recently as offline."""
    cur = int(time.time()) if now is None else int(now)
    cutoff = cur - max(1, int(offline_after_sec))
    try:
        with _connect() as conn:
            if seen_macs:
                placeholders = ",".join("?" for _ in seen_macs)
                params: list = [cutoff, *sorted(seen_macs)]
                cur_obj = conn.execute(
                    f"UPDATE network_devices SET online = 0 "
                    f"WHERE online = 1 AND last_seen <= ? AND mac NOT IN ({placeholders})",
                    params,
                )
            else:
                cur_obj = conn.execute(
                    "UPDATE network_devices SET online = 0 WHERE online = 1 AND last_seen <= ?",
                    (cutoff,),
                )
            return int(cur_obj.rowcount or 0)
    except sqlite3.Error:
        return 0


def list_network_devices() -> list[dict]:
    """List cataloged LAN devices ordered by online, known, and last_seen."""
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT mac, ip, vendor, nickname, known, online, first_seen, last_seen "
                "FROM network_devices ORDER BY online DESC, known DESC, last_seen DESC"
            ).fetchall()
        return [_row_to_device(r) for r in rows]
    except sqlite3.Error:
        return []


def get_network_device(mac: str) -> dict | None:
    """Fetch a single LAN device by normalized MAC address."""
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT mac, ip, vendor, nickname, known, online, first_seen, last_seen "
                "FROM network_devices WHERE mac = ?",
                (mac,),
            ).fetchone()
        return _row_to_device(row) if row else None
    except sqlite3.Error:
        return None


def update_network_device(
    mac: str,
    nickname: str | None = None,
    known: bool | None = None,
) -> dict | None:
    """Update nickname and/or known flag for a cataloged LAN device."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT mac, ip, vendor, nickname, known, online, first_seen, last_seen "
            "FROM network_devices WHERE mac = ?",
            (mac,),
        ).fetchone()
        if row is None:
            return None
        new_nick = (nickname.strip()[:64] if isinstance(nickname, str) else (row[3] or ""))
        new_known = (1 if known else 0) if known is not None else int(row[4])
        conn.execute(
            "UPDATE network_devices SET nickname = ?, known = ? WHERE mac = ?",
            (new_nick, new_known, mac),
        )
        return {
            "mac": row[0],
            "ip": row[1],
            "vendor": row[2] or "",
            "nickname": new_nick,
            "known": bool(new_known),
            "online": bool(row[5]),
            "first_seen": int(row[6]),
            "last_seen": int(row[7]),
        }


def open_internet_outage(started_at: int, detail: str = "") -> int:
    """Record a new internet outage if none is currently open, keeping latest 100 entries."""
    ts = int(started_at)
    with _connect() as conn:
        existing = conn.execute(
            "SELECT id FROM internet_outages WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if existing is not None:
            return int(existing[0])
        cur = conn.execute(
            "INSERT INTO internet_outages (started_at, ended_at, duration_sec, detail) "
            "VALUES (?, NULL, NULL, ?)",
            (ts, detail[:200]),
        )
        conn.execute(
            "DELETE FROM internet_outages WHERE id NOT IN ("
            "SELECT id FROM internet_outages ORDER BY id DESC LIMIT 100"
            ")"
        )
        return int(cur.lastrowid or 0)


def close_internet_outage(ended_at: int) -> dict | None:
    """Close the active internet outage and calculate its total duration."""
    ts = int(ended_at)
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, started_at, detail FROM internet_outages "
            "WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        outage_id, started_at, detail = int(row[0]), int(row[1]), row[2] or ""
        duration = max(0, ts - started_at)
        conn.execute(
            "UPDATE internet_outages SET ended_at = ?, duration_sec = ? WHERE id = ?",
            (ts, duration, outage_id),
        )
        return {
            "id": outage_id,
            "started_at": started_at,
            "ended_at": ts,
            "duration_sec": duration,
            "detail": detail,
        }


def list_internet_outages(limit: int = 30) -> list[dict]:
    """Return recent internet outage records ordered newest first."""
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT id, started_at, ended_at, duration_sec, detail "
                "FROM internet_outages ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [
            {
                "id": int(r[0]),
                "started_at": int(r[1]),
                "ended_at": int(r[2]) if r[2] is not None else None,
                "duration_sec": int(r[3]) if r[3] is not None else None,
                "detail": r[4] or "",
            }
            for r in rows
        ]
    except sqlite3.Error:
        return []


def insert_speed_test(
    download_mbps: float | None,
    upload_mbps: float | None,
    ping_ms: float | None,
    server: str = "",
    error: str = "",
    ts: int | None = None,
    keep: int = 200,
) -> dict:
    """Insert a periodic internet speed test result and prune older entries."""
    now = int(time.time()) if ts is None else int(ts)
    clean_server = (server or "")[:80]
    clean_error = (error or "")[:200]
    try:
        with _connect() as conn:
            cur = conn.execute(
                "INSERT INTO speed_tests (ts, download_mbps, upload_mbps, ping_ms, server, error) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (now, download_mbps, upload_mbps, ping_ms, clean_server, clean_error),
            )
            conn.execute(
                "DELETE FROM speed_tests WHERE id NOT IN ("
                "SELECT id FROM speed_tests ORDER BY id DESC LIMIT ?"
                ")",
                (max(1, int(keep)),),
            )
            row_id = int(cur.lastrowid or 0)
    except sqlite3.Error:
        row_id = 0
    return {
        "id": row_id,
        "ts": now,
        "download_mbps": download_mbps,
        "upload_mbps": upload_mbps,
        "ping_ms": ping_ms,
        "server": clean_server,
        "error": clean_error,
    }


def list_speed_tests(limit: int = 40) -> list[dict]:
    """Return recent internet speed test results ordered newest first."""
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT id, ts, download_mbps, upload_mbps, ping_ms, server, error "
                "FROM speed_tests ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [
            {
                "id": int(r[0]),
                "ts": int(r[1]),
                "download_mbps": float(r[2]) if r[2] is not None else None,
                "upload_mbps": float(r[3]) if r[3] is not None else None,
                "ping_ms": float(r[4]) if r[4] is not None else None,
                "server": r[5] or "",
                "error": r[6] or "",
            }
            for r in rows
        ]
    except sqlite3.Error:
        return []


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def insert_router_log(
    source_ip: str,
    severity: str,
    tag: str,
    message: str,
    ts: int | None = None,
    keep: int = 1000,
) -> dict:
    """Insert a router syslog entry and retain only the latest `keep` records."""
    now = int(time.time()) if ts is None else int(ts)
    clean_ip = str(source_ip or "")[:64]
    clean_sev = str(severity or "info").lower()[:16]
    clean_tag = str(tag or "router")[:64]
    clean_msg = str(message or "")[:2000]
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO router_logs (ts, source_ip, severity, tag, message) "
            "VALUES (?, ?, ?, ?, ?)",
            (now, clean_ip, clean_sev, clean_tag, clean_msg),
        )
        conn.execute(
            "DELETE FROM router_logs WHERE id NOT IN ("
            "SELECT id FROM router_logs ORDER BY id DESC LIMIT ?"
            ")",
            (max(1, int(keep)),),
        )
        row_id = int(cur.lastrowid or 0)
    return {
        "id": row_id,
        "ts": now,
        "source_ip": clean_ip,
        "severity": clean_sev,
        "tag": clean_tag,
        "message": clean_msg,
    }


def list_router_logs(
    limit: int = 100,
    severity: str = "",
    query: str = "",
) -> list[dict]:
    """List router syslog entries with optional severity group/exact filter and text search."""
    clamped_limit = max(1, min(500, int(limit)))
    clauses: list[str] = []
    params: list = []

    sev = str(severity or "").strip().lower()
    if sev == "errors":
        clauses.append("severity IN ('crit', 'err')")
    elif sev == "warnings":
        clauses.append("severity = 'warn'")
    elif sev == "info_group":
        clauses.append("severity IN ('notice', 'info', 'debug')")
    elif sev in ("crit", "err", "warn", "notice", "info", "debug"):
        clauses.append("severity = ?")
        params.append(sev)

    term = str(query or "").strip().lower()
    if term:
        like = f"%{_escape_like(term)}%"
        clauses.append(
            "(lower(tag) LIKE ? ESCAPE '\\' "
            "OR lower(message) LIKE ? ESCAPE '\\' "
            "OR lower(source_ip) LIKE ? ESCAPE '\\')"
        )
        params.extend([like, like, like])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        f"SELECT id, ts, source_ip, severity, tag, message "
        f"FROM router_logs {where_sql} ORDER BY id DESC LIMIT ?"
    )
    params.append(clamped_limit)

    try:
        with _connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            {
                "id": int(r[0]),
                "ts": int(r[1]),
                "source_ip": r[2] or "",
                "severity": r[3] or "info",
                "tag": r[4] or "",
                "message": r[5] or "",
            }
            for r in rows
        ]
    except sqlite3.Error:
        return []


def clear_router_logs() -> int:
    """Delete all stored router syslog entries and return deleted row count."""
    with _connect() as conn:
        cur = conn.execute("DELETE FROM router_logs")
        return int(cur.rowcount or 0)
