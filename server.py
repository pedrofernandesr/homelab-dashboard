#!/usr/bin/env python3
"""Lightweight Home Lab Dashboard server for pedro-linux."""

from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen
import glob
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import threading
import time

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "metrics.db"
TELEGRAM_CFG_PATH = BASE_DIR / "telegram.json"
PROJECTS_CFG_PATH = BASE_DIR / "projects.json"
PORT = int(os.environ.get("HOMELAB_PORT", "8080"))


def load_projects() -> dict:
    try:
        return json.loads(PROJECTS_CFG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


PROJECTS = load_projects()

RAPL_DOMAINS = {
    "package": Path("/sys/class/powercap/intel-rapl:0"),
    "core": Path("/sys/class/powercap/intel-rapl:0:0"),
    "uncore": Path("/sys/class/powercap/intel-rapl:0:1"),
    "dram": Path("/sys/class/powercap/intel-rapl:0:2"),
}


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _sample_cpu():
    with open("/proc/stat", "r", encoding="utf-8") as f:
        parts = f.readline().split()[1:]
    vals = [int(x) for x in parts]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return idle, sum(vals)


def _sample_disk_io():
    try:
        parts = Path("/sys/block/sda/stat").read_text(encoding="utf-8").split()
        return int(parts[2]) * 512, int(parts[6]) * 512
    except (OSError, IndexError, ValueError):
        return None, None


def _sample_net_io():
    try:
        rx = int(Path("/sys/class/net/wlp3s0/statistics/rx_bytes").read_text(encoding="utf-8").strip())
        tx = int(Path("/sys/class/net/wlp3s0/statistics/tx_bytes").read_text(encoding="utf-8").strip())
        return rx, tx
    except (OSError, ValueError):
        return None, None


def read_live_rates() -> dict:
    """Measure CPU %, RAPL power domains, Wi-Fi throughput, and disk I/O over 200ms."""
    idle1, total1 = _sample_cpu()
    e1 = {k: _read_int(p / "energy_uj") for k, p in RAPL_DOMAINS.items()}
    dr1, dw1 = _sample_disk_io()
    rx1, tx1 = _sample_net_io()
    t1 = time.monotonic()

    time.sleep(0.2)

    idle2, total2 = _sample_cpu()
    e2 = {k: _read_int(p / "energy_uj") for k, p in RAPL_DOMAINS.items()}
    dr2, dw2 = _sample_disk_io()
    rx2, tx2 = _sample_net_io()
    t2 = time.monotonic()

    dt = max(t2 - t1, 0.01)
    diff_total = total2 - total1
    cpu_pct = round((1.0 - (idle2 - idle1) / diff_total) * 100.0, 1) if diff_total > 0 else 0.0

    rapl_watts = {}
    for k, p in RAPL_DOMAINS.items():
        if e1[k] is not None and e2[k] is not None:
            de = e2[k] - e1[k]
            if de < 0:
                rng = _read_int(p / "max_energy_range_uj")
                if rng:
                    de += rng
            rapl_watts[k] = round(de / (dt * 1_000_000.0), 2) if de >= 0 else None
        else:
            rapl_watts[k] = None

    disk_io = {
        "read_bps": round((dr2 - dr1) / dt) if dr1 is not None and dr2 is not None and dr2 >= dr1 else 0,
        "write_bps": round((dw2 - dw1) / dt) if dw1 is not None and dw2 is not None and dw2 >= dw1 else 0,
    }
    net_io = {
        "rx_bps": round((rx2 - rx1) / dt) if rx1 is not None and rx2 is not None and rx2 >= rx1 else 0,
        "tx_bps": round((tx2 - tx1) / dt) if tx1 is not None and tx2 is not None and tx2 >= tx1 else 0,
    }
    return {"cpu_percent": cpu_pct, "rapl": rapl_watts, "disk_io": disk_io, "net_io": net_io}


def read_cpu_freqs() -> list:
    """Read current CPU frequency per core in GHz."""
    freqs = []
    for p in sorted(glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq")):
        khz = _read_int(Path(p))
        if khz:
            freqs.append(round(khz / 1_000_000.0, 2))
    return freqs


def read_wifi_signal() -> dict | None:
    """Read Wi-Fi link quality and signal strength in dBm."""
    try:
        lines = Path("/proc/net/wireless").read_text(encoding="utf-8").splitlines()
        for line in lines[2:]:
            if "wlp3s0" in line:
                parts = line.split()
                quality = int(float(parts[2].rstrip(".")))
                level = int(float(parts[3].rstrip(".")))
                return {"interface": "wlp3s0", "quality": quality, "quality_max": 70, "signal_dbm": level}
    except (OSError, IndexError, ValueError):
        pass
    return None


def read_backlight() -> dict:
    """Read current and max backlight brightness."""
    base = Path("/sys/class/backlight/intel_backlight")
    cur = _read_int(base / "brightness")
    mx = _read_int(base / "max_brightness")
    pct = round((cur / mx) * 100) if cur is not None and mx else None
    return {"percent": pct, "raw": cur, "max": mx}


def set_backlight(pct: int) -> tuple[bool, str]:
    base = Path("/sys/class/backlight/intel_backlight")
    mx = _read_int(base / "max_brightness")
    if not mx:
        return False, "Backlight não encontrado"
    val = max(0, min(mx, round((pct / 100.0) * mx)))
    try:
        (base / "brightness").write_text(str(val), encoding="utf-8")
        return True, "OK"
    except OSError as exc:
        return False, f"Sem permissão para alterar brilho ({exc})"


def read_smart_health() -> dict | None:
    """Read S.M.A.R.T. health of /dev/sda if smartctl is available."""
    try:
        res = subprocess.run(
            ["sudo", "-n", "/usr/sbin/smartctl", "-j", "-H", "-A", "/dev/sda"],
            capture_output=True,
            text=True,
            timeout=4,
        )
        if not res.stdout.strip():
            return None
        data = json.loads(res.stdout)
        passed = data.get("smart_status", {}).get("passed")
        temp = data.get("temperature", {}).get("current")
        poh = data.get("power_on_time", {}).get("hours")
        return {"passed": passed, "temp_c": temp, "power_on_hours": poh}
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None


def read_memory() -> dict:
    """Parse RAM and Swap stats from /proc/meminfo."""
    info = {}
    with open("/proc/meminfo", "r", encoding="utf-8") as f:
        for line in f:
            key, val = line.split(":", 1)
            info[key.strip()] = int(val.strip().split()[0]) * 1024

    mem_total = info.get("MemTotal", 0)
    mem_avail = info.get("MemAvailable", 0)
    mem_used = max(0, mem_total - mem_avail)
    swap_total = info.get("SwapTotal", 0)
    swap_free = info.get("SwapFree", 0)
    swap_used = max(0, swap_total - swap_free)
    return {
        "ram_total": mem_total,
        "ram_used": mem_used,
        "ram_percent": round((mem_used / mem_total) * 100, 1) if mem_total else 0,
        "swap_total": swap_total,
        "swap_used": swap_used,
        "swap_percent": round((swap_used / swap_total) * 100, 1) if swap_total else 0,
    }


def read_thermals() -> list:
    """Read available thermal zone temperatures."""
    sensors = []
    for zone in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
        try:
            name = Path(zone, "type").read_text(encoding="utf-8").strip()
            temp_c = round(int(Path(zone, "temp").read_text(encoding="utf-8").strip()) / 1000.0, 1)
            sensors.append({"name": name, "temp_c": temp_c})
        except OSError:
            continue
    return sensors


def read_uptime() -> int:
    with open("/proc/uptime", "r", encoding="utf-8") as f:
        return int(float(f.read().split()[0]))


def read_disks() -> list:
    """Read partitions from lsblk and usage for mounted ones."""
    disks = []
    try:
        out = subprocess.check_output(
            ["lsblk", "-J", "-b", "-o", "NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT"],
            text=True,
            timeout=3,
        )
        data = json.loads(out)
        for dev in data.get("blockdevices", []):
            for child in dev.get("children", []) or [dev]:
                mp = child.get("mountpoint")
                entry = {
                    "name": child.get("name"),
                    "label": child.get("label") or "",
                    "fstype": child.get("fstype") or "",
                    "size": int(child.get("size") or 0),
                    "mountpoint": mp,
                    "used": None,
                    "free": None,
                    "percent": None,
                }
                if mp:
                    try:
                        usage = shutil.disk_usage(mp)
                        entry["used"] = usage.used
                        entry["free"] = usage.free
                        entry["percent"] = round((usage.used / usage.total) * 100, 1) if usage.total else 0
                    except OSError:
                        pass
                disks.append(entry)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        pass
    return disks


def read_services() -> list:
    """Check systemd status of key services."""
    services = []
    for svc in ["ssh", "tailscaled", "docker"]:
        status = "not-installed"
        try:
            res = subprocess.run(
                ["systemctl", "is-active", svc],
                capture_output=True,
                text=True,
                timeout=2,
            )
            val = res.stdout.strip()
            if val in ("active", "activating", "inactive", "failed"):
                status = val
        except OSError:
            pass
        services.append({"name": svc, "status": status})
    return services


def read_network() -> dict:
    """Get local IPv4 addresses and Tailscale IP if available."""
    ips = []
    try:
        out = subprocess.check_output(["hostname", "-I"], text=True, timeout=2).strip()
        ips = [ip for ip in out.split() if ":" not in ip]
    except (OSError, subprocess.SubprocessError):
        pass

    tailscale_ip = None
    try:
        ts = subprocess.check_output(["tailscale", "ip", "-4"], text=True, timeout=2).strip()
        if ts:
            tailscale_ip = ts.splitlines()[0]
    except (OSError, subprocess.SubprocessError):
        pass

    return {"local_ips": ips, "tailscale_ip": tailscale_ip}


def read_top_processes() -> list:
    """Return top 8 processes sorted by memory usage."""
    procs = []
    try:
        out = subprocess.check_output(
            ["ps", "-eo", "pid,comm,%cpu,%mem", "--sort=-%mem"],
            text=True,
            timeout=2,
        )
        for line in out.splitlines()[1:9]:
            parts = line.split(None, 3)
            if len(parts) == 4:
                procs.append({
                    "pid": parts[0],
                    "name": parts[1],
                    "cpu": float(parts[2]),
                    "mem": float(parts[3]),
                })
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return procs


def read_docker_containers() -> list:
    """Return Docker containers if Docker is installed and accessible."""
    containers = []
    try:
        out = subprocess.check_output(
            ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.State}}\t{{.Status}}"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) == 4:
                containers.append({
                    "name": parts[0],
                    "image": parts[1],
                    "state": parts[2],
                    "status": parts[3],
                })
    except (OSError, subprocess.SubprocessError):
        pass
    return containers


def read_projects() -> list:
    """Return status of managed Docker Compose projects."""
    result = []
    for pid, meta in PROJECTS.items():
        running = 0
        total = 0
        if Path(meta["dir"]).is_dir():
            try:
                out = subprocess.check_output(
                    ["docker", "compose", "ps", "-a", "--format", "{{.State}}"],
                    cwd=meta["dir"],
                    text=True,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                )
                states = [s.strip() for s in out.splitlines() if s.strip()]
                total = len(states)
                running = sum(1 for s in states if s == "running")
            except (OSError, subprocess.SubprocessError):
                pass
        status = "running" if running > 0 and running == total else ("partial" if running > 0 else "stopped")
        result.append({
            "id": pid,
            "name": meta["name"],
            "port": meta["port"],
            "status": status,
            "running": running,
            "total": total,
        })
    return result


def control_project(pid: str, action: str) -> tuple[bool, str]:
    """Start or stop a managed Docker Compose project."""
    meta = PROJECTS.get(pid)
    if not meta or not Path(meta["dir"]).is_dir():
        return False, "Projeto não encontrado"
    cmd = ["docker", "compose", "up", "-d", "--no-build"] if action == "start" else ["docker", "compose", "stop"]
    try:
        res = subprocess.run(
            cmd,
            cwd=meta["dir"],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if res.returncode != 0:
            return False, (res.stderr or res.stdout or "Erro ao executar docker compose").strip()
        if action == "start":
            cfg = load_telegram_cfg()
            if cfg.get("enabled") and cfg.get("bot_token") and cfg.get("chat_id"):
                pub = meta.get("public_url")
                net = read_network()
                local_ip = (net.get("local_ips") or ["localhost"])[0]
                lines = [f"🟢 {meta['name']} ligado!"]
                if pub:
                    lines.append(f"🌐 Link público: {pub}")
                lines.append(f"🏠 Rede local: http://{local_ip}:{meta['port']}")
                send_telegram_msg("\n".join(lines))
        return True, "OK"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def read_project_logs(pid: str) -> tuple[bool, str]:
    """Return recent logs from a managed Docker Compose project."""
    meta = PROJECTS.get(pid)
    if not meta or not Path(meta["dir"]).is_dir():
        return False, "Projeto não encontrado"
    try:
        res = subprocess.run(
            ["docker", "compose", "logs", "--tail", "80", "--no-color"],
            cwd=meta["dir"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        output = (res.stdout or "") + (res.stderr or "")
        return True, output.strip() or "(sem logs disponíveis)"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def read_screen_state() -> str:
    """Return 'on', 'off', or 'unknown' via xset q."""
    try:
        env = {**os.environ, "DISPLAY": ":0"}
        out = subprocess.check_output(["xset", "q"], env=env, text=True, stderr=subprocess.DEVNULL, timeout=2)
        if "Monitor is On" in out:
            return "on"
        if "Monitor is Off" in out or "Monitor is Standby" in out or "Monitor is Suspend" in out:
            return "off"
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def control_screen(action: str, source: str = "manual_panel") -> tuple[bool, str]:
    """Turn the laptop display on or off and log the event."""
    cmd = ["xset", "dpms", "force", "on" if action == "on" else "off"]
    try:
        env = {**os.environ, "DISPLAY": ":0"}
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=3)
        if res.returncode != 0:
            return False, (res.stderr or "Falha ao controlar tela").strip()
        log_screen_event("on" if action == "on" else "off", source)
        return True, "OK"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


_screen_lock = threading.Lock()
_last_screen_state: str | None = None
_last_manual_ts: float = 0.0


def init_db():
    with sqlite3.connect(DB_PATH) as conn:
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


def log_screen_event(state: str, source: str):
    """Record a screen on/off transition in SQLite."""
    global _last_screen_state, _last_manual_ts
    now = int(time.time())
    with _screen_lock:
        _last_screen_state = state
        if source != "auto":
            _last_manual_ts = time.monotonic()
        try:
            with sqlite3.connect(DB_PATH) as conn:
                conn.execute(
                    "INSERT INTO screen_events (ts, state, source) VALUES (?, ?, ?)",
                    (now, state, source),
                )
                conn.execute(
                    "DELETE FROM screen_events WHERE id NOT IN (SELECT id FROM screen_events ORDER BY id DESC LIMIT 200)"
                )
        except sqlite3.Error:
            pass


def read_screen_events(limit: int = 20) -> list:
    try:
        with sqlite3.connect(DB_PATH) as conn:
            rows = conn.execute(
                "SELECT ts, state, source FROM screen_events ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [{"ts": r[0], "state": r[1], "source": r[2]} for r in rows]
    except sqlite3.Error:
        return []


def screen_watcher():
    """Poll display state every 5s to detect automatic on/off transitions."""
    global _last_screen_state
    init_db()
    while True:
        try:
            cur = read_screen_state()
            if cur in ("on", "off"):
                with _screen_lock:
                    prev = _last_screen_state
                    recent_manual = (time.monotonic() - _last_manual_ts) < 6.0
                if prev is None:
                    log_screen_event(cur, "auto")
                elif cur != prev and not recent_manual:
                    log_screen_event(cur, "auto")
        except Exception:
            pass
        time.sleep(5)


def metrics_collector():
    """Background loop recording metrics every 30s and pruning >24h."""
    init_db()
    while True:
        try:
            rates = read_live_rates()
            mem = read_memory()
            thermals = read_thermals()
            temp_c = thermals[0]["temp_c"] if thermals else None
            watts = rates["rapl"].get("package")
            now = int(time.time())
            with sqlite3.connect(DB_PATH) as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO metrics (ts, cpu, ram, temp, watts) VALUES (?, ?, ?, ?, ?)",
                    (now, rates["cpu_percent"], mem["ram_percent"], temp_c, watts),
                )
                conn.execute("DELETE FROM metrics WHERE ts < ?", (now - 86400,))
        except Exception:
            pass
        time.sleep(30)


def read_history(hours: int) -> list:
    cutoff = int(time.time()) - max(1, min(24, hours)) * 3600
    try:
        with sqlite3.connect(DB_PATH) as conn:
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


def load_telegram_cfg() -> dict:
    try:
        return json.loads(TELEGRAM_CFG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"bot_token": "", "chat_id": "", "enabled": False}


def save_telegram_cfg(token: str, chat_id: str, enabled: bool):
    TELEGRAM_CFG_PATH.write_text(
        json.dumps({"bot_token": token.strip(), "chat_id": chat_id.strip(), "enabled": enabled}),
        encoding="utf-8",
    )


def send_telegram_msg(text: str, chat_id_override: str | None = None) -> tuple[bool, str]:
    cfg = load_telegram_cfg()
    token = cfg.get("bot_token", "")
    chat_id = chat_id_override or cfg.get("chat_id", "")
    if not token or not chat_id:
        return False, "Token ou Chat ID não configurado"
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
    req = Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(req, timeout=8) as resp:
            if resp.status == 200:
                return True, "Mensagem enviada!"
            return False, f"HTTP {resp.status}"
    except Exception as exc:
        return False, str(exc)


def handle_telegram_command(text: str) -> str:
    """Process authorized Telegram bot commands."""
    parts = text.strip().split()
    if not parts:
        return ""
    cmd = parts[0].lower().split("@")[0]
    arg = parts[1].lower() if len(parts) > 1 else ""

    if cmd in ("/start", "/ajuda", "/help"):
        keys = "|".join(PROJECTS.keys()) or "sistema"
        return (
            f"🤖 Comandos do {socket.gethostname()}:\n"
            "/status - Resumo do servidor e sistemas\n"
            f"/ligar <{keys}>\n"
            f"/desligar <{keys}>\n"
            "/tela_on - Acender tela\n"
            "/tela_off - Apagar tela"
        )
    if cmd == "/status":
        rates = read_live_rates()
        mem = read_memory()
        thermals = read_thermals()
        temp = f"{thermals[0]['temp_c']} °C" if thermals else "--"
        watts = rates["rapl"].get("package")
        w_str = f"{watts} W" if watts is not None else "--"
        projs = "\n".join(f"• {p['name']}: {p['status']} (:{p['port']})" for p in read_projects())
        return (
            f"🖥️ {socket.gethostname()}\n"
            f"CPU: {rates['cpu_percent']}% | Temp: {temp} | {w_str}\n"
            f"RAM: {mem['ram_percent']}% | Tela: {read_screen_state()}\n\n"
            f"Sistemas:\n{projs}"
        )
    if cmd == "/tela_on":
        ok, msg = control_screen("on", "manual_telegram")
        return "💡 Tela acesa!" if ok else f"Erro: {msg}"
    if cmd == "/tela_off":
        ok, msg = control_screen("off", "manual_telegram")
        return "🌙 Tela apagada!" if ok else f"Erro: {msg}"
    if cmd in ("/ligar", "/desligar"):
        if arg not in PROJECTS:
            keys = "|".join(PROJECTS.keys()) or "sistema"
            return f"Use: {cmd} <{keys}>"
        action = "start" if cmd == "/ligar" else "stop"
        send_telegram_msg(f"⏳ {'Ligando' if action == 'start' else 'Parando'} {PROJECTS[arg]['name']}...")
        ok, msg = control_project(arg, action)
        if not ok:
            return f"❌ Erro: {msg}"
        return "" if action == "start" else f"🔴 {PROJECTS[arg]['name']} parado!"
    return "Comando não reconhecido. Envie /ajuda"


def telegram_command_poller():
    """Long-poll Telegram getUpdates, accepting commands ONLY from the configured chat_id."""
    offset = 0
    while True:
        try:
            cfg = load_telegram_cfg()
            token = cfg.get("bot_token", "")
            allowed_chat = str(cfg.get("chat_id", "")).strip()
            if not token or not allowed_chat or not cfg.get("enabled"):
                time.sleep(5)
                continue
            url = f"https://api.telegram.org/bot{token}/getUpdates?timeout=25&offset={offset}"
            with urlopen(url, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for upd in data.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message") or {}
                cid = str((msg.get("chat") or {}).get("id", ""))
                text = msg.get("text", "")
                if cid == allowed_chat and text.startswith("/"):
                    reply = handle_telegram_command(text)
                    if reply:
                        send_telegram_msg(reply, cid)
        except Exception:
            time.sleep(5)


def alerts_monitor():
    """Monitor temperature, disk usage, and container state for Telegram alerts."""
    last_alert = {}
    prev_running = set()
    boot_notified = False
    while True:
        try:
            cfg = load_telegram_cfg()
            if cfg.get("enabled") and cfg.get("bot_token") and cfg.get("chat_id"):
                now = time.time()
                if not boot_notified:
                    ok, _ = send_telegram_msg(f"🟢 {socket.gethostname()} online! (Uptime: {read_uptime()}s)")
                    if ok:
                        boot_notified = True

                thermals = read_thermals()
                if thermals and thermals[0]["temp_c"] >= 75.0:
                    if now - last_alert.get("temp", 0) > 600:
                        send_telegram_msg(f"🔥 Alerta: CPU em {thermals[0]['temp_c']} °C no {socket.gethostname()}!")
                        last_alert["temp"] = now

                root_usage = shutil.disk_usage("/")
                pct = (root_usage.used / root_usage.total) * 100
                if pct >= 85.0 and now - last_alert.get("disk", 0) > 3600:
                    send_telegram_msg(f"💾 Alerta: Disco / em {pct:.1f}% no {socket.gethostname()}!")
                    last_alert["disk"] = now

                cur_running = {c["name"] for c in read_docker_containers() if c["state"] == "running"}
                stopped = prev_running - cur_running
                if stopped and now - last_alert.get("docker", 0) > 60:
                    send_telegram_msg(f"⚠️ Container parou no {socket.gethostname()}: {', '.join(sorted(stopped))}")
                    last_alert["docker"] = now
                prev_running = cur_running
        except Exception:
            pass
        time.sleep(30)


class DashboardHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def _send_json(self, code: int, data: dict):
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/stats":
            rates = read_live_rates()
            screen = read_screen_state()
            pkg_w = rates["rapl"].get("package")
            est_total_watts = None
            est_month_brl = None
            if pkg_w is not None:
                est_total_watts = round(pkg_w + 4.5 + (2.5 if screen == "on" else 0.0), 1)
                est_month_brl = round(((est_total_watts * 24 * 30) / 1000.0) * 0.85, 2)

            self._send_json(200, {
                "hostname": socket.gethostname(),
                "kernel": os.uname().release,
                "uptime_sec": read_uptime(),
                "load_avg": [round(x, 2) for x in os.getloadavg()],
                "cpu_percent": rates["cpu_percent"],
                "cpu_freqs": read_cpu_freqs(),
                "power": {
                    "cpu_watts": pkg_w,
                    "rapl": rates["rapl"],
                    "est_total_watts": est_total_watts,
                    "est_month_brl": est_month_brl,
                },
                "memory": read_memory(),
                "thermals": read_thermals(),
                "disks": read_disks(),
                "disk_io": rates["disk_io"],
                "smart": read_smart_health(),
                "services": read_services(),
                "network": {
                    **read_network(),
                    "wifi": read_wifi_signal(),
                    "io": rates["net_io"],
                },
                "processes": read_top_processes(),
                "containers": read_docker_containers(),
                "projects": read_projects(),
                "screen": screen,
                "screen_events": read_screen_events(15),
                "backlight": read_backlight(),
                "telegram": {
                    "configured": bool(load_telegram_cfg().get("bot_token") and load_telegram_cfg().get("chat_id")),
                    "enabled": bool(load_telegram_cfg().get("enabled")),
                    "chat_id": load_telegram_cfg().get("chat_id", ""),
                },
            })
            return

        if parsed.path == "/api/history":
            qs = parse_qs(parsed.query)
            hours = int(qs.get("hours", ["1"])[0])
            self._send_json(200, {"hours": hours, "points": read_history(hours)})
            return

        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "projects" and parts[3] == "logs":
            ok, logs = read_project_logs(parts[2])
            self._send_json(200 if ok else 400, {"ok": ok, "logs": logs})
            return

        if parsed.path == "/":
            self.path = "/index.html"
        super().do_GET()

    def do_POST(self):
        parts = [p for p in self.path.split("/") if p]
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "projects" and parts[3] in ("start", "stop"):
            ok, msg = control_project(parts[2], parts[3])
            self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
            return
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "screen" and parts[2] in ("on", "off"):
            ok, msg = control_screen(parts[2])
            self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
            return
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "power" and parts[2] in ("reboot", "shutdown"):
            action = parts[2]
            target_cmd = "/sbin/reboot" if action == "reboot" else "/sbin/poweroff"
            cfg = load_telegram_cfg()
            if cfg.get("enabled") and cfg.get("bot_token") and cfg.get("chat_id"):
                send_telegram_msg(f"{'🔄 Reiniciando' if action == 'reboot' else '🔴 Desligando'} {socket.gethostname()} pelo painel...")
            try:
                res = subprocess.run(["sudo", "-n", target_cmd], capture_output=True, text=True, timeout=5)
                if res.returncode != 0:
                    self._send_json(400, {"ok": False, "message": "Sem permissão sudo para energia (rode enable-power-btn.sh)"})
                    return
                self._send_json(200, {"ok": True, "message": "Comando enviado"})
            except (OSError, subprocess.SubprocessError) as exc:
                self._send_json(400, {"ok": False, "message": str(exc)})
            return
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "backlight":
            try:
                pct = int(parts[2])
            except ValueError:
                self._send_json(400, {"ok": False, "message": "Valor inválido"})
                return
            ok, msg = set_backlight(pct)
            self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
            return
        if parsed_path := urlparse(self.path).path:
            if parsed_path == "/api/alerts/config":
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    data = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    self._send_json(400, {"ok": False, "message": "JSON inválido"})
                    return
                cur = load_telegram_cfg()
                token = data.get("bot_token") or cur.get("bot_token", "")
                chat_id = data.get("chat_id") or cur.get("chat_id", "")
                enabled = bool(data.get("enabled", True))
                save_telegram_cfg(token, chat_id, enabled)
                self._send_json(200, {"ok": True, "message": "Configuração salva"})
                return
            if parsed_path == "/api/alerts/test":
                ok, msg = send_telegram_msg(f"✅ Teste de alerta do {socket.gethostname()} funcionando!")
                self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
                return
        self.send_error(404)

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    threading.Thread(target=metrics_collector, daemon=True).start()
    threading.Thread(target=alerts_monitor, daemon=True).start()
    threading.Thread(target=telegram_command_poller, daemon=True).start()
    threading.Thread(target=screen_watcher, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), DashboardHandler)
    print(f"Home Lab Dashboard running on http://0.0.0.0:{PORT}")
    server.serve_forever()
