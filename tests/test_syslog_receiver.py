"""Automated unittest suite for the UDP Syslog receiver."""

from http.client import HTTPConnection
from pathlib import Path
from unittest import TestCase
import json
import socket
import sqlite3
import sys
import tempfile
import threading
import time

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend import config as cfg  # noqa: E402
from backend import db  # noqa: E402
from backend import syslog_receiver as sr  # noqa: E402
from backend.http.router import DashboardRequestHandler, QuietThreadingHTTPServer  # noqa: E402


def _contains_emoji(text: str) -> list[str]:
    found = []
    for ch in text:
        cp = ord(ch)
        if 0x1F000 <= cp <= 0x1FAFF or 0x2600 <= cp <= 0x27BF or cp in (0xFE0F, 0x200D):
            found.append(f"U+{cp:04X}")
    return found


def _http_req(port: int, method: str, path: str) -> tuple[int, dict]:
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


class SyslogReceiverTestCase(TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)
        self._orig_db = db.DB_PATH
        self._orig_cfg_db = cfg.DB_PATH

        db.DB_PATH = self.tmp / "metrics.db"
        cfg.DB_PATH = db.DB_PATH
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db
        cfg.DB_PATH = self._orig_cfg_db
        self._tmpdir.cleanup()

    def test_syslog_parser_formats(self) -> None:
        # RFC 3164
        p1 = sr.parse_syslog_packet(b"<131>Dec 25 14:10:00 AX1800V authd[412]: login fail from 192.168.1.50", "192.168.1.1")
        self.assertEqual(p1["facility"], 16)
        self.assertEqual(p1["severity"], "err")
        self.assertEqual(p1["tag"], "authd")
        self.assertEqual(p1["message"], "login fail from 192.168.1.50")

        # RFC 5424
        p2 = sr.parse_syslog_packet(b"<132>1 2026-12-25T14:10:00Z AX1800V pppd 88 - - PPPoE session disconnected", "192.168.1.1")
        self.assertEqual(p2["severity"], "warn")
        self.assertEqual(p2["tag"], "pppd")
        self.assertEqual(p2["message"], "PPPoE session disconnected")

        # Realtek/Intelbras simple tag without timestamp/host
        p3 = sr.parse_syslog_packet(b"<14>syslogd: syslogd started: BusyBox", "192.168.1.1")
        self.assertEqual(p3["severity"], "info")
        self.assertEqual(p3["tag"], "syslogd")
        self.assertIn("syslogd started", p3["message"])

        # Critical severity (0..2 -> crit) and no <PRI> fallback
        p4 = sr.parse_syslog_packet(b"<2>Dec 25 14:11:00 ponmgr: PON LOS detected", "192.168.1.1")
        self.assertEqual(p4["severity"], "crit")
        self.assertEqual(p4["tag"], "ponmgr")

        p5 = sr.parse_syslog_packet(b"plain router message", "192.168.1.1")
        self.assertEqual(p5["severity"], "info")
        self.assertEqual(p5["tag"], "router")
        self.assertEqual(p5["message"], "plain router message")

    def test_source_ip_filtering(self) -> None:
        self.assertTrue(sr.is_allowed_syslog_source("127.0.0.1"))
        self.assertTrue(sr.is_allowed_syslog_source("192.168.1.1"))
        self.assertTrue(sr.is_allowed_syslog_source("192.168.1.254"))
        self.assertFalse(sr.is_allowed_syslog_source("192.168.2.1"))
        self.assertFalse(sr.is_allowed_syslog_source("8.8.8.8"))
        self.assertFalse(sr.is_allowed_syslog_source("10.0.0.1"))
        self.assertFalse(sr.is_allowed_syslog_source("invalid-ip"))

        rec = sr.SyslogReceiver(notify_fn=lambda _m: None, event_logger=lambda *_a: None)
        self.assertIsNone(rec.handle_packet(b"<14>test: blocked", "203.0.113.5"))
        self.assertEqual(rec.get_status()["received_count"], 0)
        self.assertEqual(db.list_router_logs(), [])

    def test_sqlite_persistence_filters_retention_and_clear(self) -> None:
        captured = None
        with db._connect() as conn:
            captured = conn
            conn.execute("SELECT 1").fetchone()
        with self.assertRaises(sqlite3.ProgrammingError):
            captured.execute("SELECT 1")

        # Retention check with smaller keep for speed
        for i in range(15):
            db.insert_router_log("192.168.1.1", "info", "sys", f"msg_{i}", ts=1000 + i, keep=10)
        rows = db.list_router_logs(limit=50)
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[0]["message"], "msg_14")
        self.assertEqual(rows[-1]["message"], "msg_5")

        # Severity groups and LIKE wildcard escaping
        db.insert_router_log("192.168.1.1", "err", "auth", "login fail 100_pct", ts=2000)
        db.insert_router_log("192.168.1.1", "crit", "pon", "link down", ts=2001)
        db.insert_router_log("192.168.1.1", "warn", "wan", "pppoe retry 100Xpct", ts=2002)

        errs = db.list_router_logs(severity="errors")
        self.assertEqual({r["severity"] for r in errs}, {"err", "crit"})
        warns = db.list_router_logs(severity="warnings")
        self.assertEqual(len(warns), 1)
        self.assertEqual(warns[0]["tag"], "wan")
        infos = db.list_router_logs(severity="info_group")
        self.assertEqual(len(infos), 10)

        escaped_search = db.list_router_logs(query="100_pct")
        self.assertEqual(len(escaped_search), 1)
        self.assertEqual(escaped_search[0]["tag"], "auth")

        removed = db.clear_router_logs()
        self.assertEqual(removed, 13)
        self.assertEqual(db.list_router_logs(), [])

    def test_alert_cooldown_prevents_spam(self) -> None:
        alerts: list[str] = []
        events: list[tuple[str, str, str, str]] = []
        rec = sr.SyslogReceiver(
            notify_fn=alerts.append,
            event_logger=lambda k, l, t, d: events.append((k, l, t, d)),
            cooldown_sec=60.0,
        )

        # First auth fail alerts
        rec.handle_packet(b"<131>auth: invalid password for admin", "192.168.1.1", now=1000.0)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(events[0][0], "router_auth_fail")

        # Second auth fail within 60s suppressed
        rec.handle_packet(b"<131>auth: login fail again", "192.168.1.1", now=1020.0)
        self.assertEqual(len(alerts), 1)

        # Different category (PPPoE) still alerts immediately
        rec.handle_packet(b"<132>pppd: PPPoE disconnected", "192.168.1.1", now=1025.0)
        self.assertEqual(len(alerts), 2)
        self.assertEqual(events[1][0], "router_link_event")

        # Reboot alerts immediately
        rec.handle_packet(b"<133>syslogd: syslogd started", "192.168.1.1", now=1030.0)
        self.assertEqual(len(alerts), 3)
        self.assertEqual(events[2][0], "router_reboot")

        # Auth fail after cooldown expires alerts again
        rec.handle_packet(b"<131>auth: access denied", "192.168.1.1", now=1065.0)
        self.assertEqual(len(alerts), 4)

    def test_wifi_client_disconnect_does_not_trigger_link_alert(self) -> None:
        self.assertIsNone(
            sr.classify_router_alert("hostapd", "wlan1: AP-STA-DISCONNECTED d6:bf:1c:e4:3c:6a")
        )
        self.assertEqual(
            sr.classify_router_alert("pppd", "PPPoE disconnected")[0],
            "router_link_event",
        )
        self.assertEqual(
            sr.classify_router_alert("ponmgr", "PON LOS detected")[0],
            "router_link_event",
        )

        alerts: list[str] = []
        rec = sr.SyslogReceiver(notify_fn=alerts.append, event_logger=lambda *_a: None)
        rec.handle_packet(
            b"<13>Dec 25 14:16:00 AX1800V hostapd: wlan1: AP-STA-DISCONNECTED d6:bf:1c:e4:3c:6a",
            "192.168.1.1",
            now=2000.0,
        )
        self.assertEqual(alerts, [])
        saved = db.list_router_logs(query="AP-STA-DISCONNECTED")
        self.assertEqual(len(saved), 1)

    def test_udp_socket_lifecycle_and_shutdown(self) -> None:
        rec = sr.SyslogReceiver(host="127.0.0.1", port=0, notify_fn=lambda _m: None, event_logger=lambda *_a: None)
        stop_ev = threading.Event()
        t = threading.Thread(target=rec.serve, args=(stop_ev,), daemon=True)
        t.start()
        try:
            for _ in range(30):
                if rec.get_status()["listening"]:
                    break
                time.sleep(0.05)
            st = rec.get_status()
            self.assertTrue(st["listening"])
            udp_port = st["port"]
            self.assertGreater(udp_port, 0)

            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.sendto(b"<14>Dec 25 14:15:00 AX1800V sys: udp smoke test", ("127.0.0.1", udp_port))
            finally:
                sock.close()

            received = False
            for _ in range(30):
                if rec.get_status()["received_count"] >= 1:
                    received = True
                    break
                time.sleep(0.05)
            self.assertTrue(received)
            logs = db.list_router_logs(query="udp smoke test")
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0]["source_ip"], "127.0.0.1")
        finally:
            stop_ev.set()
            t.join(timeout=3.0)
        self.assertFalse(rec.get_status()["listening"])

    def test_router_logs_http_endpoints(self) -> None:
        db.insert_router_log("192.168.1.1", "err", "auth", "login fail", ts=3000)
        db.insert_router_log("192.168.1.1", "info", "dhcp", "lease ok", ts=3001)

        srv = QuietThreadingHTTPServer(("127.0.0.1", 0), DashboardRequestHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            st, data = _http_req(port, "GET", "/api/network/router-logs?limit=50")
            self.assertEqual(st, 200)
            self.assertTrue(data["ok"])
            self.assertIn("receiver", data)
            self.assertEqual(len(data["logs"]), 2)

            st, filtered = _http_req(port, "GET", "/api/network/router-logs?severity=errors&q=login")
            self.assertEqual(st, 200)
            self.assertEqual(len(filtered["logs"]), 1)
            self.assertEqual(filtered["logs"][0]["tag"], "auth")

            st, cleared = _http_req(port, "POST", "/api/network/router-logs/clear")
            self.assertEqual(st, 200)
            self.assertEqual(cleared["removed"], 2)

            st, after = _http_req(port, "GET", "/api/network/router-logs")
            self.assertEqual(st, 200)
            self.assertEqual(after["logs"], [])
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=3.0)

    def test_zero_emojis_in_syslog_files(self) -> None:
        targets = [
            PROJECT_ROOT / "backend" / "config.py",
            PROJECT_ROOT / "backend" / "db.py",
            PROJECT_ROOT / "backend" / "syslog_receiver.py",
            PROJECT_ROOT / "backend" / "workers.py",
            PROJECT_ROOT / "backend" / "http" / "handlers.py",
            PROJECT_ROOT / "backend" / "http" / "router.py",
            PROJECT_ROOT / "frontend" / "js" / "api.js",
            PROJECT_ROOT / "frontend" / "js" / "views" / "rede.js",
            PROJECT_ROOT / "docs" / "api-contract.md",
            PROJECT_ROOT / "tests" / "test_syslog_receiver.py",
        ]
        offenders = {}
        for path in targets:
            hits = _contains_emoji(path.read_text(encoding="utf-8"))
            if hits:
                offenders[str(path.relative_to(PROJECT_ROOT))] = hits
        self.assertEqual(offenders, {}, f"Found disallowed emojis: {offenders}")


if __name__ == "__main__":
    import unittest

    unittest.main()
