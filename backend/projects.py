"""Docker containers and managed Docker Compose projects control and logs."""

from pathlib import Path
import re
import subprocess

from backend.collectors.network import read_network
from backend.config import load_projects, load_telegram_cfg

PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def validate_project_id(pid: str) -> bool:
    """Ensure project identifier contains only safe slug characters."""
    return bool(isinstance(pid, str) and PROJECT_ID_RE.match(pid))


def _resolve_project(pid: str) -> tuple[dict | None, Path | None]:
    """Validate pid against projects.json and verify target directory exists."""
    if not validate_project_id(pid):
        return None, None
    projects = load_projects()
    meta = projects.get(pid)
    if not isinstance(meta, dict):
        return None, None
    raw_dir = meta.get("dir")
    if not isinstance(raw_dir, str) or not raw_dir.strip():
        return None, None
    try:
        proj_dir = Path(raw_dir).resolve()
        if not proj_dir.is_dir():
            return meta, None
        return meta, proj_dir
    except OSError:
        return meta, None


def read_docker_containers() -> list[dict]:
    """Return Docker containers if Docker CLI is installed and accessible."""
    containers: list[dict] = []
    try:
        res = subprocess.run(
            ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.State}}\t{{.Status}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
        )
        if res.returncode != 0 or not res.stdout:
            return containers
        for line in res.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) == 4:
                containers.append(
                    {
                        "name": parts[0],
                        "image": parts[1],
                        "state": parts[2],
                        "status": parts[3],
                    }
                )
    except (OSError, subprocess.SubprocessError):
        pass
    return containers


def read_projects() -> list[dict]:
    """Return status summary of managed Docker Compose projects."""
    result: list[dict] = []
    projects = load_projects()
    for pid, meta in projects.items():
        if not isinstance(meta, dict):
            continue
        running = 0
        total = 0
        raw_dir = meta.get("dir")
        proj_dir = Path(raw_dir) if isinstance(raw_dir, str) and raw_dir else None
        if proj_dir is not None and proj_dir.is_dir():
            try:
                res = subprocess.run(
                    ["docker", "compose", "ps", "-a", "--format", "{{.State}}"],
                    cwd=str(proj_dir),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=3,
                )
                if res.returncode == 0 and res.stdout:
                    states = [s.strip() for s in res.stdout.splitlines() if s.strip()]
                    total = len(states)
                    running = sum(1 for s in states if s == "running")
            except (OSError, subprocess.SubprocessError):
                pass
        if running > 0 and running == total:
            status = "running"
        elif running > 0:
            status = "partial"
        else:
            status = "stopped"
        result.append(
            {
                "id": str(pid),
                "name": str(meta.get("name", pid)),
                "port": meta.get("port"),
                "status": status,
                "running": running,
                "total": total,
            }
        )
    return result


def control_project(pid: str, action: str) -> tuple[bool, str]:
    """Start or stop a managed Docker Compose project without shell invocation."""
    if action not in ("start", "stop"):
        return False, "Ação inválida"
    if not validate_project_id(pid):
        return False, "Identificador de projeto inválido"
    meta, proj_dir = _resolve_project(pid)
    if not meta or proj_dir is None:
        return False, "Projeto não encontrado"

    cmd = (
        ["docker", "compose", "up", "-d", "--no-build"]
        if action == "start"
        else ["docker", "compose", "stop"]
    )
    try:
        res = subprocess.run(
            cmd,
            cwd=str(proj_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        if res.returncode != 0:
            return False, (res.stderr or res.stdout or "Erro ao executar docker compose").strip()

        if action == "start":
            cfg = load_telegram_cfg()
            if cfg.get("enabled") and cfg.get("bot_token") and cfg.get("chat_id"):
                from backend.telegram_bot import send_telegram_msg

                pub = meta.get("public_url")
                net = read_network()
                local_ip = (net.get("local_ips") or ["localhost"])[0]
                lines = [f"[OK] {meta.get('name', pid)} ligado!"]
                if pub:
                    lines.append(f"Link público: {pub}")
                lines.append(f"Rede local: http://{local_ip}:{meta.get('port')}")
                send_telegram_msg("\n".join(lines))
        return True, "OK"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def read_project_logs(pid: str) -> tuple[bool, str]:
    """Return recent logs from a managed Docker Compose project."""
    if not validate_project_id(pid):
        return False, "Identificador de projeto inválido"
    meta, proj_dir = _resolve_project(pid)
    if meta is None:
        return False, "Projeto não encontrado"
    if proj_dir is None:
        return True, "(diretório do projeto indisponível neste ambiente)"
    try:
        res = subprocess.run(
            ["docker", "compose", "logs", "--tail", "80", "--no-color"],
            cwd=str(proj_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        output = (res.stdout or "") + (res.stderr or "")
        return True, output.strip() or "(sem logs disponíveis)"
    except FileNotFoundError:
        return True, "(cliente Docker indisponível neste ambiente)"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
