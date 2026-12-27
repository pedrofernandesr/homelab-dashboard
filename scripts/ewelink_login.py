#!/usr/bin/env python3
"""Interactive CoolKit/eWeLink v2 login script that stores only OAuth tokens in ewelink.json."""

import getpass
import json
from pathlib import Path
import sys
import urllib.error
import urllib.request

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.collectors.ewelink import (  # noqa: E402
    EWELINK_CFG_PATH,
    _cloud_base_url,
    _nonce,
    _read_cloud_plug,
    load_ewelink_cfg,
    save_ewelink_cfg,
    sign_coolkit_v2,
)


def _post_login(region: str, app_id: str, app_secret: str, body: dict) -> dict:
    body_str = json.dumps(body, separators=(",", ":"))
    headers = {
        "Content-Type": "application/json",
        "X-CK-Nonce": _nonce(),
        "X-CK-Appid": app_id,
        "Authorization": f"Sign {sign_coolkit_v2(app_secret, body_str)}",
    }
    req = urllib.request.Request(
        f"{_cloud_base_url(region)}/v2/user/login",
        data=body_str.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10.0) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def main() -> int:
    existing = load_ewelink_cfg() or {}
    if not existing and EWELINK_CFG_PATH.is_file():
        try:
            existing = json.loads(EWELINK_CFG_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = {}

    print("Login CoolKit / eWeLink API v2 (tokens salvos em ewelink.json; senha nunca e salva)")
    app_id = str(existing.get("app_id") or "").strip()
    if not app_id:
        app_id = input("App ID (dev.ewelink.cc): ").strip()
    app_secret = str(existing.get("app_secret") or "").strip()
    if not app_secret:
        app_secret = getpass.getpass("App Secret (oculto): ").strip()

    account = input("E-mail (ou telefone com +55...): ").strip()
    country = input("Codigo do pais [+55]: ").strip() or "+55"
    password = getpass.getpass("Senha eWeLink (oculta): ")
    region = str(existing.get("region") or "us").strip().lower()

    payload = {
        "password": password,
        "countryCode": country,
    }
    if "@" in account:
        payload["email"] = account
    else:
        payload["phoneNumber"] = account

    try:
        res = _post_login(region, app_id, app_secret, payload)
        if res.get("error") == 10004 and isinstance(res.get("data"), dict) and res["data"].get("region"):
            region = str(res["data"]["region"]).strip().lower()
            print(f"Redirecionando para regiao '{region}'...")
            res = _post_login(region, app_id, app_secret, payload)
    except (OSError, urllib.error.URLError, ValueError) as exc:
        print(f"Erro de rede: {exc}")
        return 1

    if res.get("error") != 0 or not isinstance(res.get("data"), dict):
        print(f"Falha no login: {res}")
        return 1

    data = res["data"]
    at = str(data.get("at", "")).strip()
    rt = str(data.get("rt", "")).strip()
    if not at:
        print("Resposta sem access token.")
        return 1

    updated = dict(existing)
    updated["app_id"] = app_id
    updated["app_secret"] = app_secret
    updated["region"] = region
    updated["at"] = at
    if rt:
        updated["rt"] = rt
    save_ewelink_cfg(updated)
    print(f"Tokens salvos em {EWELINK_CFG_PATH} (regiao={region}).")

    live = _read_cloud_plug(updated)
    if live:
        print(
            f"Leitura ao vivo OK: {live['power_w']} W | {live['voltage_v']} V | "
            f"{live['current_a']} A | switch={live['switch']}"
        )
    else:
        print("Login OK, mas nao foi possivel ler a tomada agora (verifique device_id).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
