"""Display DPMS state, backlight brightness control, and screen transition tracking."""

from pathlib import Path
import os
import subprocess
import threading
import time

from backend.collectors.cpu import read_int
from backend.db import insert_screen_event

BACKLIGHT_DIR = Path("/sys/class/backlight/intel_backlight")

_screen_lock = threading.Lock()
_last_screen_state: str | None = None
_last_manual_ts: float = 0.0


def read_screen_state() -> str:
    """Return 'on', 'off', or 'unknown' via xset q on DISPLAY=:0."""
    try:
        env = {**os.environ, "DISPLAY": ":0"}
        res = subprocess.run(
            ["xset", "q"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
        )
        if res.returncode != 0:
            return "unknown"
        out = res.stdout
        if "Monitor is On" in out:
            return "on"
        if (
            "Monitor is Off" in out
            or "Monitor is Standby" in out
            or "Monitor is Suspend" in out
        ):
            return "off"
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def log_screen_event(state: str, source: str) -> None:
    """Record a screen on/off transition in memory state and SQLite."""
    global _last_screen_state, _last_manual_ts
    with _screen_lock:
        _last_screen_state = state
        if source != "auto":
            _last_manual_ts = time.monotonic()
        insert_screen_event(state, source)


def check_and_log_auto_transition(cur_state: str) -> None:
    """Detect automatic DPMS transitions outside the 6-second manual window."""
    if cur_state not in ("on", "off"):
        return
    with _screen_lock:
        prev = _last_screen_state
        recent_manual = (time.monotonic() - _last_manual_ts) < 6.0
    if prev is None:
        log_screen_event(cur_state, "auto")
    elif cur_state != prev and not recent_manual:
        log_screen_event(cur_state, "auto")


def control_screen(action: str, source: str = "manual_panel") -> tuple[bool, str]:
    """Turn the laptop display on or off via xset and log the event."""
    if action not in ("on", "off"):
        return False, "Ação inválida"
    cmd = ["xset", "dpms", "force", action]
    try:
        env = {**os.environ, "DISPLAY": ":0"}
        res = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
        )
        if res.returncode != 0:
            return False, (res.stderr or "Falha ao controlar tela").strip()
        log_screen_event(action, source)
        return True, "OK"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def read_backlight() -> dict:
    """Read current and maximum backlight brightness."""
    cur = read_int(BACKLIGHT_DIR / "brightness")
    mx = read_int(BACKLIGHT_DIR / "max_brightness")
    pct = round((cur / mx) * 100) if cur is not None and mx else None
    return {"percent": pct, "raw": cur, "max": mx}


def set_backlight(pct: int) -> tuple[bool, str]:
    """Validate percentage (0..100) and update Intel backlight brightness."""
    if not isinstance(pct, int) or isinstance(pct, bool) or pct < 0 or pct > 100:
        return False, "Valor inválido (use 0 a 100)"
    mx = read_int(BACKLIGHT_DIR / "max_brightness")
    if not mx:
        return False, "Backlight não encontrado"
    val = max(0, min(mx, round((pct / 100.0) * mx)))
    try:
        (BACKLIGHT_DIR / "brightness").write_text(str(val), encoding="utf-8")
        return True, "OK"
    except OSError as exc:
        return False, f"Sem permissão para alterar brilho ({exc})"
