"""Automated unittest suite for Wake-on-Demand and auto-hibernation."""

from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import TestCase
import json
import socket
import sys
import tempfile
import threading
import time

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend import config as cfg  # noqa: E402
from backend import db  # noqa: E402
from backend import projects as proj_mod  # noqa: E402
from backend.http.router import DashboardRequestHandler, QuietThreadingHTTPServer  # noqa: E402
from backend.wake_on_demand import (  # noqa: E402
    WAKE_STATUS_PATH,
    WAKE_TRIGGER_PATH,
    WakeManager,
    is_expected_stop,
    is_project_protected,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _contains_emoji(text: str) -> list[str]:
    found = []
    for ch in text:
        cp = ord(ch)
        if 0x1F000 <= cp <= 0x1FAFF or 0x2600 <= cp <= 0x27BF or cp in (0xFE0F, 0x200D):
            found.append(f"U+{cp:04X}")
    return found


class _FakeUpstreamHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        return

    def do_GET(self) -> None:
        body = json.dumps(
            {
                "method": "GET",
                "path": self.path,
                "xfp": self.headers.get("X-Forwarded-Proto", ""),
                "host": self.headers.get("Host", ""),
            }
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", "a=1; Path=/")
        self.send_header("Set-Cookie", "b=2; Path=/; HttpOnly")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b""
        body = json.dumps(
            {
                "method": "POST",
                "path": self.path,
                "body": raw.decode("utf-8"),
                "xfp": self.headers.get("X-Forwarded-Proto", ""),
            }
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", "s1=ok; Path=/")
        self.send_header("Set-Cookie", "s2=ok; Path=/; HttpOnly")
        self.end_headers()
        self.wfile.write(body)


def _http_req(
    port: int,
    method: str,
    path: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, list[tuple[str, str]], bytes]:
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    hdrs = dict(headers or {})
    if body is not None and "Content-Length" not in hdrs:
        hdrs["Content-Length"] = str(len(body))
    try:
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, list(resp.getheaders()), resp.read()
    finally:
        conn.close()


class WakeOnDemandTestCase(TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)
        self._orig_db = db.DB_PATH
        self._orig_cfg_db = cfg.DB_PATH
        self._orig_projects_path = cfg.PROJECTS_CFG_PATH
        self._orig_cache = dict(cfg._projects_cache)
        self._orig_mtime = cfg._projects_mtime

        db.DB_PATH = self.tmp / "metrics.db"
        cfg.DB_PATH = db.DB_PATH
        cfg.PROJECTS_CFG_PATH = self.tmp / "projects.json"
        cfg._projects_cache = {}
        cfg._projects_mtime = None
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db
        cfg.DB_PATH = self._orig_cfg_db
        cfg.PROJECTS_CFG_PATH = self._orig_projects_path
        cfg._projects_cache = self._orig_cache
        cfg._projects_mtime = self._orig_mtime
        self._tmpdir.cleanup()

    def test_protected_projects_cannot_be_hibernated(self) -> None:
        self.assertTrue(is_project_protected("adguard"))
        self.assertTrue(is_project_protected("filebrowser"))
        self.assertFalse(is_project_protected("pedropad"))

        projects = {
            "adguard": {"name": "AdGuard Home", "dir": str(self.tmp), "port": 3003, "on_demand": True, "idle_seconds": 1},
            "filebrowser": {"name": "Arquivos", "dir": str(self.tmp), "port": 3004, "on_demand": True, "idle_seconds": 1},
        }
        cfg.save_projects(projects)

        ok_ag, _, _ = proj_mod.update_project_wake_config("adguard", on_demand=True, idle_minutes=5)
        ok_fb, _, _ = proj_mod.update_project_wake_config("filebrowser", on_demand=True, idle_minutes=5)
        self.assertFalse(ok_ag)
        self.assertFalse(ok_fb)

        stops: list[str] = []
        mgr = WakeManager(
            projects_loader=lambda: projects,
            status_fn=lambda _pid: "running",
            stop_fn=lambda pid: (stops.append(pid) or True, "OK"),
            event_logger=lambda *_a: None,
        )
        now = time.time()
        mgr.touch_activity("adguard", now - 3600)
        mgr.touch_activity("filebrowser", now - 3600)
        self.assertEqual(mgr.check_idle_projects(now=now), [])
        self.assertEqual(stops, [])

    def test_wake_on_demand_splash_lock_and_proxy_cycle(self) -> None:
        backend_port = _free_port()
        proxy_port = _free_port()
        events: list[tuple[str, str, str, str]] = []
        start_calls = 0
        start_lock = threading.Lock()
        upstream_box: dict[str, ThreadingHTTPServer] = {}
        allow_start = threading.Event()

        projects = {
            "demo": {
                "name": "Demo App",
                "dir": str(self.tmp),
                "port": backend_port,
                "proxy_port": proxy_port,
                "on_demand": True,
                "idle_minutes": 30,
            }
        }

        def fake_start(_pid: str) -> tuple[bool, str]:
            nonlocal start_calls
            with start_lock:
                start_calls += 1
            allow_start.wait(timeout=3.0)
            srv = ThreadingHTTPServer(("127.0.0.1", backend_port), _FakeUpstreamHandler)
            srv.daemon_threads = True
            upstream_box["srv"] = srv
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            return True, "OK"

        mgr = WakeManager(
            projects_loader=lambda: projects,
            start_fn=fake_start,
            status_fn=lambda _pid: "running" if "srv" in upstream_box else "stopped",
            event_logger=lambda k, l, t, d: events.append((k, l, t, d)),
            bind_host="127.0.0.1",
            ready_timeout_sec=10.0,
            poll_interval_sec=0.1,
        )
        mgr.start_proxies()
        try:
            # Real browser GET returns splash page without starting the container yet
            st, _, data = _http_req(
                proxy_port,
                "GET",
                "/inicial",
                headers={"Accept": "text/html", "User-Agent": "Mozilla/5.0"},
            )
            self.assertEqual(st, 503)
            html = data.decode("utf-8")
            self.assertIn("Iniciando Demo App...", html)
            self.assertIn(WAKE_TRIGGER_PATH, html)
            self.assertEqual(start_calls, 0)

            results: list[tuple[int, bytes]] = []
            res_lock = threading.Lock()

            def trigger() -> None:
                st_t, _, data_t = _http_req(
                    proxy_port,
                    "POST",
                    WAKE_TRIGGER_PATH,
                    body=b'{"path":"/inicial"}',
                    headers={
                        "Content-Type": "application/json",
                        "X-Wake-Trigger": "1",
                        "User-Agent": "Mozilla/5.0",
                    },
                )
                with res_lock:
                    results.append((st_t, data_t))

            threads = [threading.Thread(target=trigger) for _ in range(5)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)

            self.assertEqual(len(results), 5)
            self.assertEqual(start_calls, 1)
            for st_t, data_t in results:
                self.assertEqual(st_t, 202)
                self.assertTrue(json.loads(data_t.decode("utf-8"))["starting"])

            wake_events = [ev for ev in events if ev[0] == "wake_start"]
            self.assertEqual(len(wake_events), 1)
            self.assertIn("/inicial", wake_events[0][3])
            self.assertIn("Mozilla/5.0", wake_events[0][3])

            # While still starting, status endpoint returns ready=false
            st, _, raw = _http_req(proxy_port, "GET", WAKE_STATUS_PATH)
            self.assertEqual(st, 200)
            status_before = json.loads(raw.decode("utf-8"))
            self.assertFalse(status_before["ready"])
            self.assertTrue(status_before["starting"])

            # Let fake upstream start and poll until ready=true
            allow_start.set()
            ready = False
            for _ in range(40):
                st, _, raw = _http_req(proxy_port, "GET", WAKE_STATUS_PATH)
                if st == 200 and json.loads(raw.decode("utf-8")).get("ready"):
                    ready = True
                    break
                time.sleep(0.1)
            self.assertTrue(ready)

            # Proxy GET preserving query string, X-Forwarded-Proto, and multiple Set-Cookie headers
            st, hdrs, raw = _http_req(
                proxy_port,
                "GET",
                "/caminho?k=v",
                headers={"X-Forwarded-Proto": "https"},
            )
            self.assertEqual(st, 200)
            payload = json.loads(raw.decode("utf-8"))
            self.assertEqual(payload["path"], "/caminho?k=v")
            self.assertEqual(payload["xfp"], "https")
            cookies = [v for k, v in hdrs if k.lower() == "set-cookie"]
            self.assertEqual(len(cookies), 2)

            # Proxy POST preserving body and multiple Set-Cookie headers
            st, hdrs, raw = _http_req(
                proxy_port,
                "POST",
                "/submit",
                body=b'{"hello":"world"}',
                headers={"Content-Type": "application/json", "X-Forwarded-Proto": "https"},
            )
            self.assertEqual(st, 200)
            post_payload = json.loads(raw.decode("utf-8"))
            self.assertEqual(post_payload["body"], '{"hello":"world"}')
            self.assertEqual(post_payload["xfp"], "https")
            self.assertEqual(len([v for k, v in hdrs if k.lower() == "set-cookie"]), 2)

            self.assertIsNotNone(mgr.get_state_snapshot("demo")["last_activity"])
            self.assertTrue(any(ev[0] == "wake_start" for ev in events))
        finally:
            mgr.stop_proxies()
            srv = upstream_box.get("srv")
            if srv is not None:
                srv.shutdown()
                srv.server_close()

    def test_bots_and_probes_do_not_wake_container(self) -> None:
        backend_port = _free_port()
        proxy_port = _free_port()
        start_calls = 0
        projects = {
            "demo": {
                "name": "Demo App",
                "dir": str(self.tmp),
                "port": backend_port,
                "proxy_port": proxy_port,
                "on_demand": True,
                "idle_minutes": 30,
            }
        }

        def fake_start(_pid: str) -> tuple[bool, str]:
            nonlocal start_calls
            start_calls += 1
            return True, "OK"

        mgr = WakeManager(
            projects_loader=lambda: projects,
            start_fn=fake_start,
            status_fn=lambda _pid: "stopped",
            event_logger=lambda *_a: None,
            bind_host="127.0.0.1",
        )
        mgr.start_proxies()
        try:
            browser_hdrs = {"Accept": "text/html", "User-Agent": "Mozilla/5.0"}
            blocked_cases = [
                ("GET", "/.env", browser_hdrs, 404),
                ("GET", "/robots.txt", browser_hdrs, 404),
                ("GET", "/wp-login.php", browser_hdrs, 404),
                ("HEAD", "/", browser_hdrs, 404),
                ("GET", "/", {"Accept": "text/html", "User-Agent": "CensysInspect/1.1"}, 404),
                ("GET", "/", {"Accept": "text/html", "User-Agent": "WhatsApp/2.23"}, 404),
                ("POST", WAKE_TRIGGER_PATH, {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}, 403),
            ]
            for method, path, hdrs, expected_status in blocked_cases:
                body = b'{"path":"/"}' if method == "POST" else None
                st, _, _ = _http_req(proxy_port, method, path, body=body, headers=hdrs)
                self.assertEqual(st, expected_status, f"Failed case: {method} {path} {hdrs}")
            self.assertEqual(start_calls, 0)
        finally:
            mgr.stop_proxies()

    def test_on_demand_disabled_returns_503_without_starting(self) -> None:
        backend_port = _free_port()
        proxy_port = _free_port()
        start_calls = 0
        projects = {
            "offapp": {
                "name": "Off App",
                "dir": str(self.tmp),
                "port": backend_port,
                "proxy_port": proxy_port,
                "on_demand": False,
                "idle_minutes": 30,
            }
        }
        mgr = WakeManager(
            projects_loader=lambda: projects,
            start_fn=lambda _pid: (True, "OK"),
            bind_host="127.0.0.1",
        )
        mgr._start_fn = lambda _pid: (start_calls := start_calls + 1) and (True, "OK")
        mgr.start_proxies()
        try:
            st, _, raw = _http_req(proxy_port, "GET", "/", headers={"Accept": "text/html"})
            self.assertEqual(st, 503)
            self.assertIn("desligado", raw.decode("utf-8"))
            self.assertEqual(start_calls, 0)
        finally:
            mgr.stop_proxies()

    def test_auto_hibernate_stops_idle_project_and_logs_system_event(self) -> None:
        projects = {
            "idleapp": {
                "name": "Idle App",
                "dir": str(self.tmp),
                "port": 3999,
                "on_demand": True,
                "idle_minutes": 1,
            }
        }
        stops: list[str] = []
        mgr = WakeManager(
            projects_loader=lambda: projects,
            status_fn=lambda _pid: "running",
            stop_fn=lambda pid: (stops.append(pid) or True, "OK"),
            container_names_fn=lambda _pid, _meta: ["idle-container-1"],
            event_logger=db.insert_system_event,
        )
        now = time.time()
        # First check initializes last_activity grace period without stopping
        self.assertEqual(mgr.check_idle_projects(now=now), [])
        self.assertEqual(stops, [])

        # Still inside timeout
        self.assertEqual(mgr.check_idle_projects(now=now + 30), [])
        self.assertEqual(stops, [])

        # Exceeds 60s timeout
        hibernated = mgr.check_idle_projects(now=now + 65)
        self.assertEqual(hibernated, ["idleapp"])
        self.assertEqual(stops, ["idleapp"])
        self.assertTrue(is_expected_stop("idle-container-1"))

        events = db.read_system_events(10)
        self.assertTrue(any(e["kind"] == "auto_hibernate" and e["target"] == "idleapp" for e in events))

    def test_dashboard_wake_config_api_and_stats(self) -> None:
        cfg.save_projects(
            {
                "adguard": {"name": "AdGuard Home", "dir": str(self.tmp), "port": 3003, "public_url": None},
                "app1": {"name": "App Um", "dir": str(self.tmp), "port": _free_port(), "public_url": None, "on_demand": False, "idle_minutes": 30},
            }
        )
        srv = QuietThreadingHTTPServer(("127.0.0.1", 0), DashboardRequestHandler)
        dash_port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            # Valid update
            st, _, raw = _http_req(
                dash_port,
                "POST",
                "/api/projects/app1/wake-config",
                body=json.dumps({"on_demand": True, "idle_minutes": 15}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(st, 200)
            data = json.loads(raw.decode("utf-8"))
            self.assertTrue(data["ok"])
            self.assertTrue(data["project"]["on_demand"])
            self.assertEqual(data["project"]["idle_minutes"], 15)

            # Protected project rejected
            st, _, _ = _http_req(
                dash_port,
                "POST",
                "/api/projects/adguard/wake-config",
                body=json.dumps({"on_demand": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(st, 400)

            # Invalid idle_minutes rejected
            st, _, _ = _http_req(
                dash_port,
                "POST",
                "/api/projects/app1/wake-config",
                body=json.dumps({"idle_minutes": 0}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(st, 400)

            # Stats contains new project fields
            st, _, raw = _http_req(dash_port, "GET", "/api/stats")
            self.assertEqual(st, 200)
            stats = json.loads(raw.decode("utf-8"))
            app1 = next(p for p in stats["projects"] if p["id"] == "app1")
            self.assertIn("proxy_port", app1)
            self.assertIn("on_demand", app1)
            self.assertIn("idle_minutes", app1)
            self.assertTrue(app1["on_demand"])
        finally:
            proj_mod.wake_manager.stop_proxies()
            srv.shutdown()
            srv.server_close()
            t.join(timeout=3)

    def test_zero_emojis_in_modified_files(self) -> None:
        targets = [
            PROJECT_ROOT / "server.py",
            PROJECT_ROOT / "projects.example.json",
            PROJECT_ROOT / "docs" / "api-contract.md",
            PROJECT_ROOT / "backend" / "config.py",
            PROJECT_ROOT / "backend" / "wake_on_demand.py",
            PROJECT_ROOT / "backend" / "projects.py",
            PROJECT_ROOT / "backend" / "workers.py",
            PROJECT_ROOT / "backend" / "http" / "handlers.py",
            PROJECT_ROOT / "backend" / "http" / "router.py",
            PROJECT_ROOT / "frontend" / "js" / "api.js",
            PROJECT_ROOT / "frontend" / "js" / "views" / "sistemas.js",
            PROJECT_ROOT / "frontend" / "css" / "components.css",
            PROJECT_ROOT / "tests" / "test_wake_on_demand.py",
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
