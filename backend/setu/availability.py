"""Check account availability on Setu AA and store the response encrypted at rest."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import requests
from dotenv import load_dotenv

from backend.storage.encryption import write_encrypted_json

BASE_URL = "https://fiu-sandbox.setu.co"
OUTPUT_FILE = "runtime/sessions/account_availability.json.enc"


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


def check_account_availability(
    mobile_number: str,
    *,
    token: Optional[str] = None,
    product_id: Optional[str] = None,
    output_path: Optional[Union[str, Path]] = OUTPUT_FILE,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Query Setu account availability and optionally persist encrypted response."""
    cleaned_mobile = mobile_number.strip()
    if not cleaned_mobile:
        raise ValueError("Mobile number is required.")

    headers = _build_headers(token=token, product_id=product_id)
    response = requests.post(
        f"{BASE_URL}/v2/account-availability",
        headers=headers,
        json={"mobileNumber": cleaned_mobile},
        timeout=timeout,
    )
    if response.status_code != 200:
        raise RuntimeError(f"Account availability check failed with HTTP {response.status_code}.")

    result: Dict[str, Any] = response.json()
    if output_path is not None:
        write_encrypted_json(output_path, result)
    return result


def extract_available_vuas(availability_response: Dict[str, Any]) -> List[Dict[str, str]]:
    """Return all active AA/VUA options reported by Setu account-availability."""
    accounts = availability_response.get("accounts")
    if not isinstance(accounts, list):
        return []
    options: List[Dict[str, str]] = []
    for entry in accounts:
        if not isinstance(entry, dict):
            continue
        if entry.get("status") is True and entry.get("vua"):
            options.append(
                {
                    "aa": str(entry.get("aa") or "unknown"),
                    "vua": str(entry["vua"]).strip(),
                }
            )
    return options


def main() -> int:
    print("\nSETU ACCOUNT AVAILABILITY CHECK\n")
    mobile = input("Enter mobile number: ").strip()
    try:
        result = check_account_availability(mobile)
    except Exception as exc:
        print(f"[FAIL] {exc}")
        return 1

    print(f"[SUCCESS] Account availability saved encrypted to {OUTPUT_FILE}")
    options = extract_available_vuas(result)
    if options:
        print("\nAvailable VUA options:")
        for idx, opt in enumerate(options, start=1):
            print(f"  {idx}. {opt['aa']}")
    else:
        print("[INFO] No active VUA options returned for this mobile number.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
