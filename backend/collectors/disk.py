"""Block storage partitions, disk I/O throughput, and S.M.A.R.T. health collectors."""

from pathlib import Path
import json
import shutil
import subprocess


def sample_disk_io() -> tuple[int | None, int | None]:
    """Read cumulative read and write bytes from /sys/block/sda/stat."""
    try:
        parts = Path("/sys/block/sda/stat").read_text(encoding="utf-8").split()
        return int(parts[2]) * 512, int(parts[6]) * 512
    except (OSError, IndexError, ValueError):
        return None, None


def compute_disk_io_rate(
    s1: tuple[int | None, int | None],
    s2: tuple[int | None, int | None],
    dt: float,
) -> dict[str, int | None]:
    """Compute read and write bytes per second from two block stat samples."""
    dr1, dw1 = s1
    dr2, dw2 = s2
    safe_dt = max(dt, 0.01)
    if dr1 is None or dr2 is None:
        read_bps: int | None = None
    else:
        read_bps = round((dr2 - dr1) / safe_dt) if dr2 >= dr1 else 0

    if dw1 is None or dw2 is None:
        write_bps: int | None = None
    else:
        write_bps = round((dw2 - dw1) / safe_dt) if dw2 >= dw1 else 0

    return {"read_bps": read_bps, "write_bps": write_bps}


def read_disks() -> list[dict]:
    """Read partitions via lsblk and filesystem usage for mounted volumes."""
    disks: list[dict] = []
    try:
        res = subprocess.run(
            ["lsblk", "-J", "-b", "-o", "NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return disks
        data = json.loads(res.stdout)
        for dev in data.get("blockdevices", []):
            for child in dev.get("children", []) or [dev]:
                mp = child.get("mountpoint")
                entry = {
                    "name": child.get("name"),
                    "label": child.get("label") or "",
                    "fstype": child.get("fstype") or "",
                    "size": int(child.get("size") or 0),
                    "mountpoint": mp,
                    "used": None,
                    "free": None,
                    "percent": None,
                }
                if mp:
                    try:
                        usage = shutil.disk_usage(mp)
                        entry["used"] = usage.used
                        entry["free"] = usage.free
                        entry["percent"] = (
                            round((usage.used / usage.total) * 100, 1) if usage.total else 0
                        )
                    except OSError:
                        pass
                disks.append(entry)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError):
        pass
    return disks


def read_smart_health() -> dict | None:
    """Read S.M.A.R.T. health of /dev/sda if smartctl is permitted."""
    try:
        res = subprocess.run(
            ["sudo", "-n", "/usr/sbin/smartctl", "-j", "-H", "-A", "/dev/sda"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=4,
        )
        if not res.stdout.strip():
            return None
        data = json.loads(res.stdout)
        passed = data.get("smart_status", {}).get("passed")
        temp = data.get("temperature", {}).get("current")
        poh = data.get("power_on_time", {}).get("hours")
        return {"passed": passed, "temp_c": temp, "power_on_hours": poh}
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None
