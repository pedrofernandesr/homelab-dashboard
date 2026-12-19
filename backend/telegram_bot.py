"""Telegram Bot messaging and command dispatcher (pure text, no decorative symbols)."""

from urllib.request import Request, urlopen
import json

from backend.collectors import read_hostname, read_live_rates, read_memory, read_thermals
from backend.config import load_projects, load_telegram_cfg
from backend.projects import control_project, read_projects, validate_project_id
from backend.screen import control_screen, read_screen_state


def send_telegram_msg(text: str, chat_id_override: str | None = None) -> tuple[bool, str]:
    """Send a plain-text Telegram message to the configured chat_id."""
    cfg = load_telegram_cfg()
    bot_secret = cfg.get("bot_token", "")
    chat_id = chat_id_override or cfg.get("chat_id", "")
    if not bot_secret or not chat_id:
        return False, "Token ou Chat ID não configurado"
    url = f"https://api.telegram.org/bot{bot_secret}/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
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
    """Process authorized Telegram bot commands and return plain-text reply."""
    parts = text.strip().split()
    if not parts:
        return ""
    cmd = parts[0].lower().split("@")[0]
    arg = parts[1].lower() if len(parts) > 1 else ""
    projects = load_projects()
    host = read_hostname()

    if cmd in ("/start", "/ajuda", "/help"):
        keys = "|".join(projects.keys()) or "sistema"
        return (
            f"[AJUDA] Comandos do {host}:\n"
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
        cpu_str = f"{rates['cpu_percent']}%" if rates["cpu_percent"] is not None else "--"
        ram_str = f"{mem['ram_percent']}%" if mem["ram_percent"] is not None else "--"
        temp = f"{thermals[0]['temp_c']} C" if thermals else "--"
        watts = rates["rapl"].get("package")
        w_str = f"{watts} W" if watts is not None else "--"
        proj_lines = [
            f"- {p['name']}: {p['status']} (:{p['port']})" for p in read_projects()
        ]
        projs_text = "\n".join(proj_lines) if proj_lines else "- Nenhum projeto configurado"
        return (
            f"[STATUS] {host}\n"
            f"CPU: {cpu_str} | Temp: {temp} | {w_str}\n"
            f"RAM: {ram_str} | Tela: {read_screen_state()}\n\n"
            f"Sistemas:\n{projs_text}"
        )

    if cmd == "/tela_on":
        ok, msg = control_screen("on", "manual_telegram")
        return "[OK] Tela acesa!" if ok else f"[ERRO] {msg}"

    if cmd == "/tela_off":
        ok, msg = control_screen("off", "manual_telegram")
        return "[OK] Tela apagada!" if ok else f"[ERRO] {msg}"

    if cmd in ("/ligar", "/desligar"):
        if not validate_project_id(arg) or arg not in projects:
            keys = "|".join(projects.keys()) or "sistema"
            return f"Use: {cmd} <{keys}>"
        action = "start" if cmd == "/ligar" else "stop"
        proj_name = projects[arg].get("name", arg)
        verb = "Ligando" if action == "start" else "Parando"
        send_telegram_msg(f"[AGUARDE] {verb} {proj_name}...")
        ok, msg = control_project(arg, action)
        if not ok:
            return f"[ERRO] {msg}"
        return "" if action == "start" else f"[PARADO] {proj_name} parado!"

    return "Comando não reconhecido. Envie /ajuda"
