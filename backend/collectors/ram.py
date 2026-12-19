"""RAM and Swap memory collector from /proc/meminfo."""


def read_memory() -> dict:
    """Parse RAM and Swap usage from /proc/meminfo with safe fallback values."""
    try:
        info: dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as handle:
            for line in handle:
                if ":" not in line:
                    continue
                key, val = line.split(":", 1)
                parts = val.strip().split()
                if parts:
                    info[key.strip()] = int(parts[0]) * 1024

        if not info:
            raise OSError("Empty /proc/meminfo")

        mem_total = info.get("MemTotal", 0)
        mem_avail = info.get("MemAvailable", 0)
        mem_used = max(0, mem_total - mem_avail)
        swap_total = info.get("SwapTotal", 0)
        swap_free = info.get("SwapFree", 0)
        swap_used = max(0, swap_total - swap_free)
        return {
            "ram_total": mem_total,
            "ram_used": mem_used,
            "ram_percent": round((mem_used / mem_total) * 100, 1) if mem_total else 0,
            "swap_total": swap_total,
            "swap_used": swap_used,
            "swap_percent": round((swap_used / swap_total) * 100, 1) if swap_total else 0,
        }
    except (OSError, ValueError):
        return {
            "ram_total": None,
            "ram_used": None,
            "ram_percent": None,
            "swap_total": None,
            "swap_used": None,
            "swap_percent": None,
        }
