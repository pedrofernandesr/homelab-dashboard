"""Network addresses, Tailscale IP, Wi-Fi link quality, and interface throughput."""

from pathlib import Path
import subprocess


def sample_net_io() -> tuple[int | None, int | None]:
    """Read cumulative rx/tx bytes for interface wlp3s0."""
    try:
        base = Path("/sys/class/net/wlp3s0/statistics")
        rx = int((base / "rx_bytes").read_text(encoding="utf-8").strip())
        tx = int((base / "tx_bytes").read_text(encoding="utf-8").strip())
        return rx, tx
    except (OSError, ValueError):
        return None, None


def compute_net_io_rate(
    s1: tuple[int | None, int | None],
    s2: tuple[int | None, int | None],
    dt: float,
) -> dict[str, int | None]:
    """Compute rx and tx bytes per second from two interface byte samples."""
    rx1, tx1 = s1
    rx2, tx2 = s2
    safe_dt = max(dt, 0.01)
    if rx1 is None or rx2 is None:
        rx_bps: int | None = None
    else:
        rx_bps = round((rx2 - rx1) / safe_dt) if rx2 >= rx1 else 0

    if tx1 is None or tx2 is None:
        tx_bps: int | None = None
    else:
        tx_bps = round((tx2 - tx1) / safe_dt) if tx2 >= tx1 else 0

    return {"rx_bps": rx_bps, "tx_bps": tx_bps}


def read_wifi_signal() -> dict | None:
    """Read Wi-Fi link quality and signal strength in dBm from /proc/net/wireless."""
    try:
        lines = Path("/proc/net/wireless").read_text(encoding="utf-8").splitlines()
        for line in lines[2:]:
            if "wlp3s0" in line:
                parts = line.split()
                quality = int(float(parts[2].rstrip(".")))
                level = int(float(parts[3].rstrip(".")))
                return {
                    "interface": "wlp3s0",
                    "quality": quality,
                    "quality_max": 70,
                    "signal_dbm": level,
                }
    except (OSError, IndexError, ValueError):
        pass
    return None


def read_network() -> dict:
    """Read local IPv4 addresses and Tailscale IPv4 if available."""
    ips: list[str] = []
    try:
        res = subprocess.run(
            ["hostname", "-I"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
        )
        if res.returncode == 0 and res.stdout.strip():
            ips = [ip for ip in res.stdout.strip().split() if ":" not in ip]
    except (OSError, subprocess.SubprocessError):
        pass

    tailscale_ip: str | None = None
    try:
        res_ts = subprocess.run(
            ["tailscale", "ip", "-4"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
        )
        if res_ts.returncode == 0 and res_ts.stdout.strip():
            tailscale_ip = res_ts.stdout.strip().splitlines()[0]
    except (OSError, subprocess.SubprocessError):
        pass

    return {"local_ips": ips, "tailscale_ip": tailscale_ip}
