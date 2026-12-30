"""Check Setu AA consent status using encrypted local storage."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional, Union

import requests
from dotenv import load_dotenv

from backend.storage.encryption import read_encrypted_json, redact_identifier, write_encrypted_json

BASE_URL = "https://fiu-sandbox.setu.co"
INPUT_FILE = "runtime/sessions/consent_response.json.enc"
OUTPUT_FILE = "runtime/sessions/consent_status.json.enc"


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


def check_consent_status(
    consent_id: Optional[str] = None,
    *,
    token: Optional[str] = None,
    product_id: Optional[str] = None,
    input_path: Union[str, Path] = INPUT_FILE,
    output_path: Optional[Union[str, Path]] = OUTPUT_FILE,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Check consent status and optionally store the encrypted response."""
    load_dotenv()
    resolved_consent_id = consent_id
    if not resolved_consent_id:
        consent_data = read_encrypted_json(input_path)
        resolved_consent_id = consent_data["id"]

    headers = _build_headers(token=token, product_id=product_id)
    response = requests.get(
        f"{BASE_URL}/v2/consents/{resolved_consent_id}",
        headers=headers,
        timeout=timeout,
    )
    if response.status_code != 200:
        raise RuntimeError(f"Consent status check failed with HTTP {response.status_code}.")

    result: Dict[str, Any] = response.json()
    if output_path is not None:
        write_encrypted_json(output_path, result)
    return result


def check_consent() -> int:
    print("\nCONSENT STATUS CHECK\n")
    try:
        result = check_consent_status()
    except Exception as exc:
        print(f"[FAIL] {exc}")
        return 1

    status = result.get("status")
    print(
        f"[OK] Consent ref={redact_identifier(result.get('id'))} "
        f"| status={status} | saved encrypted to {OUTPUT_FILE}"
    )
    if status == "ACTIVE":
        print("[SUCCESS] Consent approved! Ready for data flow.")
    elif status == "PENDING":
        print("[WAIT] Customer approval is still pending.")
    elif status == "REJECTED":
        print("[INFO] Customer rejected the consent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(check_consent())
