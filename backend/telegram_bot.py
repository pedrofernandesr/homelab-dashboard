"""Telegram Bot messaging and command dispatcher with clean HTML formatting."""

from html import escape
from urllib.request import Request, urlopen
import json

from backend.collectors import (
    read_ewelink_plug,
    read_hostname,
    read_live_rates,
    read_memory,
    read_thermals,
    safe_call,
)
from backend.config import load_projects, load_telegram_cfg
from backend.network_monitor import home_network_monitor
from backend.projects import control_project, read_projects, validate_project_id
from backend.screen import control_screen, read_screen_state


def send_telegram_msg(text: str, chat_id_override: str | None = None) -> tuple[bool, str]:
    """Send an HTML-formatted Telegram message to the configured chat_id."""
    cfg = load_telegram_cfg()
    bot_secret = cfg.get("bot_token", "")
    chat_id = chat_id_override or cfg.get("chat_id", "")
    if not bot_secret or not chat_id:
        return False, "Token ou Chat ID não configurado"
    url = f"https://api.telegram.org/bot{bot_secret}/sendMessage"
    payload = json.dumps({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    req = Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=8) as resp:
            if resp.status == 200:
                return True, "Mensagem enviada!"
            return False, f"HTTP {resp.status}"
    except Exception as exc:
        return False, str(exc)


def handle_telegram_command(text: str) -> str:
    """Process authorized Telegram bot commands and return HTML-formatted reply."""
    parts = text.strip().split()
    if not parts:
        return ""
    cmd = parts[0].lower().split("@")[0]
    arg = parts[1].lower() if len(parts) > 1 else ""
    projects = load_projects()
    host = escape(read_hostname())

    if cmd in ("/start", "/ajuda", "/help"):
        keys = "|".join(projects.keys()) or "sistema"
        return (
            f"<b>COMANDOS DO SERVIDOR</b> <code>{host}</code>\n"
            "------------------------\n"
            "<code>/status</code> — Resumo completo em tempo real\n"
            "<code>/rede</code> — Dispositivos online na LAN e internet\n"
            "<code>/links</code> — Todos os links (casa, Tailscale e publicos)\n"
            f"<code>/ligar &lt;{escape(keys)}&gt;</code>\n"
            f"<code>/desligar &lt;{escape(keys)}&gt;</code>\n"
            "<code>/tela_on</code> — Acender display\n"
            "<code>/tela_off</code> — Apagar display"
        )

    if cmd == "/rede":
        snap = home_network_monitor.get_snapshot()
        summary = snap["summary"]
        inet = snap["internet"]
        if inet["online"] is True:
            lat = f" ({inet['latency_ms']} ms)" if inet.get("latency_ms") is not None else ""
            inet_str = f"Online{lat}"
        elif inet["online"] is False:
            inet_str = "Offline"
        else:
            inet_str = "--"

        online_devs = [d for d in snap["devices"] if d["online"]]
        known_online = [d for d in online_devs if d["known"]]
        unknown_online = [d for d in online_devs if not d["known"]]

        lines = [
            f"<b>REDE DA CASA</b> <code>{escape(snap['subnet'])}</code>",
            "------------------------",
            f"<b>Internet:</b> <code>{escape(inet_str)}</code>",
            (
                f"<b>Online agora:</b> <code>{summary['online']}</code> "
                f"(Conhecidos: <code>{summary['known_online']}</code> | "
                f"Desconhecidos: <code>{summary['unknown_online']}</code>)"
            ),
            "",
            "<b>Conhecidos online:</b>",
        ]
        if known_online:
            for d in known_online:
                label = d["nickname"] or d["vendor"] or d["mac"]
                lines.append(f"  - {escape(label)} (<code>{escape(d['ip'])}</code>)")
        else:
            lines.append("  Nenhum")

        lines.append("")
        lines.append("<b>Desconhecidos online:</b>")
        if unknown_online:
            for d in unknown_online:
                extra = d["nickname"] or d["vendor"] or "Fabricante desconhecido"
                lines.append(
                    f"  - <code>{escape(d['ip'])}</code> | <code>{escape(d['mac'])}</code> ({escape(extra)})"
                )
        else:
            lines.append("  Nenhum")
        return "\n".join(lines)

    if cmd == "/links":
        from backend.collectors import read_network
        net = read_network()
        local_ip = (net.get("local_ips") or ["192.168.1.107"])[0]
        ts_ip = net.get("tailscale_ip") or "100.119.221.16"
        lines = [
            f"<b>LINKS DO SERVIDOR</b> <code>{host}</code>",
            "------------------------",
            "<b>Na rua / faculdade (com Tailscale ligado):</b>",
            f"  Painel: http://{ts_ip}:8080",
            f"  Arquivos: http://{ts_ip}:3004",
            f"  AdGuard: http://{ts_ip}:3003",
            "  Cifras PWA: https://pedro-linux.tail4e705f.ts.net:8444",
            "  Ordem de Servico: https://pedro-linux.tail4e705f.ts.net:8445",
            "",
            "<b>Em casa (Wi-Fi):</b>",
            f"  Painel: http://{local_ip}:8080",
            "",
            "<b>Publicos (sem Tailscale):</b>",
            "  Playloop: https://pedro-linux.tail4e705f.ts.net",
            "  Maozinha: https://pedro-linux.tail4e705f.ts.net:8443",
            "  TarefasRH: https://pedro-linux.tail4e705f.ts.net:10000",
        ]
        return "\n".join(lines)

    if cmd == "/status":
        rates = read_live_rates()
        mem = read_memory()
        thermals = read_thermals()
        plug = safe_call(read_ewelink_plug, None)

        cpu_str = f"{rates['cpu_percent']}%" if rates["cpu_percent"] is not None else "--"
        ram_str = f"{mem['ram_percent']}%" if mem["ram_percent"] is not None else "--"
        temp = f"{thermals[0]['temp_c']} C" if thermals else "--"
        watts = rates["rapl"].get("package")
        w_str = f"{watts} W" if watts is not None else "--"
        scr = read_screen_state()
        scr_lbl = "Acesa" if scr == "on" else ("Apagada" if scr == "off" else "--")

        plug_line = ""
        if plug:
            pw = f"{plug['power_w']:.2f} W" if plug.get("power_w") is not None else "--"
            vv = f"{plug['voltage_v']:.1f} V" if plug.get("voltage_v") is not None else "--"
            dk = f"{plug['day_kwh']:.2f} kWh" if plug.get("day_kwh") is not None else "--"
            plug_line = f"\n<b>Tomada:</b> <code>{pw}</code> | <code>{vv}</code> | <code>{dk}</code> hoje"

        proj_lines = []
        for p in read_projects():
            st = "ON" if p["status"] == "running" else ("PARCIAL" if p["status"] == "partial" else "OFF")
            proj_lines.append(f"  [<b>{st}</b>] {escape(p['name'])} (<code>:{p['port']}</code>)")
        projs_text = "\n".join(proj_lines) if proj_lines else "  Nenhum projeto configurado"

        return (
            f"<b>STATUS DO SERVIDOR</b> <code>{host}</code>\n"
            "────────────────────────\n"
            f"<b>CPU:</b> <code>{cpu_str}</code>  |  <b>Temp:</b> <code>{temp}</code>  |  <b>RAPL:</b> <code>{w_str}</code>\n"
            f"<b>RAM:</b> <code>{ram_str}</code>  |  <b>Tela:</b> <code>{scr_lbl}</code>"
            f"{plug_line}\n\n"
            f"<b>Sistemas</b>\n{projs_text}"
        )

    if cmd == "/tela_on":
        ok, msg = control_screen("on", "manual_telegram")
        return "<b>[OK]</b> Tela acesa." if ok else f"<b>[ERRO]</b> {escape(msg)}"

    if cmd == "/tela_off":
        ok, msg = control_screen("off", "manual_telegram")
        return "<b>[OK]</b> Tela apagada." if ok else f"<b>[ERRO]</b> {escape(msg)}"

    if cmd in ("/ligar", "/desligar"):
        if not validate_project_id(arg) or arg not in projects:
            keys = "|".join(projects.keys()) or "sistema"
            return f"Use: <code>{escape(cmd)} &lt;{escape(keys)}&gt;</code>"
        action = "start" if cmd == "/ligar" else "stop"
        proj_name = escape(str(projects[arg].get("name", arg)))
        verb = "Ligando" if action == "start" else "Parando"
        send_telegram_msg(f"<b>[AGUARDE]</b> {verb} <b>{proj_name}</b>...")
        ok, msg = control_project(arg, action)
        if not ok:
            return f"<b>[ERRO]</b> {escape(msg)}"
        return "" if action == "start" else f"<b>[OFF]</b> <b>{proj_name}</b> parado."

    return "Comando não reconhecido. Envie <code>/ajuda</code>."
