"""Declarative HTTP router and ThreadingHTTPServer request handler."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable
from urllib.parse import urlparse
import json
import re

from backend.http.handlers import (
    MAX_JSON_BODY_BYTES,
    RequestContext,
    handle_get_history,
    handle_get_network_monitor,
    handle_get_project_logs,
    handle_get_router_logs,
    handle_get_stats,
    handle_post_alerts_config,
    handle_post_alerts_notify,
    handle_post_alerts_test,
    handle_post_backlight,
    handle_post_monitor_cebraspe,
    handle_post_network_device,
    handle_post_network_scan,
    handle_post_network_speedtest,
    handle_post_power,
    handle_post_project_action,
    handle_post_project_wake_config,
    handle_post_router_logs_clear,
    handle_post_screen,
)
from backend.http.static import resolve_static_file

RouteHandler = Callable[[RequestContext, tuple[str, ...]], tuple[int, dict]]

ROUTES: tuple[tuple[str, re.Pattern[str], RouteHandler], ...] = (
    ("GET", re.compile(r"^/api/stats$"), handle_get_stats),
    ("GET", re.compile(r"^/api/history$"), handle_get_history),
    ("GET", re.compile(r"^/api/network$"), handle_get_network_monitor),
    ("POST", re.compile(r"^/api/network/scan$"), handle_post_network_scan),
    ("POST", re.compile(r"^/api/network/speedtest$"), handle_post_network_speedtest),
    ("POST", re.compile(r"^/api/network/devices/([^/]+)$"), handle_post_network_device),
    ("GET", re.compile(r"^/api/network/router-logs$"), handle_get_router_logs),
    ("POST", re.compile(r"^/api/network/router-logs/clear$"), handle_post_router_logs_clear),
    ("GET", re.compile(r"^/api/projects/([^/]+)/logs$"), handle_get_project_logs),
    ("POST", re.compile(r"^/api/projects/([^/]+)/(start|stop)$"), handle_post_project_action),
    ("POST", re.compile(r"^/api/projects/([^/]+)/wake-config$"), handle_post_project_wake_config),
    ("POST", re.compile(r"^/api/monitors/cebraspe/(start|stop)$"), handle_post_monitor_cebraspe),
    ("POST", re.compile(r"^/api/screen/(on|off)$"), handle_post_screen),
    ("POST", re.compile(r"^/api/backlight/([^/]+)$"), handle_post_backlight),
    ("POST", re.compile(r"^/api/alerts/config$"), handle_post_alerts_config),
    ("POST", re.compile(r"^/api/alerts/test$"), handle_post_alerts_test),
    ("POST", re.compile(r"^/api/alerts/notify$"), handle_post_alerts_notify),
    ("POST", re.compile(r"^/api/power/(reboot|shutdown)$"), handle_post_power),
)


def match_route(method: str, path: str) -> tuple[RouteHandler | None, tuple[str, ...]]:
    """Match an HTTP method and normalized URL path against the route table."""
    normalized = path.rstrip("/") if path != "/" else "/"
    for route_method, pattern, handler in ROUTES:
        if route_method == method:
            matched = pattern.match(normalized)
            if matched:
                return handler, matched.groups()
    return None, ()


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that suppresses benign client disconnect tracebacks."""

    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:
        import sys

        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)


class DashboardRequestHandler(BaseHTTPRequestHandler):
    """HTTP handler dispatching API JSON routes and static frontend assets."""

    server_version = "HomeLabDashboard/2.0"

    def _write_bytes(
        self,
        code: int,
        body: bytes,
        content_type: str,
        cache_control: str = "no-store",
        head_only: bool = False,
    ) -> None:
        try:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", cache_control)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if not head_only:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def _send_json(self, code: int, data: dict) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._write_bytes(code, body, "application/json; charset=utf-8", "no-store")

    def _dispatch_api(self, method: str, parsed) -> bool:
        handler, params = match_route(method, parsed.path)
        if handler is None:
            if parsed.path == "/api" or parsed.path.startswith("/api/"):
                self._send_json(404, {"ok": False, "message": "Rota não encontrada"})
                return True
            return False

        body_bytes = b""
        if method == "POST":
            raw_len = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_len)
            except ValueError:
                self._send_json(400, {"ok": False, "message": "Content-Length inválido"})
                return True
            if length < 0 or length > MAX_JSON_BODY_BYTES:
                self._send_json(400, {"ok": False, "message": "Corpo da requisição excede o limite"})
                return True
            if length > 0:
                body_bytes = self.rfile.read(length)

        client_ip = self.client_address[0] if self.client_address else ""
        ctx = RequestContext(
            path=parsed.path,
            query=parsed.query,
            body_bytes=body_bytes,
            client_ip=client_ip,
        )
        try:
            code, payload = handler(ctx, params)
        except Exception as exc:
            code, payload = 500, {"ok": False, "message": f"Erro interno: {exc}"}
        self._send_json(code, payload)
        return True

    def _serve_static(self, url_path: str, head_only: bool = False) -> None:
        file_path, mime_type = resolve_static_file(url_path)
        if file_path is None:
            self._write_bytes(
                404,
                b"Not Found",
                "text/plain; charset=utf-8",
                head_only=head_only,
            )
            return
        try:
            data = file_path.read_bytes()
        except OSError:
            self._write_bytes(
                404,
                b"Not Found",
                "text/plain; charset=utf-8",
                head_only=head_only,
            )
            return
        cache = "public, max-age=86400" if "/vendor/" in url_path else "no-cache"
        self._write_bytes(200, data, mime_type, cache_control=cache, head_only=head_only)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if self._dispatch_api("GET", parsed):
            return
        self._serve_static(parsed.path, head_only=False)

    def do_HEAD(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api" or parsed.path.startswith("/api/"):
            self._write_bytes(405, b"", "application/json; charset=utf-8", head_only=True)
            return
        self._serve_static(parsed.path, head_only=True)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if self._dispatch_api("POST", parsed):
            return
        self._send_json(404, {"ok": False, "message": "Rota não encontrada"})

    def log_message(self, format: str, *args) -> None:
        return
