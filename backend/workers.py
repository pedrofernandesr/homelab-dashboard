"""Background daemon workers: metrics_collector, alerts_monitor, telegram_command_poller, screen_watcher."""

from urllib.request import urlopen
import json
import shutil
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
from backend.db import init_db, insert_metric_point
from backend.projects import read_docker_containers
from backend.screen import check_and_log_auto_transition, read_screen_state
from backend.telegram_bot import handle_telegram_command, send_telegram_msg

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


def alerts_monitor(stop_event: threading.Event | None = None) -> None:
    """Monitor boot, temperature, disk usage, and container state for Telegram alerts."""
    ev = stop_event or _stop_event
    last_alert: dict[str, float] = {}
    prev_running: set[str] = set()
    boot_notified = False
    while not ev.is_set():
        try:
            cfg = load_telegram_cfg()
            if cfg.get("enabled") and cfg.get("bot_token") and cfg.get("chat_id"):
                now = time.time()
                host = read_hostname()

                if not boot_notified:
                    up = read_uptime()
                    up_str = f"{up}s" if up is not None else "--"
                    ok, _ = send_telegram_msg(f"[OK] {host} online! (Uptime: {up_str})")
                    if ok:
                        boot_notified = True

                thermals = read_thermals()
                if thermals and thermals[0]["temp_c"] >= 75.0:
                    if now - last_alert.get("temp", 0) > 600:
                        send_telegram_msg(
                            f"[ALERTA] CPU em {thermals[0]['temp_c']} C no {host}!"
                        )
                        last_alert["temp"] = now

                try:
                    root_usage = shutil.disk_usage("/")
                    if root_usage.total > 0:
                        pct = (root_usage.used / root_usage.total) * 100
                        if pct >= 85.0 and now - last_alert.get("disk", 0) > 3600:
                            send_telegram_msg(
                                f"[ALERTA] Disco / em {pct:.1f}% no {host}!"
                            )
                            last_alert["disk"] = now
                except OSError:
                    pass

                cur_running = {
                    c["name"]
                    for c in read_docker_containers()
                    if c.get("state") == "running" and c.get("name")
                }
                stopped = prev_running - cur_running
                if stopped and now - last_alert.get("docker", 0) > 60:
                    names = ", ".join(sorted(stopped))
                    send_telegram_msg(
                        f"[ALERTA] Container parou no {host}: {names}"
                    )
                    last_alert["docker"] = now
                prev_running = cur_running
        except Exception:
            pass
        if ev.wait(30.0):
            break


def start_workers() -> list[threading.Thread]:
    """Start the four daemon background threads if not already running."""
    _stop_event.clear()
    targets = (
        ("metrics_collector", metrics_collector),
        ("alerts_monitor", alerts_monitor),
        ("telegram_command_poller", telegram_command_poller),
        ("screen_watcher", screen_watcher),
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
