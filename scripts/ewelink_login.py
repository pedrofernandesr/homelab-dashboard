#!/usr/bin/env python3
"""Interactive CoolKit/eWeLink v2 OAuth 2.0 login script storing only tokens in ewelink.json."""

import getpass
import json
from pathlib import Path
import sys
import time
import urllib.error
import urllib.parse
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

OAUTH_PORTAL_URL = "https://c2ccdn.coolkit.cc/oauth/index.html"
DEFAULT_REDIRECT_URL = "http://192.168.1.107:8080/ewelink/callback"


def _exchange_code(
    region: str,
    app_id: str,
    app_secret: str,
    code: str,
    redirect_url: str,
) -> dict:
    body_str = json.dumps(
        {
            "code": code,
            "redirectUrl": redirect_url,
            "grantType": "authorization_code",
        },
        separators=(",", ":"),
    )
    headers = {
        "Content-Type": "application/json",
        "X-CK-Nonce": _nonce(),
        "X-CK-Appid": app_id,
        "Authorization": f"Sign {sign_coolkit_v2(app_secret, body_str)}",
    }
    req = urllib.request.Request(
        f"{_cloud_base_url(region)}/v2/user/oauth/token",
        data=body_str.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10.0) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _parse_code_and_region(raw_input: str, default_region: str) -> tuple[str, str]:
    text = raw_input.strip()
    if "://" in text or "code=" in text:
        parsed = urllib.parse.urlparse(text if "://" in text else f"http://local/?{text.lstrip('?')}")
        qs = urllib.parse.parse_qs(parsed.query)
        code = (qs.get("code") or [""])[0].strip()
        region = (qs.get("region") or [default_region])[0].strip().lower() or default_region
        return code, region
    return text, default_region


def main() -> int:
    existing = load_ewelink_cfg() or {}
    if not existing and EWELINK_CFG_PATH.is_file():
        try:
            existing = json.loads(EWELINK_CFG_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = {}

    print("Login CoolKit / eWeLink API v2 (OAuth 2.0 - senha nunca e enviada ao script)")
    app_id = str(existing.get("app_id") or "").strip()
    if not app_id:
        app_id = input("App ID (dev.ewelink.cc): ").strip()
    app_secret = str(existing.get("app_secret") or "").strip()
    if not app_secret:
        app_secret = getpass.getpass("App Secret (oculto): ").strip()

    default_redirect = str(existing.get("redirect_url") or DEFAULT_REDIRECT_URL).strip()
    redirect_url = input(f"Redirect URL [{default_redirect}]: ").strip() or default_redirect
    default_region = str(existing.get("region") or "us").strip().lower()

    seq = str(int(time.time() * 1000))
    nonce = _nonce()
    state = _nonce(12)
    auth_sign = sign_coolkit_v2(app_secret, f"{app_id}_{seq}")
    auth_url = f"{OAUTH_PORTAL_URL}?" + urllib.parse.urlencode(
        {
            "state": state,
            "clientId": app_id,
            "authorization": auth_sign,
            "seq": seq,
            "redirectUrl": redirect_url,
            "nonce": nonce,
            "grantType": "authorization_code",
        }
    )

    print("\n1) Abra este link no navegador, faca login na eWeLink e autorize o app:\n")
    print(auth_url)
    print(
        "\n2) Apos autorizar, o navegador vai redirecionar para uma pagina de callback "
        "(pode mostrar 404, e normal). Copie a URL completa da barra de endereco "
        "(ou apenas o valor de 'code') e cole abaixo:\n"
    )

    raw_code = input("URL de callback ou code: ").strip()
    code, region = _parse_code_and_region(raw_code, default_region)
    if not code:
        print("Codigo de autorizacao vazio ou invalido.")
        return 1

    try:
        res = _exchange_code(region, app_id, app_secret, code, redirect_url)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"Erro HTTP {exc.code} ao trocar code por token: {body}")
        return 1
    except (OSError, urllib.error.URLError, ValueError) as exc:
        print(f"Erro de rede: {exc}")
        return 1

    if res.get("error") != 0 or not isinstance(res.get("data"), dict):
        print(f"Falha ao obter tokens: {res}")
        return 1

    data = res["data"]
    at = str(data.get("accessToken") or data.get("at") or "").strip()
    rt = str(data.get("refreshToken") or data.get("rt") or "").strip()
    if not at:
        print(f"Resposta sem accessToken: {res}")
        return 1

    updated = dict(existing)
    updated["app_id"] = app_id
    updated["app_secret"] = app_secret
    updated["redirect_url"] = redirect_url
    updated["region"] = region
    updated["at"] = at
    if rt:
        updated["rt"] = rt
    updated["at_updated_at"] = int(time.time())
    save_ewelink_cfg(updated)
    print(f"\nTokens salvos em {EWELINK_CFG_PATH} (regiao={region}).")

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
