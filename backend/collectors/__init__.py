"""Aggregated collector helpers with per-sensor fault isolation."""

from typing import Any, Callable
import time

from backend.collectors.cpu import (
    compute_cpu_cores_percent,
    compute_cpu_percent,
    read_cpu_freqs,
    read_hostname,
    read_kernel,
    read_load_avg,
    read_uptime,
    sample_cpu,
)
from backend.collectors.disk import (
    compute_disk_io_rate,
    read_disks,
    read_smart_health,
    sample_disk_io,
)
from backend.collectors.network import (
    compute_net_io_rate,
    read_network,
    read_wifi_signal,
    sample_net_io,
)
from backend.collectors.processes import read_top_processes
from backend.collectors.ram import read_memory
from backend.collectors.rapl import (
    RAPL_DOMAINS,
    build_power_summary,
    compute_rapl_watts,
    sample_rapl_energy,
)
from backend.collectors.services import read_services
from backend.collectors.temp import read_thermals
from backend.collectors.ewelink import read_ewelink_plug


def safe_call(fn: Callable[[], Any], default: Any) -> Any:
    """Execute a collector callable and return default if any exception occurs."""
    try:
        return fn()
    except Exception:
        return default


def read_live_rates() -> dict:
    """Measure CPU %, RAPL power domains, Wi-Fi throughput, and disk I/O over 200ms."""
    cpu1 = safe_call(sample_cpu, None)
    e1 = safe_call(sample_rapl_energy, {k: None for k in RAPL_DOMAINS})
    dio1 = safe_call(sample_disk_io, (None, None))
    nio1 = safe_call(sample_net_io, (None, None))
    t1 = time.monotonic()

    has_any_counter = (
        cpu1 is not None
        or any(v is not None for v in e1.values())
        or any(v is not None for v in dio1)
        or any(v is not None for v in nio1)
    )
    if has_any_counter:
        time.sleep(0.2)

    cpu2 = safe_call(sample_cpu, None)
    e2 = safe_call(sample_rapl_energy, {k: None for k in RAPL_DOMAINS})
    dio2 = safe_call(sample_disk_io, (None, None))
    nio2 = safe_call(sample_net_io, (None, None))
    t2 = time.monotonic()
    dt = max(t2 - t1, 0.01)

    return {
        "cpu_percent": safe_call(lambda: compute_cpu_percent(cpu1, cpu2), None),
        "cpu_cores": safe_call(lambda: compute_cpu_cores_percent(cpu1, cpu2), []),
        "rapl": safe_call(
            lambda: compute_rapl_watts(e1, e2, dt),
            {k: None for k in RAPL_DOMAINS},
        ),
        "disk_io": safe_call(
            lambda: compute_disk_io_rate(dio1, dio2, dt),
            {"read_bps": None, "write_bps": None},
        ),
        "net_io": safe_call(
            lambda: compute_net_io_rate(nio1, nio2, dt),
            {"rx_bps": None, "tx_bps": None},
        ),
    }


__all__ = [
    "build_power_summary",
    "read_cpu_freqs",
    "read_disks",
    "read_hostname",
    "read_kernel",
    "read_live_rates",
    "read_load_avg",
    "read_memory",
    "read_network",
    "read_services",
    "read_smart_health",
    "read_thermals",
    "read_top_processes",
    "read_uptime",
    "read_wifi_signal",
    "safe_call",
]
