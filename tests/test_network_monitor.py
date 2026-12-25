"""Automated unittest suite for the Home Network Monitor."""

from http.client import HTTPConnection
from pathlib import Path
from unittest import TestCase
import json
import sqlite3
import sys
import tempfile
import threading

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend import config as cfg  # noqa: E402
from backend import db  # noqa: E402
from backend import network_monitor as nm  # noqa: E402
from backend import telegram_bot as tg  # noqa: E402
from backend.http.router import DashboardRequestHandler, QuietThreadingHTTPServer  # noqa: E402


def _contains_emoji(text: str) -> list[str]:
    found = []
    for ch in text:
        cp = ord(ch)
        if 0x1F000 <= cp <= 0x1FAFF or 0x2600 <= cp <= 0x27BF or cp in (0xFE0F, 0x200D):
            found.append(f"U+{cp:04X}")
    return found


def _http_req(
    port: int,
    method: str,
    path: str,
    body: dict | None = None,
) -> tuple[int, dict]:
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    hdrs: dict[str, str] = {}
    payload = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
        hdrs["Content-Length"] = str(len(payload))
    try:
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


class NetworkMonitorTestCase(TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)
        self._orig_db = db.DB_PATH
        self._orig_cfg_db = cfg.DB_PATH
        self._orig_vendor_cache = dict(nm._vendor_cache)

        db.DB_PATH = self.tmp / "metrics.db"
        cfg.DB_PATH = db.DB_PATH
        nm._vendor_cache.clear()
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db
        cfg.DB_PATH = self._orig_cfg_db
        nm._vendor_cache.clear()
        nm._vendor_cache.update(self._orig_vendor_cache)
        self._tmpdir.cleanup()

    def test_mac_normalization_and_parsers(self) -> None:
        self.assertEqual(nm.normalize_mac("aa-bb-cc-dd-ee-ff"), "AA:BB:CC:DD:EE:FF")
        self.assertIsNone(nm.normalize_mac("00:00:00:00:00:00"))
        self.assertIsNone(nm.normalize_mac("ff:ff:ff:ff:ff:ff"))
        self.assertIsNone(nm.normalize_mac("not-a-mac"))

        ip_neigh_sample = "\n".join(
            [
                "192.168.1.1 dev wlp3s0 lladdr 80:85:44:64:7f:48 REACHABLE",
                "192.168.1.19 dev wlp3s0 lladdr a4:63:a1:6d:fb:12 STALE",
                "192.168.1.50 dev wlp3s0 lladdr 11:22:33:44:55:66 FAILED",
                "172.21.0.2 dev br-1701fea702ab lladdr 66:7a:fb:6d:71:a3 REACHABLE",
            ]
        )
        parsed = nm.parse_ip_neigh(ip_neigh_sample, "192.168.1")
        self.assertEqual(len(parsed), 2)
        self.assertEqual({d["mac"] for d in parsed}, {"80:85:44:64:7F:48", "A4:63:A1:6D:FB:12"})

        arp_sample = "\n".join(
            [
                "IP address       HW type     Flags       HW address            Mask     Device",
                "192.168.1.1      0x1         0x2         80:85:44:64:7f:48     *        wlp3s0",
                "192.168.1.2      0x1         0x0         00:00:00:00:00:00     *        wlp3s0",
                "172.20.0.5       0x1         0x2         aa:bb:cc:dd:ee:01     *        docker0",
            ]
        )
        arp_parsed = nm.parse_proc_net_arp(arp_sample, "192.168.1")
        self.assertEqual(len(arp_parsed), 1)
        self.assertEqual(arp_parsed[0]["ip"], "192.168.1.1")

    def test_oui_lookup_and_private_mac(self) -> None:
        oui_file = self.tmp / "oui.csv"
        oui_file.write_text(
            "Registry,Assignment,Organization Name,Organization Address\n"
            "MA-L,808544,Example Router Inc.,Street 1\n",
            encoding="utf-8",
        )
        self.assertEqual(nm.lookup_mac_vendor("80:85:44:64:7f:48", oui_path=oui_file), "Example Router Inc.")
        # Locally administered bit (0xD6 & 0x02 != 0)
        self.assertEqual(nm.lookup_mac_vendor("d6:bf:1c:e4:3c:6a", oui_path=oui_file), "MAC privado (aleatorio)")

    def test_sqlite_persistence_and_finally_closure(self) -> None:
        captured = None
        with db._connect() as conn:
            captured = conn
            conn.execute("SELECT 1").fetchone()
        with self.assertRaises(sqlite3.ProgrammingError):
            captured.execute("SELECT 1")

        is_new, dev = db.upsert_network_device("80:85:44:64:7F:48", "192.168.1.1", "RouterCorp", True, ts=1000)
        self.assertTrue(is_new)
        self.assertFalse(dev["known"])

        updated = db.update_network_device("80:85:44:64:7F:48", nickname="Roteador Principal", known=True)
        self.assertIsNotNone(updated)
        self.assertEqual(updated["nickname"], "Roteador Principal")
        self.assertTrue(updated["known"])

        # Subsequent upsert preserves nickname, known, and first_seen
        is_new2, dev2 = db.upsert_network_device("80:85:44:64:7F:48", "192.168.1.1", "", True, ts=1100)
        self.assertFalse(is_new2)
        self.assertEqual(dev2["nickname"], "Roteador Principal")
        self.assertTrue(dev2["known"])
        self.assertEqual(dev2["vendor"], "RouterCorp")
        self.assertEqual(dev2["first_seen"], 1000)
        self.assertEqual(dev2["last_seen"], 1100)

        # Device goes offline after stale timeout
        changed = db.mark_stale_devices_offline(set(), offline_after_sec=180, now=1400)
        self.assertEqual(changed, 1)
        self.assertFalse(db.get_network_device("80:85:44:64:7F:48")["online"])

    def test_new_device_alerts_skip_baseline(self) -> None:
        alerts: list[str] = []
        current_neighbors = [{"mac": "80:85:44:64:7F:48", "ip": "192.168.1.1"}]
        mon = nm.HomeNetworkMonitor(
            subnet_detector=lambda: ("wlp3s0", "192.168.1", "192.168.1.107"),
            sweep_fn=lambda _p: None,
            discover_fn=lambda _p: list(current_neighbors),
            vendor_fn=lambda _m: "VendorX",
            notify_fn=alerts.append,
            event_logger=db.insert_system_event,
        )
        # First scan sets baseline without alerting
        mon.scan_lan(run_sweep=False, now=1000)
        self.assertEqual(alerts, [])

        # Same device again: no alert
        mon.scan_lan(run_sweep=False, now=1060)
        self.assertEqual(alerts, [])

        # New unknown device appears: exactly 1 alert
        current_neighbors.append({"mac": "AA:BB:CC:11:22:33", "ip": "192.168.1.77"})
        mon.scan_lan(run_sweep=False, now=1120)
        self.assertEqual(len(alerts), 1)
        self.assertIn("192.168.1.77", alerts[0])
        self.assertIn("AA:BB:CC:11:22:33", alerts[0])

        # Subsequent scan: no duplicate alert
        mon.scan_lan(run_sweep=False, now=1180)
        self.assertEqual(len(alerts), 1)

    def test_internet_outage_retry_and_recovery(self) -> None:
        alerts: list[str] = []
        outcomes: list[tuple[bool, float | None, str]] = []

        def fake_probe() -> tuple[bool, float | None, str]:
            return outcomes.pop(0)

        mon = nm.HomeNetworkMonitor(
            internet_probe_fn=fake_probe,
            notify_fn=alerts.append,
            event_logger=db.insert_system_event,
            retries=3,
            retry_delay=0.0,
        )

        # Initial online
        outcomes.extend([(True, 12.4, "1.1.1.1")])
        self.assertTrue(mon.check_internet(now=1000)["online"])
        self.assertEqual(alerts, [])

        # Transient single failure: retry recovers -> no outage!
        outcomes.extend([(False, None, "1.1.1.1:443"), (True, 15.0, "8.8.8.8")])
        self.assertTrue(mon.check_internet(now=1030)["online"])
        self.assertEqual(db.list_internet_outages(), [])
        self.assertEqual(alerts, [])

        # 3 consecutive failures -> opens outage and alerts
        outcomes.extend(
            [
                (False, None, "1.1.1.1:443"),
                (False, None, "8.8.8.8:53"),
                (False, None, "9.9.9.9:443"),
            ]
        )
        self.assertFalse(mon.check_internet(now=1100)["online"])
        outages = db.list_internet_outages()
        self.assertEqual(len(outages), 1)
        self.assertIsNone(outages[0]["ended_at"])
        self.assertEqual(len(alerts), 1)
        self.assertIn("Queda de internet", alerts[0])

        # Recovery closes outage with duration and alerts
        outcomes.extend([(True, 18.0, "1.1.1.1")])
        self.assertTrue(mon.check_internet(now=1225)["online"])
        outages_after = db.list_internet_outages()
        self.assertEqual(outages_after[0]["duration_sec"], 125)
        self.assertEqual(len(alerts), 2)
        self.assertIn("restaurada", alerts[1])
        self.assertIn("2m 5s", alerts[1])

    def test_telegram_rede_command(self) -> None:
        db.upsert_network_device("80:85:44:64:7F:48", "192.168.1.1", "Router", True, ts=2000)
        db.update_network_device("80:85:44:64:7F:48", nickname="Roteador", known=True)
        db.upsert_network_device("AA:BB:CC:11:22:33", "192.168.1.55", "PhoneBrand", True, ts=2000)

        reply = tg.handle_telegram_command("/rede")
        self.assertIn("Roteador", reply)
        self.assertIn("192.168.1.1", reply)
        self.assertIn("192.168.1.55", reply)
        self.assertIn("AA:BB:CC:11:22:33", reply)
        self.assertIn("Conhecidos: <code>1</code>", reply)
        self.assertIn("Desconhecidos: <code>1</code>", reply)
        self.assertEqual(_contains_emoji(reply), [])

    def test_network_http_endpoints(self) -> None:
        db.upsert_network_device("80:85:44:64:7F:48", "192.168.1.1", "Router", True, ts=2000)
        orig_mon = nm.home_network_monitor
        orig_scan = orig_mon.scan_lan
        orig_mon.scan_lan = lambda run_sweep=True: orig_mon.get_snapshot()

        srv = QuietThreadingHTTPServer(("127.0.0.1", 0), DashboardRequestHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            st, snap = _http_req(port, "GET", "/api/network")
            self.assertEqual(st, 200)
            self.assertEqual(snap["summary"]["total"], 1)

            st, upd = _http_req(
                port,
                "POST",
                "/api/network/devices/80%3A85%3A44%3A64%3A7F%3A48",
                {"nickname": "TV Sala", "known": True},
            )
            self.assertEqual(st, 200)
            self.assertEqual(upd["device"]["nickname"], "TV Sala")
            self.assertTrue(upd["device"]["known"])

            st, _ = _http_req(port, "POST", "/api/network/devices/invalid", {"nickname": "X"})
            self.assertEqual(st, 400)

            st, _ = _http_req(port, "POST", "/api/network/devices/11:22:33:44:55:66", {"nickname": "X"})
            self.assertEqual(st, 404)

            st, scanned = _http_req(port, "POST", "/api/network/scan")
            self.assertEqual(st, 200)
            self.assertTrue(scanned["ok"])
        finally:
            orig_mon.scan_lan = orig_scan
            srv.shutdown()
            srv.server_close()
            t.join(timeout=3)

    def test_speed_test_persistence_and_snapshot(self) -> None:
        events: list[tuple] = []
        mon = nm.HomeNetworkMonitor(
            speed_probe_fn=lambda: {
                "download_mbps": 185.4,
                "upload_mbps": 92.1,
                "ping_ms": 14.2,
                "server": "Cloudflare",
                "error": "",
            },
            event_logger=lambda k, l, t, d: events.append((k, l, t, d)),
        )
        snap = mon.run_speed_test(now=2000)
        self.assertEqual(len(snap["speed_tests"]), 1)
        self.assertAlmostEqual(snap["speed_tests"][0]["download_mbps"], 185.4)
        self.assertAlmostEqual(snap["speed_tests"][0]["upload_mbps"], 92.1)
        self.assertAlmostEqual(snap["speed_tests"][0]["ping_ms"], 14.2)
        self.assertTrue(any(e[0] == "speed_test" for e in events))

    def test_zero_emojis_in_network_monitor_files(self) -> None:
        targets = [
            PROJECT_ROOT / "backend" / "db.py",
            PROJECT_ROOT / "backend" / "network_monitor.py",
            PROJECT_ROOT / "backend" / "workers.py",
            PROJECT_ROOT / "backend" / "telegram_bot.py",
            PROJECT_ROOT / "backend" / "http" / "handlers.py",
            PROJECT_ROOT / "backend" / "http" / "router.py",
            PROJECT_ROOT / "frontend" / "index.html",
            PROJECT_ROOT / "frontend" / "js" / "router.js",
            PROJECT_ROOT / "frontend" / "js" / "api.js",
            PROJECT_ROOT / "frontend" / "js" / "store.js",
            PROJECT_ROOT / "frontend" / "js" / "main.js",
            PROJECT_ROOT / "frontend" / "js" / "views" / "rede.js",
            PROJECT_ROOT / "frontend" / "css" / "layout.css",
            PROJECT_ROOT / "frontend" / "css" / "components.css",
            PROJECT_ROOT / "docs" / "api-contract.md",
            PROJECT_ROOT / "tests" / "test_network_monitor.py",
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
