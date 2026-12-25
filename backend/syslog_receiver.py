"""UDP Syslog receiver for Intelbras WiFiber AX1800V router logs and alerts."""

from html import escape
from typing import Callable
import ipaddress
import re
import socket
import threading
import time

from backend.config import SYSLOG_HOST, SYSLOG_PORT, load_telegram_cfg
from backend.db import insert_router_log, insert_system_event

ALERT_COOLDOWN_SEC = 60.0
ALLOWED_LAN_NET = ipaddress.ip_network("192.168.1.0/24")

_PRI_RE = re.compile(r"^<(\d{1,3})>(.*)$", re.DOTALL)
_RFC5424_RE = re.compile(
    r"^(\d+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\-|\[.*?\])\s*(.*)$",
    re.DOTALL,
)
_RFC3164_RE = re.compile(
    r"^([A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2})\s+(\S+)\s+([^\s:\[]+)(?:\[\d+\])?:\s*(.*)$",
    re.DOTALL,
)
_RFC3164_NOHOST_RE = re.compile(
    r"^([A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2})\s+([^\s:\[]+)(?:\[\d+\])?:\s*(.*)$",
    re.DOTALL,
)
_ISO_TAG_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+\-]\d{2}:?\d{2})?\s+(?:(\S+)\s+)?([^\s:\[]+)(?:\[\d+\])?:\s*(.*)$",
    re.DOTALL,
)
_SIMPLE_TAG_RE = re.compile(r"^([A-Za-z0-9._\-]{1,32})(?:\[\d+\])?:\s*(.+)$", re.DOTALL)

_SEVERITY_MAP = {
    0: "crit",
    1: "crit",
    2: "crit",
    3: "err",
    4: "warn",
    5: "notice",
    6: "info",
    7: "debug",
}

_WIFI_CLIENT_RE = re.compile(
    r"\b(?:hostapd|ap-sta-(?:dis)?connected|deauthenticated|disassociated|wlan\d)\b",
    re.IGNORECASE,
)

_ALERT_RULES: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    (
        "router_auth_fail",
        "danger",
        "Falha de autenticacao no roteador",
        re.compile(
            r"\b(?:login\s+fail(?:ed|ure)?|invalid\s+password|auth(?:entication)?\s+fail(?:ed|ure)?|"
            r"wrong\s+password|access\s+denied|login\s+denied|denied)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "router_link_event",
        "warn",
        "Evento de fibra/PPPoE no roteador",
        re.compile(
            r"\b(?:pppoe|pon\s+(?:down|los|disconnected)|wan\s+(?:down|disconnected)|link\s+down|los)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "router_reboot",
        "warn",
        "Reinicio do roteador",
        re.compile(
            r"\b(?:reboot(?:ing|ed)?|syslogd\s+started|system\s+restart|cold\s+start)\b",
            re.IGNORECASE,
        ),
    ),
)


def is_allowed_syslog_source(ip: str) -> bool:
    """Allow UDP syslog packets strictly from localhost and 192.168.1.0/24."""
    try:
        addr = ipaddress.ip_address(str(ip).strip())
    except ValueError:
        return False
    if addr.is_loopback:
        return True
    return isinstance(addr, ipaddress.IPv4Address) and addr in ALLOWED_LAN_NET


def _map_priority(pri: int | None) -> tuple[int, str]:
    if pri is None or pri < 0 or pri > 191:
        return 1, "info"
    return pri // 8, _SEVERITY_MAP.get(pri % 8, "info")


def parse_syslog_packet(raw: bytes | str, source_ip: str = "") -> dict:
    """Parse RFC 5424, RFC 3164, or Realtek/Intelbras syslog UDP payloads."""
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    else:
        text = str(raw or "")
    text = text.replace("\x00", "").strip()

    pri: int | None = None
    body = text
    m_pri = _PRI_RE.match(text)
    if m_pri:
        try:
            pri = int(m_pri.group(1))
        except ValueError:
            pri = None
        body = m_pri.group(2).strip()

    facility, severity = _map_priority(pri)
    tag = "router"
    message = body

    m_5424 = _RFC5424_RE.match(body)
    if m_5424:
        app_name = m_5424.group(4)
        tag = "router" if app_name in ("", "-") else app_name[:64]
        message = (m_5424.group(8) or "").strip() or body
    else:
        m_3164 = _RFC3164_RE.match(body)
        if m_3164:
            tag = m_3164.group(3)[:64]
            message = (m_3164.group(4) or "").strip()
        else:
            m_nohost = _RFC3164_NOHOST_RE.match(body)
            if m_nohost:
                tag = m_nohost.group(2)[:64]
                message = (m_nohost.group(3) or "").strip()
            else:
                m_iso = _ISO_TAG_RE.match(body)
                if m_iso:
                    tag = m_iso.group(2)[:64]
                    message = (m_iso.group(3) or "").strip()
                else:
                    m_simple = _SIMPLE_TAG_RE.match(body)
                    if m_simple:
                        tag = m_simple.group(1)[:64]
                        message = (m_simple.group(2) or "").strip()

    return {
        "source_ip": str(source_ip or ""),
        "facility": facility,
        "severity": severity,
        "tag": tag or "router",
        "message": message or body,
    }


def classify_router_alert(tag: str, message: str) -> tuple[str, str, str] | None:
    """Return (category, level, label) if a router log matches a critical pattern."""
    haystack = f"{tag or ''} {message or ''}"
    for category, level, label, pattern in _ALERT_RULES:
        if pattern.search(haystack):
            if category == "router_link_event" and _WIFI_CLIENT_RE.search(haystack):
                continue
            return category, level, label
    return None


def _default_notify(text: str) -> None:
    cfg = load_telegram_cfg()
    if cfg.get("enabled") and cfg.get("bot_token") and cfg.get("chat_id"):
        from backend.telegram_bot import send_telegram_msg

        send_telegram_msg(text)


class SyslogReceiver:
    """UDP Syslog listener with LAN source filtering, SQLite persistence, and alert cooldown."""

    def __init__(
        self,
        *,
        host: str = SYSLOG_HOST,
        port: int = SYSLOG_PORT,
        notify_fn: Callable[[str], None] = _default_notify,
        event_logger: Callable[[str, str, str, str], None] = insert_system_event,
        log_writer: Callable[..., dict] = insert_router_log,
        cooldown_sec: float = ALERT_COOLDOWN_SEC,
        keep_rows: int = 1000,
    ) -> None:
        self._host = host
        self._port = int(port)
        self._notify_fn = notify_fn
        self._event_logger = event_logger
        self._log_writer = log_writer
        self._cooldown_sec = max(0.0, float(cooldown_sec))
        self._keep_rows = max(1, int(keep_rows))

        self._lock = threading.Lock()
        self._listening = False
        self._bound_port = self._port
        self._received_count = 0
        self._last_received_at: int | None = None
        self._error: str | None = None
        self._last_alert_ts: dict[str, float] = {}

    def get_status(self) -> dict:
        """Return runtime status and counters for the UDP syslog receiver."""
        with self._lock:
            return {
                "listening": self._listening,
                "port": self._bound_port,
                "received_count": self._received_count,
                "last_received_at": self._last_received_at,
                "error": self._error,
            }

    def handle_packet(
        self,
        raw: bytes | str,
        source_ip: str,
        now: float | None = None,
    ) -> dict | None:
        """Validate source IP, parse syslog payload, persist it, and fire alerts with cooldown."""
        if not is_allowed_syslog_source(source_ip):
            return None

        parsed = parse_syslog_packet(raw, source_ip)
        if not parsed["message"]:
            return None

        cur = time.time() if now is None else float(now)
        ts = int(cur)
        entry = self._log_writer(
            parsed["source_ip"],
            parsed["severity"],
            parsed["tag"],
            parsed["message"],
            ts=ts,
            keep=self._keep_rows,
        )

        with self._lock:
            self._received_count += 1
            self._last_received_at = ts

        alert = classify_router_alert(parsed["tag"], parsed["message"])
        if alert is not None:
            category, level, label = alert
            should_alert = False
            with self._lock:
                last_ts = self._last_alert_ts.get(category)
                if last_ts is None or (cur - last_ts) >= self._cooldown_sec:
                    self._last_alert_ts[category] = cur
                    should_alert = True

            if should_alert:
                detail = f"[{parsed['tag']}] {parsed['message'][:180]}"
                self._event_logger(category, level, parsed["source_ip"], detail)
                badge = "[ALERTA]" if level == "danger" else "[AVISO]"
                msg = (
                    f"<b>{badge} {escape(label)}</b>\n"
                    f"<b>Origem:</b> <code>{escape(parsed['source_ip'])}</code>\n"
                    f"<b>Tag:</b> <code>{escape(parsed['tag'])}</code>\n"
                    f"<b>Msg:</b> {escape(parsed['message'][:300])}"
                )
                self._notify_fn(msg)

        return entry

    def serve(self, stop_event: threading.Event) -> None:
        """Bind UDP socket and receive packets until stop_event is set."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((self._host, self._port))
            sock.settimeout(1.0)
            bound_port = int(sock.getsockname()[1])
            with self._lock:
                self._listening = True
                self._bound_port = bound_port
                self._error = None

            while not stop_event.is_set():
                try:
                    data, addr = sock.recvfrom(4096)
                except socket.timeout:
                    continue
                except OSError:
                    if stop_event.is_set():
                        break
                    continue
                if not data or not addr:
                    continue
                try:
                    self.handle_packet(data, addr[0])
                except Exception:
                    continue
        except OSError as exc:
            with self._lock:
                self._error = str(exc)[:200]
                self._listening = False
        finally:
            with self._lock:
                self._listening = False
            try:
                sock.close()
            except OSError:
                pass


syslog_receiver = SyslogReceiver(host=SYSLOG_HOST, port=SYSLOG_PORT)
