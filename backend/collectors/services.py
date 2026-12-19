"""Systemd service status collector."""

import subprocess

WATCHED_SERVICES = ("ssh", "tailscaled", "docker")


def read_services() -> list[dict]:
    """Check systemd active status of watched system services."""
    services: list[dict] = []
    for svc in WATCHED_SERVICES:
        status = "not-installed"
        try:
            res = subprocess.run(
                ["systemctl", "is-active", svc],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
            )
            val = res.stdout.strip()
            if val in ("active", "activating", "inactive", "failed"):
                status = val
        except (OSError, subprocess.SubprocessError):
            pass
        services.append({"name": svc, "status": status})
    return services
