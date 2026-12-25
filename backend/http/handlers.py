"""HTTP API route handlers preserving the exact JSON contract."""

from urllib.parse import parse_qs, unquote
import json
import subprocess

from backend.collectors import (
    build_power_summary,
    read_cpu_freqs,
    read_disks,
    read_ewelink_plug,
    read_hostname,
    read_kernel,
    read_live_rates,
    read_load_avg,
    read_memory,
    read_network,
    read_services,
    read_smart_health,
    read_thermals,
    read_top_processes,
    read_uptime,
    read_wifi_signal,
    safe_call,
)
from backend.collectors.ewelink import schedule_plug_off
from backend.config import load_telegram_cfg, save_telegram_cfg
from backend.db import (
    clear_router_logs,
    insert_system_event,
    list_router_logs,
    read_history,
    read_screen_events,
    read_system_events,
    update_network_device,
)
from backend.monitors import control_cebraspe_monitor, read_monitors
from backend.network_monitor import home_network_monitor, normalize_mac
from backend.syslog_receiver import syslog_receiver
from backend.projects import (
    control_project,
    read_docker_containers,
    read_project_logs,
    read_projects,
    update_project_wake_config,
)
from backend.screen import (
    control_screen,
    read_backlight,
    read_screen_state,
    set_backlight,
)
from backend.telegram_bot import send_telegram_msg

MAX_JSON_BODY_BYTES = 16384


class RequestContext:
    """Normalized request data passed into route handlers."""

    def __init__(self, path: str, query: str, body_bytes: bytes, client_ip: str = ""):
        self.path = path
        self.query = query
        self.body_bytes = body_bytes
        self.client_ip = client_ip


def handle_get_stats(_ctx: RequestContext, _params: tuple[str, ...]) -> tuple[int, dict]:
    """GET /api/stats - full system, sensor, service, and project snapshot."""
    rates = read_live_rates()
    screen = safe_call(read_screen_state, "unknown")
    power = safe_call(
        lambda: build_power_summary(rates["rapl"], screen),
        {
            "cpu_watts": None,
            "rapl": {"package": None, "core": None, "uncore": None, "dram": None},
            "est_total_watts": None,
            "est_month_brl": None,
        },
    )
    net_info = safe_call(read_network, {"local_ips": [], "tailscale_ip": None})
    tg_cfg = safe_call(load_telegram_cfg, {"bot_token": "", "chat_id": "", "enabled": False})

    payload = {
        "hostname": safe_call(read_hostname, "homelab"),
        "kernel": safe_call(read_kernel, None),
        "uptime_sec": safe_call(read_uptime, None),
        "load_avg": safe_call(read_load_avg, []),
        "cpu_percent": rates["cpu_percent"],
        "cpu_cores": rates.get("cpu_cores", []),
        "cpu_freqs": safe_call(read_cpu_freqs, []),
        "power": power,
        "memory": safe_call(
            read_memory,
            {
                "ram_total": None,
                "ram_used": None,
                "ram_cached": None,
                "ram_free": None,
                "ram_percent": None,
                "swap_total": None,
                "swap_used": None,
                "swap_percent": None,
            },
        ),
        "thermals": safe_call(read_thermals, []),
        "disks": safe_call(read_disks, []),
        "disk_io": rates["disk_io"],
        "smart": safe_call(read_smart_health, None),
        "services": safe_call(read_services, []),
        "network": {
            **net_info,
            "wifi": safe_call(read_wifi_signal, None),
            "io": rates["net_io"],
        },
        "home_network": safe_call(
            lambda: {
                "summary": home_network_monitor.get_snapshot()["summary"],
                "internet": home_network_monitor.get_snapshot()["internet"],
            },
            None,
        ),
        "processes": safe_call(read_top_processes, []),
        "containers": safe_call(read_docker_containers, []),
        "projects": safe_call(read_projects, []),
        "monitors": safe_call(read_monitors, []),
        "screen": screen,
        "screen_events": safe_call(lambda: read_screen_events(15), []),
        "system_events": safe_call(lambda: read_system_events(30), []),
        "backlight": safe_call(read_backlight, {"percent": None, "raw": None, "max": None}),
        "plug": safe_call(read_ewelink_plug, None),
        "telegram": {
            "configured": bool(tg_cfg.get("bot_token") and tg_cfg.get("chat_id")),
            "enabled": bool(tg_cfg.get("enabled")),
            "chat_id": tg_cfg.get("chat_id", ""),
        },
    }
    return 200, payload


def handle_get_history(ctx: RequestContext, _params: tuple[str, ...]) -> tuple[int, dict]:
    """GET /api/history?hours=1|24 - historical SQLite series."""
    qs = parse_qs(ctx.query)
    raw_hours = qs.get("hours", ["1"])[0]
    try:
        hours = int(raw_hours)
    except ValueError:
        return 400, {"ok": False, "message": "Parâmetro hours inválido"}
    if hours < 1 or hours > 24:
        hours = max(1, min(24, hours))
    return 200, {"hours": hours, "points": read_history(hours)}


def handle_get_project_logs(_ctx: RequestContext, params: tuple[str, ...]) -> tuple[int, dict]:
    """GET /api/projects/<id>/logs - recent Docker Compose logs."""
    pid = params[0]
    ok, logs = read_project_logs(pid)
    return (200 if ok else 400), {"ok": ok, "logs": logs}


def handle_post_project_action(_ctx: RequestContext, params: tuple[str, ...]) -> tuple[int, dict]:
    """POST /api/projects/<id>/start|stop - start or stop Docker Compose stack."""
    pid, action = params[0], params[1]
    ok, msg = control_project(pid, action)
    if ok:
        insert_system_event("project_action", "info", pid, f"Ação {action} executada pelo painel")
    return (200 if ok else 400), {"ok": ok, "message": msg}


def handle_post_project_wake_config(
    ctx: RequestContext, params: tuple[str, ...]
) -> tuple[int, dict]:
    """POST /api/projects/<id>/wake-config - update Wake-on-Demand settings."""
    pid = params[0]
    raw = ctx.body_bytes or b"{}"
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return 400, {"ok": False, "message": "JSON invalido"}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return 400, {"ok": False, "message": "JSON invalido"}

    on_demand = data["on_demand"] if "on_demand" in data else None
    if on_demand is not None and not isinstance(on_demand, bool):
        return 400, {"ok": False, "message": "Campo on_demand deve ser booleano"}
    idle_minutes = data["idle_minutes"] if "idle_minutes" in data else None
    if idle_minutes is not None and isinstance(idle_minutes, bool):
        return 400, {"ok": False, "message": "Campo idle_minutes invalido"}

    ok, msg, project = update_project_wake_config(
        pid, on_demand=on_demand, idle_minutes=idle_minutes
    )
    if not ok:
        return 400, {"ok": False, "message": msg}
    return 200, {"ok": True, "message": msg, "project": project}


def handle_post_monitor_cebraspe(_ctx: RequestContext, params: tuple[str, ...]) -> tuple[int, dict]:
    """POST /api/monitors/cebraspe/start|stop - control Cebraspe user systemd service."""
    action = params[0]
    ok, msg = control_cebraspe_monitor(action)
    if ok:
        verb = "ativado" if action == "start" else "desativado"
        level = "ok" if action == "start" else "info"
        insert_system_event("monitor_action", level, "cebraspe-monitor", f"Serviço {verb} pelo painel")
    else:
        insert_system_event(
            "monitor_action",
            "warn",
            "cebraspe-monitor",
            f"Falha ao executar {action}: {msg[:140]}",
        )
    return (200 if ok else 400), {"ok": ok, "message": msg}


def handle_post_screen(ctx: RequestContext, params: tuple[str, ...]) -> tuple[int, dict]:
    """POST /api/screen/on|off - turn physical screen on or off."""
    action = params[0]
    source = f"manual_panel:{ctx.client_ip}" if ctx.client_ip else "manual_panel"
    ok, msg = control_screen(action, source)
    return (200 if ok else 400), {"ok": ok, "message": msg}


def handle_post_backlight(_ctx: RequestContext, params: tuple[str, ...]) -> tuple[int, dict]:
    """POST /api/backlight/<pct> - adjust display brightness (0..100)."""
    raw_pct = params[0]
    try:
        pct = int(raw_pct)
    except ValueError:
        return 400, {"ok": False, "message": "Valor inválido"}
    if pct < 0 or pct > 100:
        return 400, {"ok": False, "message": "Valor fora do intervalo (0 a 100)"}
    ok, msg = set_backlight(pct)
    return (200 if ok else 400), {"ok": ok, "message": msg}


def handle_post_alerts_config(ctx: RequestContext, _params: tuple[str, ...]) -> tuple[int, dict]:
    """POST /api/alerts/config - update Telegram bot configuration."""
    raw = ctx.body_bytes or b"{}"
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return 400, {"ok": False, "message": "JSON inválido"}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return 400, {"ok": False, "message": "JSON inválido"}

    cur = load_telegram_cfg()
    bot_secret = str(data.get("bot_token") or cur.get("bot_token", ""))
    chat_id = str(data.get("chat_id") or cur.get("chat_id", ""))
    enabled = bool(data.get("enabled", True))
    try:
        save_telegram_cfg(bot_secret, chat_id, enabled)
    except OSError as exc:
        return 400, {"ok": False, "message": str(exc)}
    return 200, {"ok": True, "message": "Configuração salva"}


def handle_post_alerts_test(_ctx: RequestContext, _params: tuple[str, ...]) -> tuple[int, dict]:
    """POST /api/alerts/test - send test alert to configured Telegram chat."""
    host = read_hostname()
    ok, msg = send_telegram_msg(
        f"<b>[TESTE OK]</b> Conexão com <code>{host}</code> funcionando normalmente."
    )
    return (200 if ok else 400), {"ok": ok, "message": msg}


def handle_post_alerts_notify(ctx: RequestContext, _params: tuple[str, ...]) -> tuple[int, dict]:
    """POST /api/alerts/notify - forward custom notification text to Telegram."""
    raw = ctx.body_bytes or b"{}"
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return 400, {"ok": False, "message": "JSON inválido"}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return 400, {"ok": False, "message": "JSON inválido"}

    text = str(data.get("message", "")).strip()
    if not text:
        return 400, {"ok": False, "message": "Campo message obrigatório"}
    ok, msg = send_telegram_msg(text[:1000])
    return (200 if ok else 400), {"ok": ok, "message": msg}


def handle_get_network_monitor(_ctx: RequestContext, _params: tuple[str, ...]) -> tuple[int, dict]:
    """GET /api/network - home LAN devices and internet outage history."""
    return 200, home_network_monitor.get_snapshot()


def handle_post_network_scan(_ctx: RequestContext, _params: tuple[str, ...]) -> tuple[int, dict]:
    """POST /api/network/scan - trigger an immediate LAN ARP/ping sweep scan."""
    snapshot = home_network_monitor.scan_lan(run_sweep=True)
    return 200, {"ok": True, **snapshot}


def handle_post_network_speedtest(_ctx: RequestContext, _params: tuple[str, ...]) -> tuple[int, dict]:
    """POST /api/network/speedtest - run an immediate internet speed test."""
    snapshot = home_network_monitor.run_speed_test()
    return 200, {"ok": True, **snapshot}


def handle_get_router_logs(ctx: RequestContext, _params: tuple[str, ...]) -> tuple[int, dict]:
    """GET /api/network/router-logs?limit=100&severity=&q= - router UDP syslog entries."""
    qs = parse_qs(ctx.query)
    raw_limit = qs.get("limit", ["100"])[0]
    try:
        limit = int(raw_limit)
    except ValueError:
        limit = 100
    severity = qs.get("severity", [""])[0]
    q = qs.get("q", [""])[0]
    return 200, {
        "ok": True,
        "receiver": syslog_receiver.get_status(),
        "logs": list_router_logs(limit=limit, severity=severity, query=q),
    }


def handle_post_router_logs_clear(
    _ctx: RequestContext, _params: tuple[str, ...]
) -> tuple[int, dict]:
    """POST /api/network/router-logs/clear - delete all stored router syslog entries."""
    removed = clear_router_logs()
    return 200, {"ok": True, "removed": removed}


def handle_post_network_device(ctx: RequestContext, params: tuple[str, ...]) -> tuple[int, dict]:
    """POST /api/network/devices/<mac> - update nickname and known flag."""
    mac = normalize_mac(unquote(params[0]))
    if not mac:
        return 400, {"ok": False, "message": "MAC invalido"}
    raw = ctx.body_bytes or b"{}"
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return 400, {"ok": False, "message": "JSON invalido"}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return 400, {"ok": False, "message": "JSON invalido"}

    nickname = data.get("nickname") if "nickname" in data else None
    if nickname is not None and not isinstance(nickname, str):
        return 400, {"ok": False, "message": "Campo nickname deve ser texto"}
    known = data.get("known") if "known" in data else None
    if known is not None and not isinstance(known, bool):
        return 400, {"ok": False, "message": "Campo known deve ser booleano"}

    updated = update_network_device(mac, nickname=nickname, known=known)
    if updated is None:
        return 404, {"ok": False, "message": "Dispositivo nao encontrado"}
    return 200, {"ok": True, "device": updated}


def handle_post_power(_ctx: RequestContext, params: tuple[str, ...]) -> tuple[int, dict]:
    """POST /api/power/reboot|shutdown - trigger system reboot or poweroff via sudo."""
    action = params[0]
    target_cmd = "/sbin/reboot" if action == "reboot" else "/sbin/poweroff"
    host = read_hostname()
    insert_system_event("power", "warn", host, f"Comando {action} solicitado pelo painel")
    plug_note = ""
    if action == "shutdown":
        plug_ok, plug_msg = schedule_plug_off(120)
        plug_note = f" ({plug_msg})" if plug_ok else f" (Aviso tomada: {plug_msg})"
    cfg = load_telegram_cfg()
    if cfg.get("enabled") and cfg.get("bot_token") and cfg.get("chat_id"):
        verb = "Reiniciando" if action == "reboot" else "Desligando"
        send_telegram_msg(f"<b>[ENERGIA]</b> {verb} <code>{read_hostname()}</code> pelo painel.{plug_note}")
    try:
        res = subprocess.run(
            ["sudo", "-n", target_cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if res.returncode != 0:
            return 400, {
                "ok": False,
                "message": "Sem permissão sudo para energia (rode scripts/enable-power-btn.sh)",
            }
        return 200, {"ok": True, "message": "Comando enviado"}
    except (OSError, subprocess.SubprocessError) as exc:
        return 400, {"ok": False, "message": str(exc)}
