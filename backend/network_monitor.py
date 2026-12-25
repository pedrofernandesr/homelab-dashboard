"""Home LAN device discovery (ARP/ip neigh + ping sweep), OUI lookup, and internet outage monitor."""

from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path
from typing import Callable
import csv
import http.client
import re
import socket
import subprocess
import threading
import time

from backend.config import load_telegram_cfg
from backend.db import (
    close_internet_outage,
    count_network_devices,
    insert_speed_test,
    insert_system_event,
    list_internet_outages,
    list_network_devices,
    list_speed_tests,
    mark_stale_devices_offline,
    open_internet_outage,
    upsert_network_device,
)

DEFAULT_SUBNET_PREFIX = "192.168.1"
OUI_CSV_PATH = Path("/usr/share/ieee-data/oui.csv")
INTERNET_TARGETS = (("1.1.1.1", 443), ("8.8.8.8", 53), ("9.9.9.9", 443))
OFFLINE_AFTER_SEC = 180

_MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}(?:[:\-][0-9A-Fa-f]{2}){5}$")
_ROUTE_DEV_RE = re.compile(r"\bdev\s+(\S+)")
_ROUTE_SRC_RE = re.compile(r"\bsrc\s+(\d{1,3}(?:\.\d{1,3}){3})")
_IP_NEIGH_RE = re.compile(
    r"^(\d{1,3}(?:\.\d{1,3}){3})\s+dev\s+\S+\s+lladdr\s+([0-9A-Fa-f:\-]{17})\s+(\S+)"
)

_vendor_lock = threading.Lock()
_vendor_cache: dict[tuple[str, str], str] = {}


def normalize_mac(raw: str | None) -> str | None:
    """Normalize a MAC address to uppercase colon-separated format, rejecting broadcast/zero."""
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not _MAC_RE.match(cleaned):
        return None
    normalized = cleaned.replace("-", ":").upper()
    if normalized in ("00:00:00:00:00:00", "FF:FF:FF:FF:FF:FF"):
        return None
    return normalized


def _is_locally_administered(mac: str) -> bool:
    try:
        return (int(mac[:2], 16) & 0x02) != 0
    except (ValueError, IndexError):
        return False


def lookup_mac_vendor(mac: str, oui_path: Path | None = None) -> str:
    """Look up a device manufacturer from IEEE oui.csv with per-prefix memoization."""
    norm = normalize_mac(mac)
    if not norm:
        return ""
    path = oui_path if oui_path is not None else OUI_CSV_PATH
    prefix = norm.replace(":", "")[:6]
    cache_key = (str(path), prefix)

    with _vendor_lock:
        if cache_key in _vendor_cache:
            return _vendor_cache[cache_key]

    vendor = ""
    if path.is_file():
        try:
            with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
                reader = csv.reader(fh)
                for row in reader:
                    if len(row) >= 3 and row[1].strip().upper() == prefix:
                        vendor = row[2].strip()
                        break
        except OSError:
            vendor = ""

    if not vendor and _is_locally_administered(norm):
        vendor = "MAC privado (aleatorio)"

    with _vendor_lock:
        if len(_vendor_cache) < 2048:
            _vendor_cache[cache_key] = vendor
    return vendor


def detect_lan_subnet() -> tuple[str | None, str, str | None]:
    """Detect default interface, IPv4 /24 prefix, and local source IP."""
    try:
        res = subprocess.run(
            ["ip", "-4", "route", "show", "default"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
        )
        if res.returncode == 0 and res.stdout:
            first_line = res.stdout.splitlines()[0]
            dev_match = _ROUTE_DEV_RE.search(first_line)
            src_match = _ROUTE_SRC_RE.search(first_line)
            iface = dev_match.group(1) if dev_match else None
            local_ip = src_match.group(1) if src_match else None
            if local_ip:
                parts = local_ip.split(".")
                if len(parts) == 4:
                    return iface, ".".join(parts[:3]), local_ip
            return iface, DEFAULT_SUBNET_PREFIX, local_ip
    except (OSError, subprocess.SubprocessError):
        pass
    return None, DEFAULT_SUBNET_PREFIX, None


def parse_ip_neigh(output: str, subnet_prefix: str) -> list[dict]:
    """Parse `ip -4 neigh show` output filtered to the target /24 prefix."""
    wanted_prefix = f"{subnet_prefix}."
    devices: dict[str, dict] = {}
    for line in (output or "").splitlines():
        m = _IP_NEIGH_RE.match(line.strip())
        if not m:
            continue
        ip, raw_mac, state = m.group(1), m.group(2), m.group(3).upper()
        if not ip.startswith(wanted_prefix):
            continue
        if state in ("FAILED", "INCOMPLETE"):
            continue
        mac = normalize_mac(raw_mac)
        if not mac:
            continue
        devices[mac] = {"mac": mac, "ip": ip, "state": state}
    return list(devices.values())


def parse_proc_net_arp(text: str, subnet_prefix: str) -> list[dict]:
    """Parse `/proc/net/arp` content filtered to the target /24 prefix."""
    wanted_prefix = f"{subnet_prefix}."
    devices: dict[str, dict] = {}
    lines = (text or "").splitlines()
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        ip, _hw_type, flags, raw_mac = parts[0], parts[1], parts[2], parts[3]
        if not ip.startswith(wanted_prefix):
            continue
        if flags == "0x0":
            continue
        mac = normalize_mac(raw_mac)
        if not mac:
            continue
        devices[mac] = {"mac": mac, "ip": ip, "state": "ARP"}
    return list(devices.values())


def _ping_host(ip: str) -> None:
    try:
        subprocess.run(
            ["ping", "-c", "1", "-W", "1", "-q", ip],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.5,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def run_ping_sweep(subnet_prefix: str = DEFAULT_SUBNET_PREFIX, max_workers: int = 20) -> None:
    """Populate the kernel ARP cache with a lightweight parallel ping sweep."""
    hosts = [f"{subnet_prefix}.{i}" for i in range(1, 255)]
    with ThreadPoolExecutor(max_workers=max(1, int(max_workers))) as pool:
        list(pool.map(_ping_host, hosts))


def discover_lan_neighbors(subnet_prefix: str = DEFAULT_SUBNET_PREFIX) -> list[dict]:
    """Combine `ip -4 neigh show` and `/proc/net/arp`, deduplicated by MAC."""
    found: dict[str, dict] = {}
    try:
        res = subprocess.run(
            ["ip", "-4", "neigh", "show"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=4,
        )
        if res.returncode == 0 and res.stdout:
            for item in parse_ip_neigh(res.stdout, subnet_prefix):
                found[item["mac"]] = item
    except (OSError, subprocess.SubprocessError):
        pass

    arp_path = Path("/proc/net/arp")
    if arp_path.is_file():
        try:
            text = arp_path.read_text(encoding="utf-8", errors="replace")
            for item in parse_proc_net_arp(text, subnet_prefix):
                found.setdefault(item["mac"], item)
        except OSError:
            pass

    return list(found.values())


def probe_internet_once(timeout: float = 3.0) -> tuple[bool, float | None, str]:
    """Test external internet reachability via lightweight TCP socket connect."""
    last_target = ""
    for host, port in INTERNET_TARGETS:
        last_target = f"{host}:{port}"
        start = time.monotonic()
        sock = None
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
            latency_ms = round((time.monotonic() - start) * 1000.0, 1)
            return True, latency_ms, host
        except OSError:
            continue
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    return False, None, last_target


def check_internet_with_retries(
    retries: int = 3,
    retry_delay: float = 3.0,
    probe_fn: Callable[[], tuple[bool, float | None, str]] = probe_internet_once,
) -> tuple[bool, float | None, str]:
    """Check internet reachability, retrying before reporting an outage."""
    attempts = max(1, int(retries))
    last_detail = ""
    for idx in range(attempts):
        ok, latency_ms, info = probe_fn()
        if ok:
            return True, latency_ms, info
        last_detail = info
        if idx < attempts - 1 and retry_delay > 0:
            time.sleep(retry_delay)
    return False, None, last_detail


def format_duration(seconds: int | None) -> str:
    """Format duration in seconds into a compact human-readable Portuguese string."""
    if seconds is None:
        return "--"
    total = max(0, int(seconds))
    if total < 60:
        return f"{total}s"
    mins, secs = divmod(total, 60)
    if mins < 60:
        return f"{mins}m {secs}s" if secs else f"{mins}m"
    hours, rem_mins = divmod(mins, 60)
    return f"{hours}h {rem_mins}m" if rem_mins else f"{hours}h"


def _download_worker(byte_limit: int, duration_sec: float, timeout: float) -> tuple[int, float, str]:
    conn = http.client.HTTPSConnection("speed.cloudflare.com", timeout=timeout)
    try:
        conn.request(
            "GET",
            f"/__down?bytes={byte_limit}",
            headers={
                "User-Agent": "Mozilla/5.0",
                "Accept": "*/*",
                "Referer": "https://speed.cloudflare.com/",
            },
        )
        resp = conn.getresponse()
        if resp.status >= 400:
            return 0, 0.0, f"HTTP {resp.status}"
        first_chunk = resp.read(65536)
        if not first_chunk:
            return 0, 0.0, ""
        t0 = time.monotonic()
        total = len(first_chunk)
        while time.monotonic() - t0 < duration_sec:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
        elapsed = max(0.05, time.monotonic() - t0)
        return total, elapsed, ""
    except (OSError, http.client.HTTPException) as exc:
        return 0, 0.0, str(exc)
    finally:
        conn.close()


def _upload_worker(payload: bytes, timeout: float) -> tuple[int, float, str]:
    conn = http.client.HTTPSConnection("speed.cloudflare.com", timeout=timeout)
    try:
        conn.connect()
        t0 = time.monotonic()
        conn.request(
            "POST",
            "/__up",
            body=payload,
            headers={
                "User-Agent": "curl/8.5.0",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(payload)),
            },
        )
        resp = conn.getresponse()
        resp.read(1024)
        elapsed = max(0.05, time.monotonic() - t0)
        if resp.status >= 400:
            return 0, 0.0, f"HTTP {resp.status}"
        return len(payload), elapsed, ""
    except (OSError, http.client.HTTPException) as exc:
        return 0, 0.0, str(exc)
    finally:
        conn.close()


def measure_internet_speed(
    download_bytes: int = 12_000_000,
    upload_bytes: int = 1_500_000,
    timeout: float = 10.0,
) -> dict:
    """Measure multi-stream download, upload (Mbps) and ping (ms) via Cloudflare."""
    ping_samples: list[float] = []
    for _ in range(3):
        t0 = time.monotonic()
        try:
            with socket.create_connection(("1.1.1.1", 443), timeout=2.5):
                ping_samples.append((time.monotonic() - t0) * 1000.0)
        except OSError:
            pass
    ping_ms = round(sum(ping_samples) / len(ping_samples), 1) if ping_samples else None

    dl_mbps: float | None = None
    ul_mbps: float | None = None
    errors: list[str] = []

    dl_limit = max(100_000, int(download_bytes))
    with ThreadPoolExecutor(max_workers=2) as pool:
        dl_results = list(pool.map(lambda _: _download_worker(dl_limit, 5.0, timeout), range(2)))
    dl_rates = [(b * 8.0) / (el * 1_000_000.0) for b, el, err in dl_results if b > 0 and el > 0]
    if dl_rates:
        dl_mbps = round(sum(dl_rates), 2)
    else:
        dl_errs = [err for _, _, err in dl_results if err]
        errors.append(f"download: {dl_errs[0] if dl_errs else 'sem dados'}")

    payload = b"0" * max(100_000, int(upload_bytes))
    with ThreadPoolExecutor(max_workers=3) as pool:
        ul_results = list(pool.map(lambda _: _upload_worker(payload, timeout), range(3)))
    ul_rates = [(b * 8.0) / (el * 1_000_000.0) for b, el, err in ul_results if b > 0 and el > 0]
    if ul_rates:
        ul_mbps = round(sum(ul_rates), 2)
    else:
        ul_errs = [err for _, _, err in ul_results if err]
        errors.append(f"upload: {ul_errs[0] if ul_errs else 'sem dados'}")

    return {
        "download_mbps": dl_mbps,
        "upload_mbps": ul_mbps,
        "ping_ms": ping_ms,
        "server": "Cloudflare",
        "error": "; ".join(errors)[:200],
    }


def _default_notify(text: str) -> None:
    cfg = load_telegram_cfg()
    if cfg.get("enabled") and cfg.get("bot_token") and cfg.get("chat_id"):
        from backend.telegram_bot import send_telegram_msg

        send_telegram_msg(text)


class HomeNetworkMonitor:
    """Tracks LAN devices via ARP/ping sweep and detects internet outages with retries."""

    def __init__(
        self,
        *,
        subnet_detector: Callable[[], tuple[str | None, str, str | None]] = detect_lan_subnet,
        sweep_fn: Callable[[str], None] = run_ping_sweep,
        discover_fn: Callable[[str], list[dict]] = discover_lan_neighbors,
        vendor_fn: Callable[[str], str] = lookup_mac_vendor,
        internet_probe_fn: Callable[[], tuple[bool, float | None, str]] = probe_internet_once,
        speed_probe_fn: Callable[[], dict] = measure_internet_speed,
        notify_fn: Callable[[str], None] = _default_notify,
        event_logger: Callable[[str, str, str, str], None] = insert_system_event,
        retries: int = 3,
        retry_delay: float = 3.0,
        offline_after_sec: int = OFFLINE_AFTER_SEC,
    ) -> None:
        self._subnet_detector = subnet_detector
        self._sweep_fn = sweep_fn
        self._discover_fn = discover_lan_neighbors if discover_fn is discover_lan_neighbors else discover_fn
        self._vendor_fn = vendor_fn
        self._internet_probe_fn = internet_probe_fn
        self._speed_probe_fn = speed_probe_fn
        self._notify_fn = notify_fn
        self._event_logger = event_logger
        self._retries = max(1, int(retries))
        self._retry_delay = max(0.0, float(retry_delay))
        self._offline_after_sec = max(1, int(offline_after_sec))

        self._scan_lock = threading.Lock()
        self._speed_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self.interface: str | None = None
        self.subnet_prefix: str = DEFAULT_SUBNET_PREFIX
        self.last_scan: int | None = None
        self.scanning: bool = False
        self.speed_testing: bool = False
        self.last_speed_test: int | None = None
        self.internet_online: bool | None = None
        self.last_internet_check: int | None = None
        self.latency_ms: float | None = None
        self.last_probe_target: str = ""

    def scan_lan(
        self,
        run_sweep: bool = True,
        now: int | None = None,
        alert_new: bool = True,
    ) -> dict:
        """Scan LAN devices, persist them in SQLite, and alert on newly discovered MACs."""
        if not self._scan_lock.acquire(blocking=False):
            return self.get_snapshot()

        with self._state_lock:
            self.scanning = True

        try:
            iface, prefix, _local_ip = self._subnet_detector()
            with self._state_lock:
                self.interface = iface
                self.subnet_prefix = prefix

            if run_sweep:
                try:
                    self._sweep_fn(prefix)
                except Exception:
                    pass

            neighbors = self._discover_fn(prefix)
            ts = int(time.time()) if now is None else int(now)
            had_devices = count_network_devices() > 0

            seen_macs: set[str] = set()
            new_devices: list[dict] = []
            for entry in neighbors:
                mac = normalize_mac(entry.get("mac"))
                ip = str(entry.get("ip") or "").strip()
                if not mac or not ip:
                    continue
                seen_macs.add(mac)
                vendor = self._vendor_fn(mac)
                is_new, dev = upsert_network_device(mac, ip, vendor, online=True, ts=ts)
                if is_new:
                    new_devices.append(dev)

            mark_stale_devices_offline(seen_macs, offline_after_sec=self._offline_after_sec, now=ts)

            with self._state_lock:
                self.last_scan = ts

            if alert_new and had_devices and new_devices:
                for dev in new_devices:
                    vendor_txt = dev["vendor"] or "Fabricante desconhecido"
                    self._event_logger(
                        "network_new_device",
                        "warn",
                        dev["mac"],
                        f"Novo dispositivo na rede: {dev['ip']} ({vendor_txt})",
                    )
                    msg = (
                        "<b>[REDE] Novo dispositivo na rede</b>\n"
                        f"<b>IP:</b> <code>{escape(dev['ip'])}</code>\n"
                        f"<b>MAC:</b> <code>{escape(dev['mac'])}</code>\n"
                        f"<b>Fabricante:</b> {escape(vendor_txt)}"
                    )
                    self._notify_fn(msg)

            return self.get_snapshot()
        finally:
            with self._state_lock:
                self.scanning = False
            self._scan_lock.release()

    def check_internet(self, now: int | None = None) -> dict:
        """Probe external internet with retries and track outage transitions in SQLite."""
        online, latency_ms, target = check_internet_with_retries(
            retries=self._retries,
            retry_delay=self._retry_delay,
            probe_fn=self._internet_probe_fn,
        )
        ts = int(time.time()) if now is None else int(now)

        with self._state_lock:
            prev = self.internet_online
            self.internet_online = online
            self.last_internet_check = ts
            self.latency_ms = latency_ms
            self.last_probe_target = target

        if prev is True and not online:
            detail = f"Sem resposta TCP ({target})" if target else "Sem resposta TCP"
            open_internet_outage(ts, detail=detail)
            self._event_logger("internet_down", "danger", "internet", detail)
            self._notify_fn(
                "<b>[ALERTA] Queda de internet detectada</b>\n"
                f"Detalhes: {escape(detail)}"
            )
        elif prev is False and online:
            closed = close_internet_outage(ts)
            dur_str = format_duration(closed["duration_sec"]) if closed else "--"
            self._event_logger("internet_up", "ok", "internet", f"Conexao restaurada ({dur_str})")
            self._notify_fn(
                "<b>[OK] Internet restaurada</b>\n"
                f"Tempo fora do ar: <code>{escape(dur_str)}</code>"
            )
        elif prev is None and online:
            # Close any stale open outage left before a restart.
            close_internet_outage(ts)

        return {
            "online": online,
            "latency_ms": latency_ms,
            "last_check": ts,
            "target": target,
        }

    def run_speed_test(self, now: int | None = None) -> dict:
        """Run an internet speed test and persist the partial result in SQLite."""
        if not self._speed_lock.acquire(blocking=False):
            return self.get_snapshot()

        with self._state_lock:
            self.speed_testing = True

        try:
            res = self._speed_probe_fn()
            ts = int(time.time()) if now is None else int(now)
            dl = res.get("download_mbps")
            ul = res.get("upload_mbps")
            ping = res.get("ping_ms")
            srv = str(res.get("server") or "Cloudflare")
            err = str(res.get("error") or "")
            insert_speed_test(dl, ul, ping, server=srv, error=err, ts=ts)
            with self._state_lock:
                self.last_speed_test = ts
            if err:
                self._event_logger("speed_test", "warn", "internet", f"Speed test falhou: {err}")
            else:
                self._event_logger(
                    "speed_test",
                    "info",
                    "internet",
                    f"Download {dl} Mbps / Upload {ul} Mbps / Ping {ping} ms",
                )
            return self.get_snapshot()
        finally:
            with self._state_lock:
                self.speed_testing = False
            self._speed_lock.release()

    def get_snapshot(self) -> dict:
        """Return complete snapshot for /api/network and Telegram /rede."""
        devices = list_network_devices()
        outages = list_internet_outages(30)
        speed_tests = list_speed_tests(40)
        total = len(devices)
        online_devs = [d for d in devices if d["online"]]
        known_online = sum(1 for d in online_devs if d["known"])
        unknown_online = len(online_devs) - known_online

        with self._state_lock:
            subnet = f"{self.subnet_prefix}.0/24"
            iface = self.interface
            last_scan = self.last_scan
            scanning = self.scanning
            speed_testing = self.speed_testing
            internet = {
                "online": self.internet_online,
                "latency_ms": self.latency_ms,
                "last_check": self.last_internet_check,
                "target": self.last_probe_target,
            }

        return {
            "subnet": subnet,
            "interface": iface,
            "last_scan": last_scan,
            "scanning": scanning,
            "speed_testing": speed_testing,
            "internet": internet,
            "summary": {
                "total": total,
                "online": len(online_devs),
                "offline": total - len(online_devs),
                "known_online": known_online,
                "unknown_online": unknown_online,
            },
            "devices": devices,
            "outages": outages,
            "speed_tests": speed_tests,
        }


home_network_monitor = HomeNetworkMonitor()
