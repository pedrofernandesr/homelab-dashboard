"""Configuration paths and JSON settings loaders."""

from pathlib import Path
import json
import os
import tempfile
import threading

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
DB_PATH = BASE_DIR / "metrics.db"
TELEGRAM_CFG_PATH = BASE_DIR / "telegram.json"
PROJECTS_CFG_PATH = BASE_DIR / "projects.json"
PORT = int(os.environ.get("HOMELAB_PORT", "8080"))
HOST = os.environ.get("HOMELAB_HOST", "0.0.0.0")
SYSLOG_HOST = os.environ.get("SYSLOG_HOST", "0.0.0.0")
SYSLOG_PORT = int(os.environ.get("SYSLOG_PORT", "5140"))

_projects_lock = threading.Lock()
_projects_cache: dict = {}
_projects_mtime: float | None = None


def load_projects() -> dict:
    """Load managed projects dictionary from projects.json, refreshing if file mtime changes."""
    global _projects_cache, _projects_mtime
    with _projects_lock:
        try:
            st = PROJECTS_CFG_PATH.stat()
            if _projects_mtime == st.st_mtime:
                return dict(_projects_cache)
            raw = json.loads(PROJECTS_CFG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                _projects_cache = raw
                _projects_mtime = st.st_mtime
                return dict(_projects_cache)
        except (OSError, json.JSONDecodeError):
            _projects_cache = {}
            _projects_mtime = None
        return {}


def save_projects(projects: dict) -> None:
    """Atomically persist managed projects dictionary to projects.json."""
    global _projects_cache, _projects_mtime
    content = json.dumps(projects, ensure_ascii=False, indent=2) + "\n"
    with _projects_lock:
        PROJECTS_CFG_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(PROJECTS_CFG_PATH.parent),
                prefix=".projects_",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp.write(content)
                tmp.flush()
                os.fsync(tmp.fileno())
                tmp_path = Path(tmp.name)
            os.replace(str(tmp_path), str(PROJECTS_CFG_PATH))
            tmp_path = None
            _projects_cache = dict(projects)
            try:
                _projects_mtime = PROJECTS_CFG_PATH.stat().st_mtime
            except OSError:
                _projects_mtime = None
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass


def load_telegram_cfg() -> dict:
    """Load Telegram alert settings from telegram.json."""
    try:
        data = json.loads(TELEGRAM_CFG_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {
                "bot_token": str(data.get("bot_token", "")),
                "chat_id": str(data.get("chat_id", "")),
                "enabled": bool(data.get("enabled", False)),
            }
    except (OSError, json.JSONDecodeError):
        pass
    return {"bot_token": "", "chat_id": "", "enabled": False}


def save_telegram_cfg(bot_secret: str, chat_id: str, enabled: bool) -> None:
    """Persist Telegram alert settings to telegram.json."""
    payload = {
        "bot_token": bot_secret.strip(),
        "chat_id": chat_id.strip(),
        "enabled": bool(enabled),
    }
    TELEGRAM_CFG_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
