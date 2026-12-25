"""Isolated Cebraspe systemd user monitor reader and controller."""

from pathlib import Path
import json
import os
import subprocess

CEBRASPE_SERVICE = "cebraspe-monitor.service"
CEBRASPE_HEARTBEAT_PATH = Path("/home/pedro/cebraspe-heartbeat.json")

CEBRASPE_MONITORS: tuple[dict, ...] = (
    {
        "id": "pm_ma_26",
        "name": "PM MA 26",
        "state_path": Path("/home/pedro/cebraspe-pmma26-state.json"),
        "default_url": "https://www.cebraspe.org.br/concursos/pm_ma_26",
    },
    {
        "id": "cbm_ma_26",
        "name": "CBM MA 26",
        "state_path": Path("/home/pedro/cebraspe-cbmma26-state.json"),
        "default_url": "https://www.cebraspe.org.br/concursos/cbm_ma_26",
    },
    {
        "id": "doema",
        "name": "DOEMA (Diário Oficial MA)",
        "state_path": Path("/home/pedro/doema-state.json"),
        "default_url": "https://diariooficial.ma.gov.br/index.php?page=busca&termo=Cebraspe",
    },
)

_COUNT_KEYS = (
    "items",
    "seen",
    "arquivos",
    "documents",
    "links",
    "entries",
    "known",
    "hashes",
)


def _user_systemd_env() -> dict[str, str]:
    """Build environment allowing systemctl --user to reach the user D-Bus session."""
    env = dict(os.environ)
    if hasattr(os, "getuid"):
        runtime_dir = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        env["XDG_RUNTIME_DIR"] = runtime_dir
        if not env.get("DBUS_SESSION_BUS_ADDRESS"):
            bus_path = Path(runtime_dir) / "bus"
            if bus_path.exists():
                env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus_path}"
    return env


def _read_cebraspe_service_status() -> str:
    """Return active, inactive, or unavailable for cebraspe-monitor.service."""
    try:
        res = subprocess.run(
            ["systemctl", "--user", "is-active", CEBRASPE_SERVICE],
            env=_user_systemd_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
        )
        val = (res.stdout or "").strip()
        if val == "active":
            return "active"
        if val in ("inactive", "failed", "deactivating", "activating"):
            return "inactive"
        return "unavailable"
    except (OSError, subprocess.SubprocessError):
        return "unavailable"


def _read_state_meta(path: Path, default_url: str) -> tuple[int | None, str]:
    """Read item count and official URL from a Cebraspe state JSON file."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None, default_url

    url = default_url
    if isinstance(raw, dict):
        raw_url = raw.get("url")
        if isinstance(raw_url, str) and raw_url.startswith(("http://", "https://")):
            url = raw_url

    if isinstance(raw, list):
        return len(raw), url

    if isinstance(raw, dict):
        for key in _COUNT_KEYS:
            val = raw.get(key)
            if isinstance(val, (list, dict)):
                return len(val), url
        return len(raw), url

    return None, url


def _read_heartbeat() -> dict[str, int]:
    """Read last successful check timestamps from Cebraspe heartbeat JSON."""
    try:
        raw = json.loads(CEBRASPE_HEARTBEAT_PATH.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        return {str(k): int(v) for k, v in raw.items() if isinstance(v, (int, float))}
    except (OSError, json.JSONDecodeError, UnicodeDecodeError, ValueError, TypeError):
        return {}


def read_monitors() -> list[dict]:
    """Return isolated status snapshots for configured Cebraspe monitors."""
    try:
        service_status = _read_cebraspe_service_status()
        is_active = service_status == "active"
        hb = _read_heartbeat()
        fallback_ts = hb.get("ts")
        result: list[dict] = []
        for item in CEBRASPE_MONITORS:
            try:
                items_count, url = _read_state_meta(
                    item["state_path"],
                    item["default_url"],
                )
            except Exception:
                items_count, url = None, item["default_url"]
            last_ts = hb.get(item["id"], fallback_ts)
            result.append(
                {
                    "id": item["id"],
                    "name": item["name"],
                    "url": url,
                    "items_count": items_count,
                    "active": is_active,
                    "status": service_status,
                    "service": CEBRASPE_SERVICE,
                    "last_check_ts": last_ts,
                }
            )
        return result
    except Exception:
        return []


def control_cebraspe_monitor(action: str) -> tuple[bool, str]:
    """Start or stop cebraspe-monitor.service via systemctl --user without shell."""
    if action not in ("start", "stop"):
        return False, "Ação inválida"
    try:
        res = subprocess.run(
            ["systemctl", "--user", action, CEBRASPE_SERVICE],
            env=_user_systemd_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "Falha ao controlar cebraspe-monitor.service").strip()
            return False, err
        msg = "Monitor Cebraspe ativado" if action == "start" else "Monitor Cebraspe desativado"
        return True, msg
    except FileNotFoundError:
        return False, "systemctl indisponível neste ambiente"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
