"""Local LAN reader for eWeLink smart plug via mDNS (_ewelink._tcp) and OpenSSL."""

import base64
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import string
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from backend.config import BASE_DIR

EWELINK_CFG_PATH = BASE_DIR / "ewelink.json"
_WAKE_COOLDOWN_SEC = 30.0
_CLOUD_CACHE_TTL_SEC = 30.0
_MDNS_CACHE_TTL_SEC = 5.0
_REGION_HOSTS = {
    "us": "https://us-apia.coolkit.cc",
    "eu": "https://eu-apia.coolkit.cc",
    "as": "https://as-apia.coolkit.cc",
    "cn": "https://cn-apia.coolkit.cn",
}

_plug_lock = threading.Lock()
_plug_cache: dict | None = None
_plug_cache_ts: float = 0.0
_plug_cache_ttl: float = _MDNS_CACHE_TTL_SEC
_plug_addr: tuple[str, int] | None = None
_last_wake_ts: float = 0.0


def load_ewelink_cfg() -> dict | None:
    try:
        data = json.loads(EWELINK_CFG_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and (
            data.get("device_key") or (data.get("at") and data.get("app_id"))
        ):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return None


def save_ewelink_cfg(cfg: dict) -> None:
    """Atomically persist eWeLink configuration without storing raw passwords."""
    EWELINK_CFG_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".ewelink.", suffix=".tmp", dir=str(EWELINK_CFG_PATH.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_name, EWELINK_CFG_PATH)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _cloud_base_url(region: str | None) -> str:
    reg = str(region or "us").strip().lower()
    return _REGION_HOSTS.get(reg, _REGION_HOSTS["us"])


def _nonce(length: int = 8) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def sign_coolkit_v2(app_secret: str, message: str) -> str:
    """Compute CoolKit v2 HMAC-SHA256 base64 signature."""
    digest = hmac.new(
        app_secret.encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def _extract_plug_metrics(payload: dict, name: str) -> dict:
    switches = payload.get("switches") or []
    if switches and isinstance(switches[0], dict):
        switch_state = switches[0].get("switch")
    else:
        switch_state = payload.get("switch")
    power_w = _to_float(payload.get("power"))
    voltage_v = _to_float(payload.get("voltage"))
    current_a = _to_float(payload.get("current"))
    day_kwh = _to_float(payload.get("dayKwh"))
    if day_kwh is None:
        day_kwh = _to_float(payload.get("oneKwh"))
    est_month_brl = (
        round(((power_w * 24 * 30) / 1000.0) * 0.85, 2) if power_w is not None else None
    )
    return {
        "name": name,
        "switch": switch_state,
        "power_w": power_w,
        "voltage_v": voltage_v,
        "current_a": current_a,
        "day_kwh": day_kwh,
        "est_month_brl": est_month_brl,
    }


def _refresh_cloud_token(cfg: dict) -> dict | None:
    """Refresh CoolKit v2 access token using stored refresh token."""
    rt = str(cfg.get("rt", "")).strip()
    app_id = str(cfg.get("app_id", "")).strip()
    app_secret = str(cfg.get("app_secret", "")).strip()
    if not (rt and app_id and app_secret):
        return None

    base = _cloud_base_url(cfg.get("region"))
    body_str = json.dumps({"rt": rt}, separators=(",", ":"))
    headers = {
        "Content-Type": "application/json",
        "X-CK-Nonce": _nonce(),
        "X-CK-Appid": app_id,
        "Authorization": f"Sign {sign_coolkit_v2(app_secret, body_str)}",
    }
    req = urllib.request.Request(
        f"{base}/v2/user/refresh",
        data=body_str.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (OSError, urllib.error.URLError, ValueError):
        return None

    if data.get("error") != 0 or not isinstance(data.get("data"), dict):
        return None

    tokens = data["data"]
    new_at = str(tokens.get("accessToken") or tokens.get("at") or "").strip()
    if not new_at:
        return None
    updated = dict(cfg)
    updated["at"] = new_at
    new_rt = str(tokens.get("refreshToken") or tokens.get("rt") or "").strip()
    if new_rt:
        updated["rt"] = new_rt
    updated["at_updated_at"] = int(time.time())
    try:
        save_ewelink_cfg(updated)
    except OSError:
        pass
    return updated


def _fetch_cloud_thing(cfg: dict) -> tuple[int, dict | None]:
    at = str(cfg.get("at", "")).strip()
    app_id = str(cfg.get("app_id", "")).strip()
    device_id = str(cfg.get("device_id", "")).strip()
    if not (at and app_id):
        return 400, None

    base = _cloud_base_url(cfg.get("region"))
    query = urllib.parse.urlencode({"id": device_id}) if device_id else ""
    url = f"{base}/v2/device/thing?{query}" if query else f"{base}/v2/device/thing"
    req = urllib.request.Request(
        url,
        headers={
            "X-CK-Nonce": _nonce(),
            "X-CK-Appid": app_id,
            "Authorization": f"Bearer {at}",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except (OSError, urllib.error.URLError, ValueError):
        return 0, None


def _read_cloud_plug(cfg: dict) -> dict | None:
    """Read live smart plug telemetry from CoolKit v2 Cloud API with auto-refresh."""
    if not (cfg.get("at") and cfg.get("app_id") and cfg.get("app_secret")):
        return None

    status, resp = _fetch_cloud_thing(cfg)
    if status == 401 or (isinstance(resp, dict) and resp.get("error") in (401, 402)):
        refreshed = _refresh_cloud_token(cfg)
        if refreshed:
            cfg = refreshed
            status, resp = _fetch_cloud_thing(cfg)

    if status != 200 or not isinstance(resp, dict) or resp.get("error") != 0:
        return None

    thing_list = ((resp.get("data") or {}).get("thingList") or [])
    target_id = str(cfg.get("device_id", "")).strip()
    selected = None
    for item in thing_list:
        if not isinstance(item, dict):
            continue
        item_data = item.get("itemData") if isinstance(item.get("itemData"), dict) else {}
        if not target_id or item_data.get("deviceid") == target_id:
            selected = item_data
            break
    if not isinstance(selected, dict):
        return None

    params = selected.get("params") if isinstance(selected.get("params"), dict) else {}
    if not params:
        return None
    plug_name = str(cfg.get("name") or selected.get("name") or "Tomada")
    return _extract_plug_metrics(params, plug_name)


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
    """Read real-time watts, voltage, current, and daily kWh (Cloud v2 first, mDNS fallback)."""
    global _plug_cache, _plug_cache_ts, _plug_cache_ttl
    cfg = load_ewelink_cfg()
    if not cfg:
        return None

    now = time.monotonic()
    with _plug_lock:
        if _plug_cache is not None and (now - _plug_cache_ts) < _plug_cache_ttl:
            return dict(_plug_cache)

    cloud_res = _read_cloud_plug(cfg)
    if cloud_res is not None:
        with _plug_lock:
            _plug_cache = cloud_res
            _plug_cache_ts = now
            _plug_cache_ttl = _CLOUD_CACHE_TTL_SEC
        return dict(cloud_res)

    device_key = str(cfg.get("device_key", "")).strip()
    if not device_key:
        return None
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

    result = _extract_plug_metrics(payload, str(cfg.get("name", "Tomada")))
    with _plug_lock:
        _plug_cache = result
        _plug_cache_ts = now
        _plug_cache_ttl = _MDNS_CACHE_TTL_SEC
    return dict(result)


def schedule_plug_off(delay_sec: int = 120) -> tuple[bool, str]:
    """Schedule a one-shot timer on the eWeLink plug to turn off after delay_sec."""
    cfg = load_ewelink_cfg()
    if not cfg or not cfg.get("device_key"):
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
