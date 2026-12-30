"""Generate a Setu client-credentials access token without exposing secrets in logs."""

from __future__ import annotations

import os
from typing import Optional

import requests
from dotenv import load_dotenv

LOGIN_URL = "https://orgservice-prod.setu.co/v1/users/login"


def request_access_token(
    client_id: Optional[str] = None,
    client_secret: Optional[str] = None,
    *,
    timeout: int = 30,
) -> str:
    """Request a Setu access token and return it in memory (never prints or writes it)."""
    load_dotenv()
    resolved_id = client_id or os.getenv("SETU_CLIENT_ID")
    resolved_secret = client_secret or os.getenv("SETU_CLIENT_SECRET")

    if not resolved_id or not resolved_secret:
        raise ValueError("Missing SETU_CLIENT_ID or SETU_CLIENT_SECRET in environment.")

    headers = {
        "client": "bridge",
        "Content-Type": "application/json",
    }
    payload = {
        "clientID": resolved_id,
        "grant_type": "client_credentials",
        "secret": resolved_secret,
    }

    response = requests.post(LOGIN_URL, headers=headers, json=payload, timeout=timeout)
    if response.status_code != 200:
        raise RuntimeError(f"Token request failed with HTTP {response.status_code}.")

    data = response.json()
    token = data.get("access_token")
    if not token:
        raise RuntimeError("Token response did not contain access_token.")
    return token


def main() -> int:
    try:
        request_access_token()
    except (ValueError, RuntimeError, requests.RequestException) as exc:
        print(f"[FAIL] {exc}")
        return 1

    print("[SUCCESS] Access token generated successfully.")
    print("[INFO] Token value is intentionally not printed. Use python -m backend.pipeline to pass it in memory.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
