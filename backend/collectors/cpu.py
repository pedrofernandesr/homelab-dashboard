"""CPU, frequency, kernel, uptime, and load average collectors."""

from pathlib import Path
import glob
import os
import socket


def read_int(path: Path) -> int | None:
    """Safely read an integer from a sysfs or procfs file."""
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def sample_cpu() -> tuple[int, int] | None:
    """Sample aggregate CPU idle and total jiffies from /proc/stat."""
    try:
        with open("/proc/stat", "r", encoding="utf-8") as handle:
            parts = handle.readline().split()[1:]
        if len(parts) < 4:
            return None
        vals = [int(x) for x in parts]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        return idle, sum(vals)
    except (OSError, ValueError, IndexError):
        return None


def compute_cpu_percent(
    s1: tuple[int, int] | None,
    s2: tuple[int, int] | None,
) -> float | None:
    """Compute CPU utilization percentage between two /proc/stat samples."""
    if s1 is None or s2 is None:
        return None
    idle1, total1 = s1
    idle2, total2 = s2
    diff_total = total2 - total1
    if diff_total <= 0:
        return 0.0
    pct = (1.0 - (idle2 - idle1) / diff_total) * 100.0
    return round(max(0.0, min(100.0, pct)), 1)


def read_cpu_freqs() -> list[float]:
    """Read current CPU frequency per core in GHz."""
    freqs: list[float] = []
    try:
        paths = sorted(glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq"))
        for raw_path in paths:
            khz = read_int(Path(raw_path))
            if khz:
                freqs.append(round(khz / 1_000_000.0, 2))
    except OSError:
        pass
    return freqs


def read_hostname() -> str:
    """Return system hostname safely."""
    try:
        return socket.gethostname()
    except OSError:
        return "homelab"


def read_kernel() -> str | None:
    """Return Linux kernel release string or None when unavailable."""
    try:
        if hasattr(os, "uname"):
            return os.uname().release
    except OSError:
        pass
    return None


def read_uptime() -> int | None:
    """Return system uptime in seconds from /proc/uptime or None when unavailable."""
    try:
        with open("/proc/uptime", "r", encoding="utf-8") as handle:
            return int(float(handle.read().split()[0]))
    except (OSError, ValueError, IndexError):
        return None


def read_load_avg() -> list[float]:
    """Return 1, 5, and 15 minute load averages or empty list when unsupported."""
    try:
        if hasattr(os, "getloadavg"):
            return [round(x, 2) for x in os.getloadavg()]
    except OSError:
        pass
    return []
