"""Thermal zones temperature collector."""

from pathlib import Path
import glob


def read_thermals() -> list[dict]:
    """Read available thermal zone temperatures in Celsius."""
    sensors: list[dict] = []
    try:
        zones = sorted(glob.glob("/sys/class/thermal/thermal_zone*"))
    except OSError:
        return sensors

    for zone in zones:
        try:
            name = Path(zone, "type").read_text(encoding="utf-8").strip()
            raw_temp = Path(zone, "temp").read_text(encoding="utf-8").strip()
            temp_c = round(int(raw_temp) / 1000.0, 1)
            sensors.append({"name": name, "temp_c": temp_c})
        except (OSError, ValueError):
            continue
    return sensors
