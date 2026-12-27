"""Automated unittest suite for eWeLink smart plug mDNS auto-wake."""

from pathlib import Path
from unittest import TestCase, mock
import json
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.collectors import ewelink  # noqa: E402


def _contains_emoji(text: str) -> list[str]:
    found = []
    for ch in text:
        cp = ord(ch)
        if 0x1F000 <= cp <= 0x1FAFF or 0x2600 <= cp <= 0x27BF or cp in (0xFE0F, 0x200D):
            found.append(f"U+{cp:04X}")
    return found


_SAMPLE_MDNS = """
+ wlp3s0 IPv4 eWeLink_1002c72f25 _ewelink._tcp local
= wlp3s0 IPv4 eWeLink_1002c72f25 _ewelink._tcp local
   hostname = [eWeLink_1002c72f25.local]
   address = [192.168.1.49]
   port = [8081]
   txt = ["data1=ZmFrZQ==" "iv=MDAwMDAwMDAwMDAwMDAwMA==" "id=1002c72f25"]
"""

_SAMPLE_PAYLOAD = {
    "switches": [{"switch": "on", "outlet": 0}],
    "power": 10.5,
    "voltage": 220.0,
    "current": 0.1,
    "dayKwh": 0.25,
}


class EwelinkAutoWakeTestCase(TestCase):
    def setUp(self) -> None:
        with ewelink._plug_lock:
            ewelink._plug_cache = None
            ewelink._plug_cache_ts = 0.0
            ewelink._plug_addr = None
            ewelink._last_wake_ts = 0.0

    def test_wakes_mdns_on_miss_and_decodes_telemetry(self) -> None:
        cfg = {
            "name": "Tomada",
            "device_id": "1002c72f25",
            "device_key": "00000000-0000-0000-0000-000000000000",
        }
        fake_openssl = subprocess.CompletedProcess(
            args=["openssl"],
            returncode=0,
            stdout=json.dumps(_SAMPLE_PAYLOAD).encode("utf-8"),
            stderr=b"",
        )
        with (
            mock.patch.object(ewelink, "load_ewelink_cfg", return_value=cfg),
            mock.patch.object(
                ewelink, "_browse_ewelink_mdns", side_effect=["", _SAMPLE_MDNS]
            ) as mock_browse,
            mock.patch.object(ewelink, "_wake_ewelink_mdns", return_value=True) as mock_wake,
            mock.patch.object(ewelink.time, "sleep") as mock_sleep,
            mock.patch.object(ewelink.subprocess, "run", return_value=fake_openssl),
        ):
            data = ewelink.read_ewelink_plug()

        self.assertIsNotNone(data)
        self.assertEqual(data["name"], "Tomada")
        self.assertEqual(data["switch"], "on")
        self.assertEqual(data["power_w"], 10.5)
        self.assertEqual(data["voltage_v"], 220.0)
        self.assertEqual(data["current_a"], 0.1)
        self.assertEqual(data["day_kwh"], 0.25)
        self.assertEqual(mock_browse.call_count, 2)
        mock_wake.assert_called_once_with(cfg)
        mock_sleep.assert_called_once_with(0.6)

    def test_wake_cooldown_prevents_repeated_requests(self) -> None:
        cfg = {
            "name": "Tomada",
            "device_id": "1002c72f25",
            "device_key": "00000000-0000-0000-0000-000000000000",
            "ip": "192.168.1.49",
            "port": 8081,
        }
        fake_resp = mock.MagicMock()
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.__exit__.return_value = False
        fake_resp.read.return_value = b'{"error":0}'

        with (
            mock.patch.object(ewelink.urllib.request, "urlopen", return_value=fake_resp) as mock_open,
            mock.patch.object(ewelink.time, "monotonic", side_effect=[100.0, 110.0, 131.0]),
        ):
            self.assertTrue(ewelink._wake_ewelink_mdns(cfg))
            self.assertFalse(ewelink._wake_ewelink_mdns(cfg))
            self.assertTrue(ewelink._wake_ewelink_mdns(cfg))

        self.assertEqual(mock_open.call_count, 2)

    def test_cloud_v2_reads_live_metrics_and_auto_refreshes(self) -> None:
        cfg = {
            "name": "Tomada",
            "device_id": "1002c72f25",
            "app_id": "demo_appid",
            "app_secret": "demo_secret",
            "region": "us",
            "at": "expired_at",
            "rt": "valid_rt",
        }
        calls = {"thing": 0, "refresh": 0}

        def fake_fetch(cur_cfg: dict) -> tuple[int, dict | None]:
            calls["thing"] += 1
            if cur_cfg.get("at") == "expired_at":
                return 401, None
            return 200, {
                "error": 0,
                "data": {
                    "thingList": [
                        {
                            "itemData": {
                                "deviceid": "1002c72f25",
                                "name": "Tomada",
                                "params": {
                                    "switch": "on",
                                    "power": "3.69",
                                    "voltage": "210.42",
                                    "current": "0.06",
                                    "dayKwh": "0.08",
                                },
                            }
                        }
                    ]
                },
            }

        def fake_refresh(cur_cfg: dict) -> dict | None:
            calls["refresh"] += 1
            updated = dict(cur_cfg)
            updated["at"] = "fresh_at"
            return updated

        with (
            mock.patch.object(ewelink, "load_ewelink_cfg", return_value=cfg),
            mock.patch.object(ewelink, "_fetch_cloud_thing", side_effect=fake_fetch),
            mock.patch.object(ewelink, "_refresh_cloud_token", side_effect=fake_refresh),
            mock.patch.object(ewelink, "_browse_ewelink_mdns") as mock_mdns,
        ):
            data = ewelink.read_ewelink_plug()

        self.assertIsNotNone(data)
        self.assertEqual(data["power_w"], 3.69)
        self.assertEqual(data["voltage_v"], 210.42)
        self.assertEqual(data["current_a"], 0.06)
        self.assertEqual(data["day_kwh"], 0.08)
        self.assertEqual(calls["refresh"], 1)
        self.assertEqual(calls["thing"], 2)
        mock_mdns.assert_not_called()

    def test_zero_emojis(self) -> None:
        targets = [
            PROJECT_ROOT / "backend" / "collectors" / "ewelink.py",
            PROJECT_ROOT / "scripts" / "ewelink_login.py",
            PROJECT_ROOT / "tests" / "test_ewelink.py",
        ]
        offenders = {}
        for path in targets:
            hits = _contains_emoji(path.read_text(encoding="utf-8"))
            if hits:
                offenders[str(path.relative_to(PROJECT_ROOT))] = hits
        self.assertEqual(offenders, {}, f"Found disallowed emojis: {offenders}")


if __name__ == "__main__":
    import unittest

    unittest.main()
