"""Create a Setu AA consent request and store the response encrypted at rest."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Union

import requests
from dotenv import load_dotenv

from backend.storage.encryption import redact_identifier, write_encrypted_json

BASE_URL = "https://fiu-sandbox.setu.co"
OUTPUT_FILE = "runtime/sessions/consent_response.json.enc"
DEFAULT_AA_HANDLE = "@dashboard-aa-preprod"


def _normalize_vua(raw_vua: str) -> str:
    """Ensure the VUA includes an AA handle (defaults to @dashboard-aa-preprod)."""
    cleaned = raw_vua.strip()
    if not cleaned:
        return ""
    if "@" in cleaned:
        return cleaned
    handle = (os.getenv("SETU_AA_HANDLE") or DEFAULT_AA_HANDLE).strip()
    if handle and not handle.startswith("@"):
        handle = f"@{handle}"
    return f"{cleaned}{handle}"


def _default_data_range() -> tuple[str, str]:
    now = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    start = now - timedelta(days=90)
    return (
        start.strftime("%Y-%m-%dT00:00:00Z"),
        now.strftime("%Y-%m-%dT00:00:00Z"),
    )


def _build_headers(token: Optional[str] = None, product_id: Optional[str] = None) -> Dict[str, str]:
    load_dotenv()
    resolved_token = token or os.getenv("SETU_ACCESS_TOKEN")
    resolved_product_id = product_id or os.getenv("SETU_PRODUCT_INSTANCE_ID")
    if not resolved_token or not resolved_product_id:
        raise ValueError("Missing access token or SETU_PRODUCT_INSTANCE_ID.")
    return {
        "Authorization": f"Bearer {resolved_token}",
        "Content-Type": "application/json",
        "x-product-instance-id": resolved_product_id,
    }


def create_consent(
    vua: Optional[str] = None,
    *,
    data_from: Optional[str] = None,
    data_to: Optional[str] = None,
    consent_duration_unit: str = "MONTH",
    consent_duration_value: str = "1",
    data_life_unit: str = "DAY",
    data_life_value: str = "1",
    token: Optional[str] = None,
    product_id: Optional[str] = None,
    output_path: Optional[Union[str, Path]] = OUTPUT_FILE,
    preserve_vua: bool = False,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Create a Setu AA consent request and optionally store the encrypted response."""
    load_dotenv()
    raw_vua = (vua or os.getenv("SETU_VUA") or "").strip()
    resolved_vua = raw_vua if preserve_vua else _normalize_vua(raw_vua)
    if not resolved_vua:
        raise ValueError("Missing VUA. Pass --vua or set SETU_VUA in .env.")

    default_from, default_to = _default_data_range()
    resolved_from = data_from or os.getenv("SETU_DATA_FROM") or default_from
    resolved_to = data_to or os.getenv("SETU_DATA_TO") or default_to

    headers = _build_headers(token=token, product_id=product_id)
    payload = {
        "consentDuration": {
            "unit": consent_duration_unit,
            "value": str(consent_duration_value),
        },
        "vua": resolved_vua,
        "dataRange": {
            "from": resolved_from,
            "to": resolved_to,
        },
        "context": [],
        "dataLife": {
            "unit": data_life_unit,
            "value": str(data_life_value),
        },
    }

    response = requests.post(
        f"{BASE_URL}/v2/consents",
        headers=headers,
        json=payload,
        timeout=timeout,
    )
    if response.status_code == 401:
        raise RuntimeError(
            "Consent creation failed with HTTP 401 (unauthorized — access token may be expired or invalid)."
        )
    if response.status_code not in (200, 201):
        raise RuntimeError(f"Consent creation failed with HTTP {response.status_code}.")

    result: Dict[str, Any] = response.json()
    if output_path is not None:
        write_encrypted_json(output_path, result)
    return result


def main() -> int:
    try:
        result = create_consent()
    except Exception as exc:
        print(f"[FAIL] {exc}")
        return 1

    print(
        f"[SUCCESS] Consent created | ref={redact_identifier(result.get('id'))} "
        f"| status={result.get('status')} | saved encrypted to {OUTPUT_FILE}"
    )
    if result.get("url"):
        print("Consent URL:", result["url"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
