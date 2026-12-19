"""Top memory-consuming OS processes collector."""

import subprocess


def read_top_processes() -> list[dict]:
    """Return top 8 processes sorted by memory usage via ps."""
    procs: list[dict] = []
    try:
        res = subprocess.run(
            ["ps", "-eo", "pid,comm,%cpu,%mem", "--sort=-%mem"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
        )
        if res.returncode != 0 or not res.stdout:
            return procs
        for line in res.stdout.splitlines()[1:9]:
            parts = line.split(None, 3)
            if len(parts) == 4:
                procs.append(
                    {
                        "pid": parts[0],
                        "name": parts[1],
                        "cpu": float(parts[2]),
                        "mem": float(parts[3]),
                    }
                )
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return procs
