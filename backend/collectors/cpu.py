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


def _parse_stat_fields(parts: list[str]) -> tuple[int, int] | None:
    if len(parts) < 4:
        return None
    vals = [int(x) for x in parts]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return idle, sum(vals)


def sample_cpu() -> tuple[tuple[int, int], list[tuple[int, int]]] | None:
    """Sample aggregate and per-core CPU idle and total jiffies from /proc/stat."""
    try:
        agg: tuple[int, int] | None = None
        cores: list[tuple[int, int]] = []
        with open("/proc/stat", "r", encoding="utf-8") as handle:
            for line in handle:
                tokens = line.split()
                if not tokens:
                    continue
                tag = tokens[0]
                if tag == "cpu":
                    agg = _parse_stat_fields(tokens[1:])
                elif tag.startswith("cpu") and tag[3:].isdigit():
                    parsed = _parse_stat_fields(tokens[1:])
                    if parsed is not None:
                        cores.append(parsed)
                elif agg is not None:
                    break
        if agg is None:
            return None
        return agg, cores
    except (OSError, ValueError, IndexError):
        return None


def _calc_pct(s1: tuple[int, int], s2: tuple[int, int]) -> float:
    idle1, total1 = s1
    idle2, total2 = s2
    diff_total = total2 - total1
    if diff_total <= 0:
        return 0.0
    pct = (1.0 - (idle2 - idle1) / diff_total) * 100.0
    return round(max(0.0, min(100.0, pct)), 1)


def compute_cpu_percent(
    s1: tuple[tuple[int, int], list[tuple[int, int]]] | None,
    s2: tuple[tuple[int, int], list[tuple[int, int]]] | None,
) -> float | None:
    """Compute aggregate CPU utilization percentage between two /proc/stat samples."""
    if s1 is None or s2 is None:
        return None
    return _calc_pct(s1[0], s2[0])


def compute_cpu_cores_percent(
    s1: tuple[tuple[int, int], list[tuple[int, int]]] | None,
    s2: tuple[tuple[int, int], list[tuple[int, int]]] | None,
) -> list[float]:
    """Compute per-core CPU utilization percentages between two /proc/stat samples."""
    if s1 is None or s2 is None:
        return []
    c1, c2 = s1[1], s2[1]
    if not c1 or len(c1) != len(c2):
        return []
    return [_calc_pct(a, b) for a, b in zip(c1, c2)]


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
