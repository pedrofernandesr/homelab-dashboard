"""Intel RAPL energy domain collector and system power estimator."""

from pathlib import Path

from backend.collectors.cpu import read_int

RAPL_DOMAINS: dict[str, Path] = {
    "package": Path("/sys/class/powercap/intel-rapl:0"),
    "core": Path("/sys/class/powercap/intel-rapl:0:0"),
    "uncore": Path("/sys/class/powercap/intel-rapl:0:1"),
    "dram": Path("/sys/class/powercap/intel-rapl:0:2"),
}


def sample_rapl_energy() -> dict[str, int | None]:
    """Read current microjoule counters for each Intel RAPL domain."""
    return {domain: read_int(path / "energy_uj") for domain, path in RAPL_DOMAINS.items()}


def compute_rapl_watts(
    e1: dict[str, int | None],
    e2: dict[str, int | None],
    dt: float,
) -> dict[str, float | None]:
    """Compute instantaneous power in Watts per RAPL domain across dt seconds."""
    rapl_watts: dict[str, float | None] = {}
    safe_dt = max(dt, 0.01)
    for domain, path in RAPL_DOMAINS.items():
        v1 = e1.get(domain)
        v2 = e2.get(domain)
        if v1 is not None and v2 is not None:
            delta = v2 - v1
            if delta < 0:
                rng = read_int(path / "max_energy_range_uj")
                if rng:
                    delta += rng
            rapl_watts[domain] = round(delta / (safe_dt * 1_000_000.0), 2) if delta >= 0 else None
        else:
            rapl_watts[domain] = None
    return rapl_watts


def build_power_summary(rapl_watts: dict[str, float | None], screen_state: str) -> dict:
    """Build power payload with CPU package watts, total estimate, and monthly BRL cost."""
    pkg_w = rapl_watts.get("package")
    est_total_watts: float | None = None
    est_month_brl: float | None = None
    if pkg_w is not None:
        est_total_watts = round(pkg_w + 4.5 + (2.5 if screen_state == "on" else 0.0), 1)
        est_month_brl = round(((est_total_watts * 24 * 30) / 1000.0) * 0.85, 2)
    return {
        "cpu_watts": pkg_w,
        "rapl": rapl_watts,
        "est_total_watts": est_total_watts,
        "est_month_brl": est_month_brl,
    }
