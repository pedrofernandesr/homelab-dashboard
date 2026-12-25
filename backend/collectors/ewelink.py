"""Local LAN reader for eWeLink smart plug via mDNS (_ewelink._tcp) and OpenSSL."""

import base64
import datetime
import hashlib
import json
import re
import socket
import subprocess
import threading
import time
import urllib.request
import uuid

from backend.config import BASE_DIR

EWELINK_CFG_PATH = BASE_DIR / "ewelink.json"
_WAKE_COOLDOWN_SEC = 30.0

_plug_lock = threading.Lock()
_plug_cache: dict | None = None
_plug_cache_ts: float = 0.0
_plug_addr: tuple[str, int] | None = None
_last_wake_ts: float = 0.0


def load_ewelink_cfg() -> dict | None:
    try:
        data = json.loads(EWELINK_CFG_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("device_key"):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return None


def _to_float(val) -> float | None:
    try:
        return round(float(val), 2)
    except (TypeError, ValueError):
        return None


def _browse_ewelink_mdns() -> str:
    """Query local mDNS for _ewelink._tcp announcements."""
    try:
        res = subprocess.run(
            ["avahi-browse", "-rt", "_ewelink._tcp"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=4,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return ""
        return res.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _resolve_plug_addr(cfg: dict) -> tuple[str, int] | None:
    """Resolve plug LAN address from cache, config, or online devices listening on port 8081."""
    global _plug_addr
    with _plug_lock:
        if _plug_addr is not None:
            return _plug_addr

    cfg_ip = str(cfg.get("ip", "")).strip()
    if cfg_ip:
        try:
            cfg_port = int(cfg.get("port", 8081))
        except (TypeError, ValueError):
            cfg_port = 8081
        addr = (cfg_ip, cfg_port)
        with _plug_lock:
            _plug_addr = addr
        return addr

    try:
        from backend.db import list_network_devices

        devices = list_network_devices()
    except Exception:
        return None

    for dev in devices:
        if not dev.get("online"):
            continue
        ip = str(dev.get("ip", "")).strip()
        if not ip:
            continue
        try:
            with socket.create_connection((ip, 8081), timeout=0.4):
                addr = (ip, 8081)
                with _plug_lock:
                    _plug_addr = addr
                return addr
        except OSError:
            continue
    return None


def _wake_ewelink_mdns(cfg: dict) -> bool:
    """Send POST /zeroconf/info to wake up eWeLink mDNS broadcasting, with cooldown."""
    global _last_wake_ts
    now = time.monotonic()
    with _plug_lock:
        if _last_wake_ts > 0.0 and (now - _last_wake_ts) < _WAKE_COOLDOWN_SEC:
            return False
        _last_wake_ts = now

    addr = _resolve_plug_addr(cfg)
    if not addr:
        return False

    host, port = addr
    body = json.dumps(
        {"deviceid": str(cfg.get("device_id", "")).strip(), "data": {}}
    ).encode("utf-8")
    req = urllib.request.Request(
        f"http://{host}:{port}/zeroconf/info",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            resp.read(1024)
        return True
    except OSError:
        return False


def read_ewelink_plug() -> dict | None:
    """Read real-time watts, voltage, current, and daily kWh from local eWeLink mDNS."""
    global _plug_cache, _plug_cache_ts
    cfg = load_ewelink_cfg()
    if not cfg:
        return None

    now = time.monotonic()
    with _plug_lock:
        if _plug_cache is not None and (now - _plug_cache_ts) < 5.0:
            return dict(_plug_cache)

    device_key = str(cfg["device_key"]).strip()
    target_id = str(cfg.get("device_id", "")).strip()

    out = _browse_ewelink_mdns()
    if not out or (target_id and target_id not in out):
        if _wake_ewelink_mdns(cfg):
            time.sleep(0.6)
            out = _browse_ewelink_mdns()
    if not out or (target_id and target_id not in out):
        return None

    addr_match = re.search(r"address = \[([^\]]+)\]", out)
    port_match = re.search(r"port = \[(\d+)\]", out)
    if addr_match and port_match:
        with _plug_lock:
            global _plug_addr
            _plug_addr = (addr_match.group(1).strip(), int(port_match.group(1)))

    iv_b64 = None
    chunks: dict[str, str] = {}
    for m in re.finditer(r'"(iv|data[1-4])=([^"]+)"', out):
        k, v = m.group(1), m.group(2)
        if k == "iv":
            iv_b64 = v
        else:
            chunks[k] = v

    b64_cipher = "".join(chunks[f"data{i}"] for i in range(1, 5) if f"data{i}" in chunks)
    if not iv_b64 or not b64_cipher:
        return None

    try:
        key_hex = hashlib.md5(device_key.encode("utf-8")).hexdigest()
        iv_hex = base64.b64decode(iv_b64).hex()
        dec = subprocess.run(
            ["openssl", "enc", "-d", "-aes-128-cbc", "-K", key_hex, "-iv", iv_hex, "-base64", "-A"],
            input=b64_cipher.encode("utf-8"),
            capture_output=True,
            timeout=3,
        )
        if dec.returncode != 0 or not dec.stdout:
            return None
        payload = json.loads(dec.stdout.decode("utf-8", errors="replace"))
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError):
        return None

    switches = payload.get("switches") or []
    switch_state = switches[0].get("switch") if switches and isinstance(switches[0], dict) else None
    power_w = _to_float(payload.get("power"))
    voltage_v = _to_float(payload.get("voltage"))
    current_a = _to_float(payload.get("current"))
    day_kwh = _to_float(payload.get("dayKwh"))
    est_month_brl = round(((power_w * 24 * 30) / 1000.0) * 0.85, 2) if power_w is not None else None

    result = {
        "name": str(cfg.get("name", "Tomada")),
        "switch": switch_state,
        "power_w": power_w,
        "voltage_v": voltage_v,
        "current_a": current_a,
        "day_kwh": day_kwh,
        "est_month_brl": est_month_brl,
    }
    with _plug_lock:
        _plug_cache = result
        _plug_cache_ts = now
    return dict(result)


def schedule_plug_off(delay_sec: int = 120) -> tuple[bool, str]:
    """Schedule a one-shot timer on the eWeLink plug to turn off after delay_sec."""
    cfg = load_ewelink_cfg()
    if not cfg:
        return False, "ewelink.json nao configurado"

    with _plug_lock:
        addr = _plug_addr
    if not addr:
        read_ewelink_plug()
        with _plug_lock:
            addr = _plug_addr
    if not addr:
        return False, "Tomada nao encontrada na rede local"

    host, port = addr
    device_id = str(cfg.get("device_id", "")).strip()
    device_key = str(cfg["device_key"]).strip()
    target_utc = (
        datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=delay_sec)
    ).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    inner = {
        "timers": [
            {
                "mId": str(uuid.uuid4()),
                "type": "once",
                "at": target_utc,
                "coolkit_timer_type": "once",
                "enabled": 1,
                "do": {"switches": [{"switch": "off", "outlet": 0}]},
            }
        ]
    }
    try:
        key_hex = hashlib.md5(device_key.encode("utf-8")).hexdigest()
        iv_bytes = b"0000000000000000"
        iv_b64 = base64.b64encode(iv_bytes).decode("ascii")
        enc = subprocess.run(
            ["openssl", "enc", "-e", "-aes-128-cbc", "-K", key_hex, "-iv", iv_bytes.hex(), "-base64", "-A"],
            input=json.dumps(inner).encode("utf-8"),
            capture_output=True,
            timeout=3,
        )
        if enc.returncode != 0:
            return False, "Falha ao criptografar comando"
        body = {
            "deviceid": device_id,
            "sequence": str(int(time.time() * 1000)),
            "encrypt": True,
            "iv": iv_b64,
            "data": enc.stdout.decode("utf-8").strip(),
        }
        req = urllib.request.Request(
            f"http://{host}:{port}/zeroconf/timers",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        resp = json.loads(urllib.request.urlopen(req, timeout=4).read().decode("utf-8", errors="replace"))
        if resp.get("error") == 0:
            return True, f"Tomada agendada para desligar em {delay_sec}s"
        return False, f"Erro eWeLink: {resp}"
    except Exception as exc:
        return False, str(exc)
