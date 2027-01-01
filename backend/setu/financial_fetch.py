"""Create and poll Setu FI data-fetch sessions using AES-256-GCM encrypted storage."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional, Union

import requests
from dotenv import load_dotenv

from backend.storage.encryption import read_encrypted_json, redact_identifier, write_encrypted_json

BASE_URL = "https://fiu-sandbox.setu.co"

CONSENT_RESPONSE_FILE = "runtime/sessions/consent_response.json.enc"
CONSENT_STATUS_FILE = "runtime/sessions/consent_status.json.enc"
SESSION_FILE = "runtime/sessions/session_response.json.enc"
DATA_FILE = "runtime/legacy/financial_data.json.enc"


def _build_headers(token: Optional[str] = None, product_id: Optional[str] = None) -> Dict[str, str]:
    load_dotenv()
    resolved_product_id = product_id or os.getenv("SETU_PRODUCT_INSTANCE_ID")
    resolved_token = token
    if not resolved_token:
        client_id = os.getenv("SETU_CLIENT_ID", "").strip()
        client_secret = os.getenv("SETU_CLIENT_SECRET", "").strip()
        if client_id and client_secret:
            from backend.setu.authentication import request_access_token
            resolved_token = request_access_token(client_id=client_id, client_secret=client_secret)
        else:
            resolved_token = os.getenv("SETU_ACCESS_TOKEN")
    if not resolved_token or not resolved_product_id:
        raise ValueError("Missing access token (or client credentials) or SETU_PRODUCT_INSTANCE_ID.")
    return {
        "Authorization": f"Bearer {resolved_token}",
        "Content-Type": "application/json",
        "x-product-instance-id": resolved_product_id,
    }


def create_fi_session(
    consent_id: Optional[str] = None,
    data_range: Optional[Dict[str, str]] = None,
    *,
    token: Optional[str] = None,
    product_id: Optional[str] = None,
    consent_response_path: Union[str, Path] = CONSENT_RESPONSE_FILE,
    consent_status_path: Union[str, Path] = CONSENT_STATUS_FILE,
    output_path: Optional[Union[str, Path]] = SESSION_FILE,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Initiate an FI data-fetch session for an ACTIVE consent."""
    load_dotenv()
    if not consent_id or not data_range:
        original_consent = read_encrypted_json(consent_response_path)
        current_consent = read_encrypted_json(consent_status_path)
        if original_consent.get("id") != current_consent.get("id") or (
            consent_id and consent_id != current_consent.get("id")
        ):
            raise ValueError("Saved consent files do not match. Refresh the consent status.")
        consent_status = current_consent.get("status")
        if consent_status != "ACTIVE":
            raise ValueError(f"Consent is not ACTIVE (current status: {consent_status}).")
        consent_id = consent_id or current_consent["id"]
        data_range = data_range or original_consent["detail"]["dataRange"]

    fmt = os.getenv("SETU_DATA_FORMAT", "json").strip().lower()
    if fmt not in {"json", "xml"}:
        raise ValueError("SETU_DATA_FORMAT must be json or xml")
    payload = {
        "consentId": consent_id,
        "dataRange": {
            "from": data_range["from"],
            "to": data_range["to"],
        },
        "format": fmt,
    }

    headers = _build_headers(token=token, product_id=product_id)
    response = requests.post(
        f"{BASE_URL}/v2/sessions",
        headers=headers,
        json=payload,
        timeout=timeout,
    )
    if response.status_code != 201:
        if response.status_code == 503:
            try:
                error = response.json()
            except ValueError:
                error = {}
            if isinstance(error, dict) and error.get("errorCode") == "InteropUnavailable":
                raise RuntimeError(
                    "Setu InteropUnavailable (503). The aggregator cannot connect to this "
                    "provider. Retry later or approve a new consent via another available AA."
                )
        raise RuntimeError(f"FI session creation failed with HTTP {response.status_code}.")

    result: Dict[str, Any] = response.json()
    if output_path is not None:
        write_encrypted_json(output_path, {k: v for k, v in result.items() if k != "fips"})
    return result


def retrieval_status(result: Dict[str, Any], expected_refs: Optional[set[str]] = None) -> str:
    """Keep the provider response intact while recognizing delivered sandbox JSON."""
    status = str(result.get("status") or "").strip().upper()
    fips = result.get("fips")
    if status != "PENDING" or not isinstance(fips, list) or not fips:
        return status
    delivered = set()
    for fip in fips:
        accounts = fip.get("accounts") if isinstance(fip, dict) else None
        if not isinstance(accounts, list) or not accounts:
            return status
        for entry in accounts:
            if not isinstance(entry, dict) or entry.get("FIstatus") != "READY":
                return status
            delivered.add(entry.get("linkRefNumber"))
            data = entry.get("data")
            account = data.get("account") if isinstance(data, dict) else None
            if not isinstance(account, dict) or not any(
                isinstance(account.get(field), dict) and account[field]
                for field in ("transactions", "summary")
            ):
                return status
    if expected_refs and delivered != expected_refs:
        return status
    return "COMPLETED"


def linked_refs(consent: Dict[str, Any]) -> set[str]:
    return {a["linkRefNumber"] for a in consent.get("accountsLinked") or []
            if isinstance(a, dict) and a.get("linkRefNumber")}


def fetch_fi_session_data(
    session_id: Optional[str] = None,
    *,
    token: Optional[str] = None,
    product_id: Optional[str] = None,
    session_path: Union[str, Path] = SESSION_FILE,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Return the FI response in memory. The pipeline manages encrypted caching."""
    load_dotenv()
    if not session_id:
        session = read_encrypted_json(session_path)
        session_id = session["id"]

    headers = _build_headers(token=token, product_id=product_id)
    response = requests.get(
        f"{BASE_URL}/v2/sessions/{session_id}",
        headers=headers,
        timeout=timeout,
    )
    if response.status_code != 200:
        err_code = ""
        try:
            err_body = response.json()
            if isinstance(err_body, dict) and err_body.get("errorCode"):
                # Setu sandbox also reports a pending session as HTTP 400.
                if (response.status_code == 400 and err_body["errorCode"] == "InvalidRequest"
                        and str(err_body.get("errorMsg")).strip().upper().endswith(
                            "FI DATA SESSION STATUS: PENDING")):
                    return {"id": session_id, "status": "PENDING"}
                err_code = f" ({err_body['errorCode']})"
        except ValueError:
            pass
        raise RuntimeError(f"FI session poll failed with HTTP {response.status_code}{err_code}.")

    result: Dict[str, Any] = response.json()
    # Normalize XML account strings before the READY check and the shared analyzer.
    for fip in result.get("fips") or []:
        for entry in fip.get("accounts") or []:
            raw = entry.get("data")
            if isinstance(raw, str) and raw.lstrip().startswith("<"):
                from backend.eligibility.transaction_processor import parse_rebit_xml_to_payload
                from xml.etree.ElementTree import ParseError
                try:
                    accounts = parse_rebit_xml_to_payload(raw)["accounts"]
                except ParseError as exc:
                    raise ValueError("Malformed XML financial data") from exc
                if len(accounts) != 1:
                    raise ValueError("Expected one account per Setu XML envelope")
                entry["data"] = {"account": accounts[0]}
    if result.get("id", session_id) != session_id:
        raise RuntimeError("Setu returned a different session")
    return result


def create_session() -> int:
    print("\n========== CREATE FI DATA FETCH ==========")
    try:
        result = create_fi_session()
    except Exception as exc:
        print("[FAIL]", type(exc).__name__ if isinstance(exc, requests.RequestException) else str(exc))
        return 1

    print(
        f"[SUCCESS] FI session created | ref={redact_identifier(result.get('id'))} "
        f"| saved encrypted to {SESSION_FILE}"
    )
    return 0


def fetch_data() -> int:
    print("\n========== FETCH FINANCIAL DATA ==========")
    try:
        from backend.pipeline import poll_until_session_complete, finish
        from backend.storage.repository import DB, audit
        from uuid import uuid4
        headers = _build_headers()
        session = read_encrypted_json(SESSION_FILE)
        consent = read_encrypted_json(CONSENT_STATUS_FILE)
        if session.get("consentId") != consent.get("id"):
            raise ValueError("Saved session belongs to a different consent.")
        from backend.setu.consent_status import check_consent_status
        app = uuid4().hex
        consent = check_consent_status(session["consentId"], token=headers["Authorization"].split(" ", 1)[1])
        if consent.get("status") != "ACTIVE":
            audit(app, "consent_inactive", DB)
            raise ValueError("Saved consent is no longer active.")
        audit(app, "consent_revalidated", DB, consent_ref=redact_identifier(consent["id"]))
        result = poll_until_session_complete(
            session["id"], token=headers["Authorization"].split(" ", 1)[1],
            product_id=headers["x-product-instance-id"],
            expected_refs=linked_refs(consent),
        )
        if result.get("consentId") != consent["id"]:
            raise ValueError("Setu consent mismatch.")
        audit(app, "session_resumed", DB)
        finish(result, None, app, "Setu sandbox", "runtime/reports/eligibility_analysis.json.enc",
               DB, True, "runtime/credentials/signed_attestation.json")
    except Exception as exc:
        print("[FAIL]", type(exc).__name__ if isinstance(exc, requests.RequestException) else str(exc))
        return 1

    print(f"[SUCCESS] Retrieval={retrieval_status(result)} | temporary cache cleared")
    return 0


if __name__ == "__main__":
    print("\n========== SETU FI DATA FETCH V2 ==========")
    print("1. Create FI Data Fetch")
    print("2. Check Session Status / Retrieve Data")
    choice = input("\nSelect option: ").strip()
    if choice == "1":
        raise SystemExit(create_session())
    if choice == "2":
        raise SystemExit(fetch_data())
    print("Invalid option")
    raise SystemExit(1)
