"""Background daemon workers: metrics_collector, alerts_monitor, telegram_command_poller, screen_watcher."""

from datetime import datetime
from urllib.request import urlopen
import json
import shutil
import subprocess
import threading
import time

from backend.collectors import (
    read_hostname,
    read_live_rates,
    read_memory,
    read_thermals,
    read_uptime,
)
from backend.config import load_telegram_cfg
from backend.db import init_db, insert_metric_point, insert_system_event
from backend.projects import read_docker_containers
from backend.network_monitor import home_network_monitor
from backend.screen import check_and_log_auto_transition, read_screen_state
from backend.syslog_receiver import syslog_receiver
from backend.telegram_bot import handle_telegram_command, send_telegram_msg
from backend.wake_on_demand import is_expected_stop, wake_manager

_stop_event = threading.Event()
_worker_threads: list[threading.Thread] = []


def screen_watcher(stop_event: threading.Event | None = None) -> None:
    """Poll display state every 5s to detect automatic on/off transitions."""
    ev = stop_event or _stop_event
    init_db()
    while not ev.is_set():
        try:
            cur = read_screen_state()
            check_and_log_auto_transition(cur)
        except Exception:
            pass
        if ev.wait(5.0):
            break


def metrics_collector(stop_event: threading.Event | None = None) -> None:
    """Background loop recording metrics every 30s and pruning records older than 24h."""
    ev = stop_event or _stop_event
    init_db()
    while not ev.is_set():
        try:
            rates = read_live_rates()
            mem = read_memory()
            thermals = read_thermals()
            temp_c = thermals[0]["temp_c"] if thermals else None
            watts = rates["rapl"].get("package")
            insert_metric_point(
                cpu=rates["cpu_percent"],
                ram=mem["ram_percent"],
                temp=temp_c,
                watts=watts,
            )
        except Exception:
            pass
        if ev.wait(30.0):
            break


def telegram_command_poller(stop_event: threading.Event | None = None) -> None:
    """Long-poll Telegram getUpdates, accepting commands strictly from configured chat_id."""
    ev = stop_event or _stop_event
    offset = 0
    while not ev.is_set():
        try:
            cfg = load_telegram_cfg()
            bot_secret = cfg.get("bot_token", "")
            allowed_chat = str(cfg.get("chat_id", "")).strip()
            if not bot_secret or not allowed_chat or not cfg.get("enabled"):
                if ev.wait(5.0):
                    break
                continue
            url = f"https://api.telegram.org/bot{bot_secret}/getUpdates?timeout=25&offset={offset}"
            with urlopen(url, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for upd in data.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message") or {}
                cid = str((msg.get("chat") or {}).get("id", ""))
                text = msg.get("text", "")
                if cid == allowed_chat and isinstance(text, str) and text.startswith("/"):
                    reply = handle_telegram_command(text)
                    if reply:
                        send_telegram_msg(reply, cid)
        except Exception:
            if ev.wait(5.0):
                break


def _inspect_container_exit(name: str) -> str:
    """Return exit code and OOM status for a stopped Docker container."""
    try:
        res = subprocess.run(
            [
                "docker",
                "inspect",
                name,
                "--format",
                "{{.State.Status}}|{{.State.ExitCode}}|{{.State.OOMKilled}}|{{.State.Error}}",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return "Container encerrado"
        parts = res.stdout.strip().split("|", 3)
        status = parts[0] if len(parts) > 0 else "exited"
        exit_code = parts[1] if len(parts) > 1 else "?"
        oom = parts[2] if len(parts) > 2 else "false"
        err = parts[3].strip() if len(parts) > 3 else ""
        detail = f"Status={status}, ExitCode={exit_code}, OOMKilled={oom}"
        if err:
            detail += f" ({err[:120]})"
        return detail
    except (OSError, subprocess.SubprocessError):
        return "Container encerrado"


def alerts_monitor(stop_event: threading.Event | None = None) -> None:
    """Monitor boot, temperature, disk usage, and container state for logs and Telegram alerts."""
    ev = stop_event or _stop_event
    init_db()
    last_alert: dict[str, float] = {}
    prev_running: set[str] = set()
    initialized_containers = False
    boot_notified = False
    boot_logged = False
    while not ev.is_set():
        try:
            cfg = load_telegram_cfg()
            tg_active = bool(cfg.get("enabled") and cfg.get("bot_token") and cfg.get("chat_id"))
            now = time.time()
            host = read_hostname()

            up = read_uptime()
            up_str = f"{up}s" if up is not None else "--"
            if not boot_logged:
                insert_system_event("boot", "ok", host, f"Servidor online (uptime {up_str})")
                boot_logged = True
            if tg_active and not boot_notified:
                ok, _ = send_telegram_msg(f"[OK] {host} online! (Uptime: {up_str})")
                if ok:
                    boot_notified = True

            thermals = read_thermals()
            if thermals and thermals[0]["temp_c"] >= 75.0:
                if now - last_alert.get("temp", 0) > 600:
                    temp_c = thermals[0]["temp_c"]
                    insert_system_event("high_temp", "warn", host, f"CPU em {temp_c} C")
                    if tg_active:
                        send_telegram_msg(f"[ALERTA] CPU em {temp_c} C no {host}!")
                    last_alert["temp"] = now

            try:
                root_usage = shutil.disk_usage("/")
                if root_usage.total > 0:
                    pct = (root_usage.used / root_usage.total) * 100
                    if pct >= 85.0 and now - last_alert.get("disk", 0) > 3600:
                        insert_system_event("high_disk", "warn", host, f"Disco / em {pct:.1f}%")
                        if tg_active:
                            send_telegram_msg(f"[ALERTA] Disco / em {pct:.1f}% no {host}!")
                        last_alert["disk"] = now
            except OSError:
                pass

            cur_running = {
                c["name"]
                for c in read_docker_containers()
                if c.get("state") == "running" and c.get("name")
            }
            if initialized_containers:
                stopped = prev_running - cur_running
                started = cur_running - prev_running
                unexpected_stopped: list[str] = []
                for cname in sorted(stopped):
                    if is_expected_stop(cname):
                        continue
                    unexpected_stopped.append(cname)
                    detail = _inspect_container_exit(cname)
                    insert_system_event("container_stopped", "danger", cname, detail)
                for cname in sorted(started):
                    insert_system_event("container_started", "ok", cname, "Container em execução")
                if unexpected_stopped and tg_active and now - last_alert.get("docker", 0) > 60:
                    names = ", ".join(unexpected_stopped)
                    send_telegram_msg(f"[ALERTA] Container parou no {host}: {names}")
                    last_alert["docker"] = now
            prev_running = cur_running
            initialized_containers = True
        except Exception:
            pass
        if ev.wait(30.0):
            break


def idle_hibernator(stop_event: threading.Event | None = None) -> None:
    """Reconcile Wake-on-Demand proxies and stop idle on-demand projects every 30s."""
    ev = stop_event or _stop_event
    init_db()
    try:
        wake_manager.reconcile_proxies()
    except Exception:
        pass
    while not ev.is_set():
        try:
            wake_manager.reconcile_proxies()
            wake_manager.check_idle_projects()
        except Exception:
            pass
        if ev.wait(30.0):
            break


def network_monitor_worker(stop_event: threading.Event | None = None) -> None:
    """Check internet every 30s, scan LAN every 60s, and run speed test on top of each hour."""
    ev = stop_event or _stop_event
    init_db()
    tick = 0
    now_dt = datetime.now()
    last_speed_hour = (now_dt.year, now_dt.month, now_dt.day, now_dt.hour)
    while not ev.is_set():
        try:
            home_network_monitor.check_internet()
        except Exception:
            pass
        if tick % 2 == 0:
            try:
                home_network_monitor.scan_lan(run_sweep=True)
            except Exception:
                pass
        cur_dt = datetime.now()
        cur_hour_key = (cur_dt.year, cur_dt.month, cur_dt.day, cur_dt.hour)
        if cur_hour_key != last_speed_hour:
            last_speed_hour = cur_hour_key
            try:
                home_network_monitor.run_speed_test()
            except Exception:
                pass
        tick += 1
        if ev.wait(30.0):
            break


def syslog_receiver_worker(stop_event: threading.Event | None = None) -> None:
    """Listen for router UDP syslog packets on SYSLOG_PORT until stop_event is set."""
    ev = stop_event or _stop_event
    init_db()
    syslog_receiver.serve(ev)


def start_workers() -> list[threading.Thread]:
    """Start daemon background threads if not already running."""
    _stop_event.clear()
    targets = (
        ("metrics_collector", metrics_collector),
        ("alerts_monitor", alerts_monitor),
        ("telegram_command_poller", telegram_command_poller),
        ("screen_watcher", screen_watcher),
        ("idle_hibernator", idle_hibernator),
        ("network_monitor", network_monitor_worker),
        ("syslog_receiver", syslog_receiver_worker),
    )
    started: list[threading.Thread] = []
    for name, fn in targets:
        thread = threading.Thread(target=fn, args=(_stop_event,), name=name, daemon=True)
        thread.start()
        started.append(thread)
    _worker_threads.clear()
    _worker_threads.extend(started)
    return started


def stop_workers(timeout: float = 1.5) -> None:
    """Signal all background workers to exit cleanly."""
    _stop_event.set()
    for thread in list(_worker_threads):
        if thread.is_alive():
            thread.join(timeout=timeout)
