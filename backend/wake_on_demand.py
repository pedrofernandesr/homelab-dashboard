"""Wake-on-Demand reverse proxy and idle auto-hibernation manager."""

from dataclasses import dataclass, field
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse
import http.client
import json
import subprocess
import sys
import threading
import time

from backend.config import load_projects
from backend.db import insert_system_event

PROTECTED_PROJECT_IDS = frozenset({"adguard", "filebrowser"})
DEFAULT_IDLE_MINUTES = 30
WAKE_READY_TIMEOUT_SEC = 90.0
WAKE_POLL_INTERVAL_SEC = 0.5
WAKE_STATUS_PATH = "/__homelab_wake_status"
WAKE_TRIGGER_PATH = "/__homelab_wake_trigger"
PROXY_CHUNK_BYTES = 65536

_BOT_UA_MARKERS = (
    "bot",
    "crawler",
    "spider",
    "censys",
    "shodan",
    "zgrab",
    "masscan",
    "nmap",
    "nikto",
    "sqlmap",
    "nuclei",
    "python-requests",
    "python-urllib",
    "go-http-client",
    "curl/",
    "wget/",
    "libwww",
    "scrapy",
    "headless",
    "whatsapp",
    "telegrambot",
    "facebookexternalhit",
    "discordbot",
    "slackbot",
    "applebot",
    "bingpreview",
    "semrush",
    "ahrefs",
    "mj12bot",
    "petalbot",
    "bytespider",
    "gptbot",
    "claudebot",
    "openai",
    "perplexity",
)

_BLOCKED_PATHS = frozenset(
    {
        "/robots.txt",
        "/favicon.ico",
        "/sitemap.xml",
        "/ads.txt",
        "/security.txt",
    }
)

_BLOCKED_PREFIXES = (
    "/.well-known/",
    "/.git",
    "/.env",
    "/wp-",
    "/phpmyadmin",
    "/cgi-bin",
    "/actuator",
    "/vendor/",
)

_BLOCKED_EXTENSIONS = (
    ".php",
    ".asp",
    ".aspx",
    ".jsp",
    ".sql",
    ".bak",
    ".zip",
    ".tar",
    ".gz",
    ".env",
    ".yml",
    ".yaml",
    ".ini",
    ".conf",
    ".log",
    ".ico",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".map",
    ".txt",
    ".xml",
)


def _is_bot_user_agent(ua: str) -> bool:
    clean = (ua or "").strip().lower()
    if not clean:
        return True
    return any(marker in clean for marker in _BOT_UA_MARKERS)


def is_bot_or_probe_request(method: str, path: str, headers) -> tuple[bool, str]:
    """Return (True, reason) when a request to a stopped app looks like a bot, scanner, or asset probe."""
    if str(method or "").upper() != "GET":
        return True, f"method:{method}"

    clean_path = (path or "/").lower().split("?", 1)[0]
    if clean_path in _BLOCKED_PATHS:
        return True, f"path:{clean_path}"
    for prefix in _BLOCKED_PREFIXES:
        if clean_path.startswith(prefix):
            return True, f"prefix:{prefix}"
    if clean_path.endswith(_BLOCKED_EXTENSIONS):
        return True, "ext"

    ua = headers.get("User-Agent", "") if headers is not None else ""
    if _is_bot_user_agent(ua):
        return True, "ua"

    accept = (headers.get("Accept", "") if headers is not None else "").lower()
    if accept and "text/html" not in accept:
        return True, "accept"

    return False, ""

HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)

_expected_stops_lock = threading.Lock()
_expected_stops: dict[str, float] = {}


def is_project_protected(pid: str, meta: dict | None = None) -> bool:
    """Return True if the project must never be auto-hibernated."""
    if str(pid).lower() in PROTECTED_PROJECT_IDS:
        return True
    if isinstance(meta, dict) and bool(meta.get("protected", False)):
        return True
    return False


def resolve_proxy_port(pid: str, meta: dict) -> int | None:
    """Return the Wake-on-Demand proxy port for a project, or None if protected/invalid."""
    if not isinstance(meta, dict) or is_project_protected(pid, meta):
        return None
    raw_proxy = meta.get("proxy_port")
    if raw_proxy is not None:
        try:
            port = int(raw_proxy)
            return port if 1 <= port <= 65535 else None
        except (TypeError, ValueError):
            return None
    raw_port = meta.get("port")
    try:
        target = int(raw_port)
    except (TypeError, ValueError):
        return None
    proxy_port = target + 1000
    return proxy_port if 1 <= proxy_port <= 65535 else None


def mark_expected_stops(names: list[str], ttl_sec: float = 90.0) -> None:
    """Mark container names as intentionally stopping so alerts_monitor skips false alarms."""
    expire = time.time() + max(5.0, float(ttl_sec))
    with _expected_stops_lock:
        _prune_expected_stops_locked(time.time())
        for name in names:
            clean = str(name).strip()
            if clean:
                _expected_stops[clean] = expire


def is_expected_stop(name: str) -> bool:
    """Check whether a container stop was triggered intentionally by the dashboard/hibernator."""
    now = time.time()
    with _expected_stops_lock:
        _prune_expected_stops_locked(now)
        expire = _expected_stops.get(str(name).strip())
        return bool(expire is not None and expire > now)


def _prune_expected_stops_locked(now: float) -> None:
    expired = [k for k, v in _expected_stops.items() if v <= now]
    for k in expired:
        _expected_stops.pop(k, None)


def list_project_container_names(proj_dir: Path | None) -> list[str]:
    """Return Docker Compose container names for the given project directory."""
    if proj_dir is None or not proj_dir.is_dir():
        return []
    try:
        res = subprocess.run(
            ["docker", "compose", "ps", "-a", "--format", "{{.Name}}"],
            cwd=str(proj_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if res.returncode != 0 or not res.stdout:
            return []
        return [line.strip() for line in res.stdout.splitlines() if line.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


def probe_backend_http(port: int, host: str = "127.0.0.1", timeout: float = 1.5) -> bool:
    """Return True if the upstream backend responds with HTTP 200..399."""
    conn = http.client.HTTPConnection(host, int(port), timeout=timeout)
    try:
        conn.request("GET", "/", headers={"Connection": "close"})
        resp = conn.getresponse()
        resp.read(128)
        return 200 <= resp.status < 400
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def render_waking_html(
    app_name: str,
    original_path: str = "/",
    auto_trigger: bool = True,
) -> bytes:
    """Render a lightweight dark-mode splash page that triggers wake via JS and polls readiness."""
    safe_name = escape(str(app_name))
    safe_status_url = escape(WAKE_STATUS_PATH)
    safe_trigger_url = escape(WAKE_TRIGGER_PATH)
    safe_target = escape(original_path or "/")
    js_target = json.dumps(str(original_path or "/"))
    js_auto = "true" if auto_trigger else "false"
    doc = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="dark">
  <title>Iniciando {safe_name}</title>
  <style>
    :root {{
      --bg: #0b0e14;
      --surface: #131823;
      --border: #252e40;
      --text: #e6ebf5;
      --muted: #9aa4b8;
      --accent: #3dd6c6;
      --error: #f87171;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      height: 100%;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
    body {{
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 24px;
    }}
    .card {{
      width: 100%;
      max-width: 420px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 28px 24px;
      text-align: center;
    }}
    .spinner {{
      width: 40px;
      height: 40px;
      margin: 0 auto 18px;
      color: var(--accent);
      animation: spin 1s linear infinite;
    }}
    h1 {{
      margin: 0 0 8px;
      font-size: 1.25rem;
      font-weight: 600;
      letter-spacing: -0.015em;
    }}
    p {{
      margin: 0;
      color: var(--muted);
      font-size: 0.94rem;
      line-height: 1.5;
    }}
    .meta {{
      margin-top: 16px;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 0.85rem;
      color: var(--muted);
      font-variant-numeric: tabular-nums;
    }}
    .err {{
      margin-top: 14px;
      color: var(--error);
      font-size: 0.88rem;
      display: none;
    }}
    .err.visible {{ display: block; }}
    .start-btn {{
      margin-top: 16px;
      padding: 10px 18px;
      border-radius: 8px;
      border: 1px solid var(--accent);
      background: transparent;
      color: var(--accent);
      font-size: 0.92rem;
      font-weight: 600;
      cursor: pointer;
    }}
    @keyframes spin {{
      to {{ transform: rotate(360deg); }}
    }}
    @media (prefers-reduced-motion: reduce) {{
      .spinner {{ animation: none; }}
    }}
  </style>
</head>
<body>
  <main class="card" role="status" aria-live="polite" data-target="{safe_target}">
    <svg class="spinner" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
      <path d="M21 12a9 9 0 1 1-6.219-8.56"/>
    </svg>
    <h1>Iniciando {safe_name}...</h1>
    <p>O container estava hibernando para economizar memoria. Voce sera redirecionado automaticamente assim que estiver pronto.</p>
    <div class="meta" id="elapsed">Aguardando resposta...</div>
    <div class="err" id="errorBox"></div>
    <noscript>
      <form method="POST" action="{safe_trigger_url}">
        <button type="submit" class="start-btn">Iniciar aplicativo</button>
      </form>
    </noscript>
  </main>
  <script>
    (function () {{
      var elapsedEl = document.getElementById("elapsed");
      var errorBox = document.getElementById("errorBox");
      function poll() {{
        fetch("{safe_status_url}", {{ cache: "no-store" }})
          .then(function (r) {{ return r.json(); }})
          .then(function (d) {{
            if (d && d.ready) {{
              window.location.replace(window.location.href);
              return;
            }}
            if (d && typeof d.elapsed_sec === "number") {{
              elapsedEl.textContent = "Tempo decorrido: " + Math.max(0, Math.round(d.elapsed_sec)) + "s";
            }}
            if (d && d.error) {{
              errorBox.textContent = d.error;
              errorBox.classList.add("visible");
            }}
          }})
          .catch(function () {{}})
          .finally(function () {{
            setTimeout(poll, 2000);
          }});
      }}
      function trigger() {{
        if (!{js_auto}) {{
          setTimeout(poll, 1200);
          return;
        }}
        fetch("{safe_trigger_url}", {{
          method: "POST",
          headers: {{
            "Content-Type": "application/json",
            "X-Wake-Trigger": "1"
          }},
          body: JSON.stringify({{ path: {js_target} }}),
          cache: "no-store"
        }})
          .then(function (r) {{ return r.json(); }})
          .then(function (d) {{
            if (d && d.ready) {{
              window.location.replace(window.location.href);
              return;
            }}
            if (d && !d.ok && d.message) {{
              errorBox.textContent = d.message;
              errorBox.classList.add("visible");
            }}
          }})
          .catch(function () {{}})
          .finally(function () {{
            setTimeout(poll, 1200);
          }});
      }}
      trigger();
    }})();
  </script>
</body>
</html>
"""
    return doc.encode("utf-8")


def render_stopped_html(app_name: str) -> bytes:
    """Render a minimal dark-mode page when a non-on-demand app is stopped."""
    safe_name = escape(str(app_name))
    doc = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="dark">
  <title>{safe_name} desligado</title>
  <style>
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      height: 100%;
      background: #0b0e14;
      color: #e6ebf5;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
    body {{
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 24px;
    }}
    .card {{
      width: 100%;
      max-width: 420px;
      background: #131823;
      border: 1px solid #252e40;
      border-radius: 14px;
      padding: 28px 24px;
      text-align: center;
    }}
    svg {{ color: #9aa4b8; margin-bottom: 14px; }}
    h1 {{ margin: 0 0 8px; font-size: 1.2rem; font-weight: 600; }}
    p {{ margin: 0; color: #9aa4b8; font-size: 0.94rem; line-height: 1.5; }}
  </style>
</head>
<body>
  <main class="card">
    <svg viewBox="0 0 24 24" width="36" height="36" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
      <circle cx="12" cy="12" r="9"/>
      <path d="M12 8v4M12 16h.01"/>
    </svg>
    <h1>{safe_name} esta desligado</h1>
    <p>Inicie o container pelo painel Home Lab ou ative o modo Wake-on-Demand para iniciar automaticamente.</p>
  </main>
</body>
</html>
"""
    return doc.encode("utf-8")


def _prefers_json(accept_header: str) -> bool:
    accept = (accept_header or "").lower()
    return "application/json" in accept and "text/html" not in accept


@dataclass
class _ProjectWakeState:
    lock: threading.Lock = field(default_factory=threading.Lock)
    starting: bool = False
    start_error: str | None = None
    started_at: float | None = None
    last_activity: float | None = None


class _QuietProxyServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)


def _default_start_fn(pid: str) -> tuple[bool, str]:
    from backend.projects import control_project

    return control_project(pid, "start")


def _default_stop_fn(pid: str) -> tuple[bool, str]:
    from backend.projects import control_project

    return control_project(pid, "stop")


def _default_status_fn(pid: str) -> str:
    from backend.projects import read_project_status

    return read_project_status(pid)


def _default_event_logger(kind: str, level: str, target: str, detail: str) -> None:
    insert_system_event(kind, level, target, detail)


def _default_container_names_fn(pid: str, meta: dict) -> list[str]:
    raw_dir = meta.get("dir")
    if not isinstance(raw_dir, str) or not raw_dir.strip():
        return []
    return list_project_container_names(Path(raw_dir))


class WakeManager:
    """Manages per-project Wake-on-Demand reverse proxies and idle auto-hibernation."""

    def __init__(
        self,
        *,
        projects_loader: Callable[[], dict] = load_projects,
        start_fn: Callable[[str], tuple[bool, str]] = _default_start_fn,
        stop_fn: Callable[[str], tuple[bool, str]] = _default_stop_fn,
        status_fn: Callable[[str], str] = _default_status_fn,
        probe_fn: Callable[[int], bool] = probe_backend_http,
        event_logger: Callable[[str, str, str, str], None] = _default_event_logger,
        container_names_fn: Callable[[str, dict], list[str]] = _default_container_names_fn,
        bind_host: str = "0.0.0.0",
        upstream_host: str = "127.0.0.1",
        ready_timeout_sec: float = WAKE_READY_TIMEOUT_SEC,
        poll_interval_sec: float = WAKE_POLL_INTERVAL_SEC,
    ) -> None:
        self._projects_loader = projects_loader
        self._start_fn = start_fn
        self._stop_fn = stop_fn
        self._status_fn = status_fn
        self._probe_fn = probe_fn
        self._event_logger = event_logger
        self._container_names_fn = container_names_fn
        self._bind_host = bind_host
        self._upstream_host = upstream_host
        self._ready_timeout_sec = float(ready_timeout_sec)
        self._poll_interval_sec = float(poll_interval_sec)

        self._states_lock = threading.Lock()
        self._states: dict[str, _ProjectWakeState] = {}
        self._proxies_lock = threading.Lock()
        # proxy_port -> (server, thread, pid, target_port)
        self._proxies: dict[int, tuple[_QuietProxyServer, threading.Thread, str, int]] = {}

    def _get_state(self, pid: str) -> _ProjectWakeState:
        with self._states_lock:
            st = self._states.get(pid)
            if st is None:
                st = _ProjectWakeState()
                self._states[pid] = st
            return st

    def touch_activity(self, pid: str, now: float | None = None) -> None:
        """Record recent HTTP or manual activity for a project."""
        st = self._get_state(pid)
        ts = time.time() if now is None else float(now)
        with self._states_lock:
            st.last_activity = ts

    def clear_activity(self, pid: str) -> None:
        """Clear activity and waking flags after a project stops."""
        st = self._get_state(pid)
        with self._states_lock:
            st.last_activity = None
            st.starting = False
            st.started_at = None
            st.start_error = None

    def get_state_snapshot(self, pid: str, now: float | None = None) -> dict:
        """Return a serializable snapshot of a project's wake/idle state."""
        st = self._get_state(pid)
        cur = time.time() if now is None else float(now)
        with self._states_lock:
            last_act = st.last_activity
            waking = st.starting
            err = st.start_error
        idle_sec = max(0, int(cur - last_act)) if last_act is not None else None
        return {
            "waking": waking,
            "last_activity": int(last_act) if last_act is not None else None,
            "idle_seconds": idle_sec,
            "start_error": err,
        }

    def ensure_starting(self, pid: str, meta: dict, trigger_info: str = "") -> bool:
        """Trigger a background start for pid if not already starting. Returns True if launched."""
        st = self._get_state(pid)
        with st.lock:
            if st.starting:
                return False
            now = time.time()
            st.starting = True
            st.start_error = None
            st.started_at = now
            st.last_activity = now

        name = str(meta.get("name", pid))
        clean_info = str(trigger_info or "").strip()[:180]
        detail = f"Wake-on-Demand iniciando {name} ({clean_info})" if clean_info else f"Wake-on-Demand iniciando {name}"
        self._event_logger("wake_start", "info", pid, detail)
        thread = threading.Thread(
            target=self._wake_worker,
            args=(pid, dict(meta)),
            name=f"wake_{pid}",
            daemon=True,
        )
        thread.start()
        return True

    def _wake_worker(self, pid: str, meta: dict) -> None:
        st = self._get_state(pid)
        name = str(meta.get("name", pid))
        try:
            target_port = int(meta.get("port", 0))
        except (TypeError, ValueError):
            target_port = 0

        try:
            ok, msg = self._start_fn(pid)
            if not ok:
                err_text = str(msg or "Falha ao iniciar container")[:200]
                with st.lock:
                    st.start_error = err_text
                    st.starting = False
                self._event_logger("wake_error", "warn", pid, f"Falha ao iniciar {name}: {err_text}")
                return

            deadline = time.time() + self._ready_timeout_sec
            ready = False
            while time.time() < deadline:
                if target_port > 0 and self._probe_fn(target_port):
                    ready = True
                    break
                time.sleep(self._poll_interval_sec)

            with st.lock:
                st.starting = False
                st.last_activity = time.time()
                if ready:
                    st.start_error = None
                else:
                    st.start_error = "Tempo limite aguardando resposta HTTP do app."

            if ready:
                self._event_logger("wake_ready", "ok", pid, f"{name} pronto na porta {target_port}")
            else:
                self._event_logger(
                    "wake_error",
                    "warn",
                    pid,
                    f"{name} iniciou, mas a porta {target_port} nao respondeu no prazo.",
                )
        except Exception as exc:
            err_text = str(exc)[:200]
            with st.lock:
                st.start_error = err_text
                st.starting = False
            self._event_logger("wake_error", "warn", pid, f"Erro inesperado ao iniciar {name}: {err_text}")

    def _build_proxy_handler(self, pid: str, target_port: int):
        manager = self

        class ProjectProxyHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "HomeLabWakeProxy/1.0"

            def log_message(self, format: str, *args) -> None:
                return

            def _get_meta(self) -> dict:
                projects = manager._projects_loader()
                meta = projects.get(pid)
                return meta if isinstance(meta, dict) else {"name": pid, "port": target_port}

            def _send_bytes(
                self,
                status: int,
                body: bytes,
                content_type: str,
                extra_headers: list[tuple[str, str]] | None = None,
            ) -> None:
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    if extra_headers:
                        for k, v in extra_headers:
                            self.send_header(k, v)
                    self.end_headers()
                    if self.command != "HEAD" and body:
                        self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    return

            def _send_waking(self, meta: dict, auto_trigger: bool = True) -> None:
                name = str(meta.get("name", pid))
                if _prefers_json(self.headers.get("Accept", "")):
                    payload = json.dumps(
                        {
                            "ok": False,
                            "waking": True,
                            "app": name,
                            "message": f"Iniciando {name}...",
                        },
                        ensure_ascii=False,
                    ).encode("utf-8")
                    self._send_bytes(
                        503,
                        payload,
                        "application/json; charset=utf-8",
                        [("Retry-After", "2")],
                    )
                    return
                html_bytes = render_waking_html(name, self.path, auto_trigger=auto_trigger)
                self._send_bytes(
                    503,
                    html_bytes,
                    "text/html; charset=utf-8",
                    [("Retry-After", "2")],
                )

            def _handle_trigger_endpoint(self, meta: dict) -> None:
                if self.command != "POST":
                    raw = json.dumps({"ok": False, "message": "Metodo nao permitido."}, ensure_ascii=False).encode("utf-8")
                    self._send_bytes(405, raw, "application/json; charset=utf-8")
                    return

                on_demand = bool(meta.get("on_demand", False)) and not is_project_protected(pid, meta)
                if not on_demand:
                    raw = json.dumps({"ok": False, "message": "Wake-on-Demand desativado."}, ensure_ascii=False).encode("utf-8")
                    self._send_bytes(403, raw, "application/json; charset=utf-8")
                    return

                ua = self.headers.get("User-Agent", "")
                ctype = (self.headers.get("Content-Type", "") or "").lower()
                is_form = "application/x-www-form-urlencoded" in ctype
                has_trigger_hdr = self.headers.get("X-Wake-Trigger", "") == "1"
                if _is_bot_user_agent(ua) or (not has_trigger_hdr and not is_form):
                    raw = json.dumps({"ok": False, "message": "Requisicao de ativacao recusada."}, ensure_ascii=False).encode("utf-8")
                    self._send_bytes(403, raw, "application/json; charset=utf-8")
                    return

                body = b""
                raw_len = self.headers.get("Content-Length")
                if raw_len is not None:
                    try:
                        length = int(raw_len)
                    except ValueError:
                        length = 0
                    if 0 < length <= 4096:
                        body = self.rfile.read(length)

                req_path = "/"
                if body and "application/json" in ctype:
                    try:
                        parsed_body = json.loads(body.decode("utf-8"))
                        if isinstance(parsed_body, dict) and parsed_body.get("path"):
                            req_path = str(parsed_body["path"])[:80]
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        pass

                if manager._probe_fn(target_port):
                    if is_form:
                        self._send_bytes(303, b"", "text/plain; charset=utf-8", [("Location", "/")])
                    else:
                        raw = json.dumps({"ok": True, "ready": True, "starting": False}).encode("utf-8")
                        self._send_bytes(200, raw, "application/json; charset=utf-8")
                    return

                xff = (self.headers.get("X-Forwarded-For", "") or "").split(",")[0].strip()
                client_ip = xff or (self.client_address[0] if self.client_address else "?")
                ua_short = (ua or "").strip()[:60]
                trigger_info = f"path={req_path} ip={client_ip} ua={ua_short}"

                manager.ensure_starting(pid, meta, trigger_info=trigger_info)
                manager.touch_activity(pid)

                if is_form:
                    self._send_bytes(303, b"", "text/plain; charset=utf-8", [("Location", "/")])
                else:
                    raw = json.dumps({"ok": True, "ready": False, "starting": True}).encode("utf-8")
                    self._send_bytes(202, raw, "application/json; charset=utf-8")

            def _handle_status_endpoint(self, meta: dict) -> None:
                st = manager._get_state(pid)
                ready = manager._probe_fn(target_port)
                now = time.time()
                with st.lock:
                    if ready and st.starting:
                        st.starting = False
                        st.start_error = None
                        st.last_activity = now
                    elapsed = (now - st.started_at) if st.started_at is not None else 0.0
                    payload = {
                        "ready": ready,
                        "starting": False if ready else st.starting,
                        "error": None if ready else st.start_error,
                        "elapsed_sec": round(elapsed, 1),
                        "app": str(meta.get("name", pid)),
                    }
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self._send_bytes(200, raw, "application/json; charset=utf-8")

            def _forward_to_upstream(self) -> bool:
                body = None
                raw_len = self.headers.get("Content-Length")
                if raw_len is not None:
                    try:
                        length = int(raw_len)
                    except ValueError:
                        length = 0
                    if length > 0:
                        body = self.rfile.read(length)

                fwd_headers: dict[str, str] = {}
                for key, val in self.headers.items():
                    lower = key.lower()
                    if lower in HOP_BY_HOP_HEADERS:
                        continue
                    fwd_headers[key] = val

                client_ip = self.client_address[0] if self.client_address else ""
                if client_ip:
                    prev_xff = fwd_headers.get("X-Forwarded-For")
                    fwd_headers["X-Forwarded-For"] = f"{prev_xff}, {client_ip}" if prev_xff else client_ip
                if "Host" in self.headers and "X-Forwarded-Host" not in fwd_headers:
                    fwd_headers["X-Forwarded-Host"] = self.headers["Host"]
                if "X-Forwarded-Proto" not in fwd_headers:
                    fwd_headers["X-Forwarded-Proto"] = "http"
                fwd_headers["Connection"] = "close"

                conn = http.client.HTTPConnection(manager._upstream_host, target_port, timeout=60)
                try:
                    conn.request(self.command, self.path, body=body, headers=fwd_headers)
                    resp = conn.getresponse()
                    manager.touch_activity(pid)

                    resp_headers = resp.getheaders()
                    content_type = ""
                    has_content_length = False
                    for hk, hv in resp_headers:
                        lk = hk.lower()
                        if lk == "content-type":
                            content_type = hv.lower()
                        elif lk == "content-length":
                            has_content_length = True

                    no_body = self.command == "HEAD" or resp.status in (204, 304)
                    is_sse = "text/event-stream" in content_type

                    if no_body or has_content_length or is_sse:
                        self.send_response(resp.status, resp.reason)
                        for hk, hv in resp_headers:
                            lk = hk.lower()
                            if lk in HOP_BY_HOP_HEADERS:
                                continue
                            self.send_header(hk, hv)
                        self.send_header("Connection", "close")
                        self.end_headers()
                        if not no_body:
                            while True:
                                chunk = resp.read(PROXY_CHUNK_BYTES)
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                self.wfile.flush()
                    else:
                        data = resp.read()
                        self.send_response(resp.status, resp.reason)
                        for hk, hv in resp_headers:
                            lk = hk.lower()
                            if lk in HOP_BY_HOP_HEADERS or lk == "content-length":
                                continue
                            self.send_header(hk, hv)
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Connection", "close")
                        self.end_headers()
                        if data:
                            self.wfile.write(data)
                    return True
                except (ConnectionRefusedError, ConnectionResetError, ConnectionAbortedError, OSError, http.client.HTTPException):
                    return False
                finally:
                    conn.close()

            def _handle_proxy(self) -> None:
                parsed = urlparse(self.path)
                meta = self._get_meta()
                if parsed.path == WAKE_STATUS_PATH:
                    self._handle_status_endpoint(meta)
                    return
                if parsed.path == WAKE_TRIGGER_PATH:
                    self._handle_trigger_endpoint(meta)
                    return

                st = manager._get_state(pid)
                if st.starting:
                    if manager._probe_fn(target_port):
                        with st.lock:
                            st.starting = False
                            st.start_error = None
                            st.last_activity = time.time()
                    else:
                        blocked, _reason = is_bot_or_probe_request(self.command, parsed.path, self.headers)
                        if blocked:
                            self._send_bytes(404, b"Not Found", "text/plain; charset=utf-8")
                            return
                        manager.touch_activity(pid)
                        self._send_waking(meta, auto_trigger=False)
                        return

                if self._forward_to_upstream():
                    return

                # Upstream connection failed
                on_demand = bool(meta.get("on_demand", False)) and not is_project_protected(pid, meta)
                if on_demand:
                    blocked, _reason = is_bot_or_probe_request(self.command, parsed.path, self.headers)
                    if blocked:
                        if _prefers_json(self.headers.get("Accept", "")):
                            payload = json.dumps({"ok": False, "message": "Not Found"}).encode("utf-8")
                            self._send_bytes(404, payload, "application/json; charset=utf-8")
                        else:
                            self._send_bytes(404, b"Not Found", "text/plain; charset=utf-8")
                        return
                    self._send_waking(meta, auto_trigger=True)
                    return

                name = str(meta.get("name", pid))
                if _prefers_json(self.headers.get("Accept", "")):
                    payload = json.dumps(
                        {"ok": False, "waking": False, "message": f"{name} esta desligado."},
                        ensure_ascii=False,
                    ).encode("utf-8")
                    self._send_bytes(503, payload, "application/json; charset=utf-8")
                else:
                    self._send_bytes(503, render_stopped_html(name), "text/html; charset=utf-8")

            def do_GET(self) -> None:
                self._handle_proxy()

            def do_HEAD(self) -> None:
                self._handle_proxy()

            def do_POST(self) -> None:
                self._handle_proxy()

            def do_PUT(self) -> None:
                self._handle_proxy()

            def do_PATCH(self) -> None:
                self._handle_proxy()

            def do_DELETE(self) -> None:
                self._handle_proxy()

            def do_OPTIONS(self) -> None:
                self._handle_proxy()

        return ProjectProxyHandler

    def reconcile_proxies(self) -> None:
        """Start missing proxy listeners and stop obsolete ones based on projects.json."""
        projects = self._projects_loader()
        desired: dict[int, tuple[str, int]] = {}
        for pid, meta in projects.items():
            if not isinstance(meta, dict):
                continue
            proxy_port = resolve_proxy_port(pid, meta)
            if proxy_port is None:
                continue
            try:
                target_port = int(meta["port"])
            except (KeyError, TypeError, ValueError):
                continue
            if proxy_port in desired:
                continue
            desired[proxy_port] = (pid, target_port)

        to_stop: list[_QuietProxyServer] = []
        with self._proxies_lock:
            for pport in list(self._proxies.keys()):
                server, _thread, existing_pid, existing_target = self._proxies[pport]
                want = desired.get(pport)
                if want is None or want != (existing_pid, existing_target):
                    self._proxies.pop(pport, None)
                    to_stop.append(server)

            for pport, (pid, target_port) in desired.items():
                if pport in self._proxies:
                    continue
                handler_cls = self._build_proxy_handler(pid, target_port)
                try:
                    srv = _QuietProxyServer((self._bind_host, pport), handler_cls)
                except OSError as exc:
                    self._event_logger(
                        "wake_error",
                        "warn",
                        pid,
                        f"Nao foi possivel abrir proxy :{pport} -> :{target_port} ({exc})",
                    )
                    continue
                thread = threading.Thread(
                    target=srv.serve_forever,
                    name=f"wake_proxy_{pport}",
                    daemon=True,
                )
                thread.start()
                self._proxies[pport] = (srv, thread, pid, target_port)

        for srv in to_stop:
            try:
                srv.shutdown()
                srv.server_close()
            except OSError:
                pass

    def start_proxies(self) -> None:
        """Start all configured Wake-on-Demand reverse proxy listeners."""
        self.reconcile_proxies()

    def stop_proxies(self) -> None:
        """Shut down all running proxy listeners cleanly."""
        with self._proxies_lock:
            entries = list(self._proxies.values())
            self._proxies.clear()
        for srv, thread, _pid, _target in entries:
            try:
                srv.shutdown()
                srv.server_close()
            except OSError:
                pass
            if thread.is_alive():
                thread.join(timeout=1.5)

    def get_active_proxy_ports(self) -> list[int]:
        """Return sorted list of currently bound proxy ports."""
        with self._proxies_lock:
            return sorted(self._proxies.keys())

    def check_idle_projects(self, now: float | None = None) -> list[str]:
        """Stop on-demand projects that exceeded their idle timeout."""
        cur = time.time() if now is None else float(now)
        projects = self._projects_loader()
        hibernated: list[str] = []

        for pid, meta in projects.items():
            if not isinstance(meta, dict):
                continue
            if is_project_protected(pid, meta) or not bool(meta.get("on_demand", False)):
                continue

            st = self._get_state(pid)
            if st.starting:
                continue

            status = self._status_fn(pid)
            if status == "stopped":
                self.clear_activity(pid)
                continue

            if st.last_activity is None:
                self.touch_activity(pid, cur)
                continue

            if "idle_seconds" in meta and meta.get("idle_seconds") is not None:
                try:
                    idle_limit_sec = max(1.0, float(meta["idle_seconds"]))
                except (TypeError, ValueError):
                    idle_limit_sec = float(DEFAULT_IDLE_MINUTES * 60)
                idle_label = f"{idle_limit_sec:.0f}s"
            else:
                try:
                    idle_min = max(1, int(meta.get("idle_minutes", DEFAULT_IDLE_MINUTES)))
                except (TypeError, ValueError):
                    idle_min = DEFAULT_IDLE_MINUTES
                idle_limit_sec = float(idle_min * 60)
                idle_label = f"{idle_min} min"

            if (cur - st.last_activity) < idle_limit_sec:
                continue

            if not st.lock.acquire(blocking=False):
                continue
            try:
                if st.starting or st.last_activity is None:
                    continue
                if (cur - st.last_activity) < idle_limit_sec:
                    continue
                cnames = self._container_names_fn(pid, meta)
                if cnames:
                    mark_expected_stops(cnames)
                ok, msg = self._stop_fn(pid)
                if ok:
                    st.last_activity = None
                    name = str(meta.get("name", pid))
                    self._event_logger(
                        "auto_hibernate",
                        "info",
                        pid,
                        f"{name} auto-hibernado apos {idle_label} sem acesso",
                    )
                    hibernated.append(pid)
                else:
                    self._event_logger(
                        "wake_error",
                        "warn",
                        pid,
                        f"Falha ao hibernar {pid}: {str(msg)[:160]}",
                    )
            finally:
                st.lock.release()

        return hibernated


wake_manager = WakeManager()
