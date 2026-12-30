"""Setu FIU and local replay CLI. Only signed claims leave the issuer."""
from __future__ import annotations

import argparse
from uuid import uuid4
from redis.exceptions import RedisError
from requests.exceptions import RequestException
from backend.storage.repository import audit, cache
from backend.storage.encryption import read_encrypted_json
from backend.eligibility.lender_rules import load_lender_rules
from backend.eligibility.transaction_processor import parse_rebit_xml_to_payload
import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from dotenv import load_dotenv

from backend.setu.consent_status import check_consent_status
from crypto_zk.attestation import (
    ATTESTATION_FILE as DEFAULT_ATTESTATION_FILE,
)
from backend.setu.financial_fetch import (
    CONSENT_RESPONSE_FILE,
    CONSENT_STATUS_FILE,
    DATA_FILE,
    SESSION_FILE,
    create_fi_session,
    fetch_fi_session_data,
    retrieval_status,
    linked_refs,
)
from backend.eligibility.financial_analyzer import (
    DEFAULT_OUTPUT_FILE,
    build_zk_handoff_payload,
)
from backend.setu.authentication import request_access_token
from backend.eligibility.lender_rules import ILLUSTRATIVE_PRESETS
from backend.storage.minimization import (
    DEFAULT_AUDIT_LOG_FILE,
)
from backend.storage.encryption import (
    EncryptionKeyError,
    generate_key,
    get_encryption_key,
    redact_identifier,
    write_encrypted_json,
)
from backend.setu.availability import (
    OUTPUT_FILE as AVAILABILITY_FILE,
    check_account_availability,
    extract_available_vuas,
)
from backend.setu.consent import create_consent

from backend.workflow import (evaluate, TERMINAL_CONSENT_FAILURES,
                              TERMINAL_SESSION_SUCCESS, TERMINAL_SESSION_FAILURES)


def finish(payload, rules, app, source, output, audit_path, attest, target, handoff=False):
    result = evaluate(payload, rules, app, source, audit_path, attest=attest, target=target)
    if handoff:
        result["zk_handoff"] = build_zk_handoff_payload(result)
    write_encrypted_json(output, result)
    print(f"[DONE] {app} | analysis={result['analysis_status']} | encrypted report={output}")
    return result


def poll_until_active_consent(
    consent_id: str,
    *,
    token: str,
    product_id: str,
    record=lambda event: None,
    status_output_path: Union[str, Path] = CONSENT_STATUS_FILE,
    poll_interval: float = 5.0,
    timeout_seconds: float = 300.0,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
) -> Dict[str, Any]:
    """Poll Setu consent status until ACTIVE, terminal failure, or timeout."""
    deadline = clock_fn() + timeout_seconds
    attempt = 0
    while True:
        attempt += 1
        status_resp = check_consent_status(
            consent_id=consent_id,
            token=token,
            product_id=product_id,
            output_path=status_output_path,
        )
        status = str(status_resp.get("status") or "").upper()
        print(f"[CONSENT] Attempt {attempt} | ref={redact_identifier(consent_id)} | status={status}")

        if status == "ACTIVE":
            record("consent_approved")
            return status_resp
        if status in TERMINAL_CONSENT_FAILURES:
            record("consent_" + status.lower())
            raise RuntimeError(f"Consent ended in terminal state: {status}")
        if clock_fn() >= deadline:
            record("consent_timeout")
            raise TimeoutError(f"Timed out waiting for consent approval after {timeout_seconds:.0f}s.")
        sleep_fn(poll_interval)


def poll_until_session_complete(
    session_id: str,
    *,
    token: str,
    product_id: str,
    expected_refs: Optional[set[str]] = None,
    poll_interval: float = 15.0,
    timeout_seconds: float = 300.0,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
) -> Dict[str, Any]:
    """Poll Setu FI session until COMPLETED/PARTIAL, terminal failure, or timeout."""
    deadline = clock_fn() + timeout_seconds
    attempt = 0
    while True:
        attempt += 1
        session_resp = fetch_fi_session_data(
            session_id=session_id,
            token=token,
            product_id=product_id,
        )
        status = retrieval_status(session_resp, expected_refs)
        print(f"[SESSION] Attempt {attempt} | ref={redact_identifier(session_id)} "
              f"| provider={session_resp.get('status')} | retrieval={status}")

        if status in TERMINAL_SESSION_SUCCESS:
            return session_resp
        if status in TERMINAL_SESSION_FAILURES:
            raise RuntimeError(f"FI session ended in terminal state: {status}")
        remaining = deadline - clock_fn()
        if remaining <= 0:
            raise TimeoutError(
                f"FI data still unavailable after {timeout_seconds:.0f}s (last status {status}). "
                "Resume the saved session with python -m backend.setu.financial_fetch option 2. If it persists, "
                "check Setu AA/FIP availability."
            )
        sleep_fn(min(poll_interval, remaining))


def _select_vua_from_options(
    options: List[Dict[str, str]],
    *,
    input_fn: Callable[[str], str] = input,
) -> str:
    if not options:
        raise RuntimeError("No active VUA options found for this mobile number.")
    print("\n[AVAILABILITY] Available VUA options:")
    for idx, opt in enumerate(options, start=1):
        print(f"  {idx}. {opt['aa']}")

    while True:
        choice = input_fn(f"Select VUA option (1-{len(options)}): ").strip()
        if choice.isdigit():
            idx = int(choice)
            if 1 <= idx <= len(options):
                selected = options[idx - 1]
                print(f"[AVAILABILITY] Selected AA: {selected['aa']}")
                return selected["vua"]
        print(f"[WARN] Please enter a number between 1 and {len(options)}.")


def run_full_pipeline(
    *,
    vua: Optional[str] = None,
    mobile: Optional[str] = None,
    check_availability: bool = False,
    data_from: Optional[str] = None,
    data_to: Optional[str] = None,
    rules: Optional[str] = None,
    output_path: Union[str, Path] = DEFAULT_OUTPUT_FILE + ".enc",
    audit_log_path: Optional[Union[str, Path]] = DEFAULT_AUDIT_LOG_FILE,
    encrypt_output: bool = False,
    emit_handoff: bool = False,
    attest: bool = True,
    attestation_path: Optional[Union[str, Path]] = DEFAULT_ATTESTATION_FILE,
    verify_zk: bool = False,
    keep_raw: bool = False,
    poll_interval: float = 5.0,
    session_poll_interval: float = 15.0,
    consent_timeout: float = 300.0,
    session_timeout: float = 300.0,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
    input_fn: Callable[[str], str] = input,
) -> Dict[str, Any]:
    """Execute the full Setu AA -> encrypted storage -> suitability analysis flow."""
    load_dotenv()
    # Fail closed immediately if encryption key is absent or invalid.
    get_encryption_key()
    if verify_zk:
        raise ValueError("Only threshold simulation is supported.")
    rules = load_lender_rules(rules)
    cache().ping()
    app = uuid4().hex
    def record(event):
        audit(app, event, audit_log_path)
    record("application_started")

    product_id = os.getenv("SETU_PRODUCT_INSTANCE_ID", "").strip()
    if not product_id:
        raise ValueError("Missing SETU_PRODUCT_INSTANCE_ID in environment.")

    client_id = os.getenv("SETU_CLIENT_ID", "").strip()
    client_secret = os.getenv("SETU_CLIENT_SECRET", "").strip()
    env_token = os.getenv("SETU_ACCESS_TOKEN", "").strip()

    if client_id and client_secret:
        token = request_access_token(client_id=client_id, client_secret=client_secret)
        print("[TOKEN] Fresh access token obtained (kept in memory only).")
    elif env_token:
        token = env_token
        print("[TOKEN] Using SETU_ACCESS_TOKEN from environment (in memory).")
    else:
        raise ValueError(
            "Missing Setu auth credentials. Set SETU_CLIENT_ID and SETU_CLIENT_SECRET "
            "(recommended) or a valid SETU_ACCESS_TOKEN in .env."
        )

    selected_vua = (vua or os.getenv("SETU_VUA") or "").strip()
    preserve_vua = False
    should_check_availability = check_availability or bool(mobile) or not selected_vua

    if should_check_availability:
        resolved_mobile = (mobile or os.getenv("CUSTOMER_MOBILE") or "").strip()
        if not resolved_mobile:
            resolved_mobile = input_fn("Enter mobile number to fetch available VUAs: ").strip()
        if not resolved_mobile:
            raise ValueError("Mobile number is required to fetch available VUAs.")
        availability_resp = check_account_availability(
            resolved_mobile,
            token=token,
            product_id=product_id,
            output_path=AVAILABILITY_FILE,
        )
        print(f"[AVAILABILITY] Encrypted response saved to {AVAILABILITY_FILE}")
        options = extract_available_vuas(availability_resp)
        if not selected_vua:
            selected_vua = _select_vua_from_options(options, input_fn=input_fn)
            preserve_vua = True
        elif any(opt["vua"] == selected_vua for opt in options):
            preserve_vua = True
        else:
            raise ValueError("VUA is not active for this mobile. Select an available AA.")

    consent_resp = create_consent(
        vua=selected_vua,
        data_from=data_from,
        data_to=data_to,
        token=token,
        product_id=product_id,
        output_path=CONSENT_RESPONSE_FILE,
        preserve_vua=preserve_vua,
    )
    consent_id = consent_resp.get("id")
    if not consent_id:
        raise RuntimeError("Consent creation response did not include an id.")

    print(f"[CONSENT] Created | ref={redact_identifier(consent_id)} | saved encrypted to {CONSENT_RESPONSE_FILE}")
    if consent_resp.get("url"):
        print(f"[ACTION REQUIRED] Complete approval in browser: {consent_resp['url']}")

    audit(app, "consent_requested", audit_log_path, consent_ref=redact_identifier(consent_id))
    active_consent = poll_until_active_consent(
        consent_id,
        record=record,
        token=token,
        product_id=product_id,
        status_output_path=CONSENT_STATUS_FILE,
        poll_interval=poll_interval,
        timeout_seconds=consent_timeout,
        sleep_fn=sleep_fn,
        clock_fn=clock_fn,
    )

    detail = consent_resp.get("detail") if isinstance(consent_resp.get("detail"), dict) else {}
    data_range = detail.get("dataRange") if isinstance(detail.get("dataRange"), dict) else None
    if not data_range:
        raise RuntimeError("Consent response did not contain detail.dataRange.")

    session_resp = create_fi_session(
        consent_id=consent_id,
        data_range=data_range,
        token=token,
        product_id=product_id,
        output_path=SESSION_FILE,
    )
    session_id = session_resp.get("id")
    if not session_id:
        raise RuntimeError("FI session response did not include an id.")
    print(f"[SESSION] Created | ref={redact_identifier(session_id)} | saved encrypted to {SESSION_FILE}")

    record("session_created")
    financial_payload = poll_until_session_complete(
        session_id,
        expected_refs=linked_refs(active_consent),
        token=token,
        product_id=product_id,
        poll_interval=session_poll_interval,
        timeout_seconds=session_timeout,
        sleep_fn=sleep_fn,
        clock_fn=clock_fn,
    )

    if financial_payload.get("consentId", consent_id) != consent_id:
        raise RuntimeError("Session consent mismatch")
    record("financial_data_fetched")
    return finish(financial_payload, rules, app, "Setu sandbox", output_path, audit_log_path,
                  attest, attestation_path, emit_handoff)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Automated secure Setu AA -> Encrypted Storage -> Suitability Analysis pipeline."
    )
    parser.add_argument(
        "--generate-key",
        action="store_true",
        help="Print a new base64-encoded 256-bit DATA_ENCRYPTION_KEY and exit.",
    )
    parser.add_argument(
        "--from-file",
        default=None,
        help="Skip live Setu calls and run secure analysis directly on a local JSON or .enc file.",
    )
    parser.add_argument("--vua", default=None, help="Customer VUA (defaults to SETU_VUA env var).")
    parser.add_argument("--mobile", default=None, help="Customer mobile number for --check-availability.")
    parser.add_argument(
        "--check-availability",
        action="store_true",
        help="Check account availability before creating consent.",
    )
    parser.add_argument("--data-from", default=None, help="ISO-8601 UTC start timestamp for consent data range.")
    parser.add_argument("--data-to", default=None, help="ISO-8601 UTC end timestamp for consent data range.")
    parser.add_argument("--rules", default=None, help="Path to custom lender rules JSON file.")
    parser.add_argument(
        "--profile",
        default=None,
        choices=sorted(ILLUSTRATIVE_PRESETS.keys()),
        help="Illustrative lender rule preset (ignored if --rules is provided).",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT_FILE + ".enc",
        help=f"Output file path (default: {DEFAULT_OUTPUT_FILE}.enc).",
    )
    parser.add_argument(
        "--audit-log",
        default=DEFAULT_AUDIT_LOG_FILE,
        help=f"Zero-PII DPDP audit log path (default: {DEFAULT_AUDIT_LOG_FILE}).",
    )
    parser.add_argument(
        "--encrypt-output",
        action="store_true",
        help="Compatibility flag. Internal reports are always encrypted.",
    )
    parser.add_argument(
        "--emit-handoff",
        action="store_true",
        help="Include read-only zk_handoff contract in output.",
    )
    parser.add_argument(
        "--no-attest",
        action="store_true",
        help="Skip generating/verifying the Ed25519 signed attestation (crypto_zk).",
    )
    parser.add_argument(
        "--attestation-output",
        default=str(DEFAULT_ATTESTATION_FILE),
        help=f"Path to save the Ed25519 signed attestation (default: {DEFAULT_ATTESTATION_FILE}).",
    )
    parser.add_argument(
        "--verify-zk",
        action="store_true",
        help="Use POST /verify/zk (runs snarkjs groth16 verify on static demo artifacts when available).",
    )
    parser.add_argument(
        "--keep-raw",
        action="store_true",
        help="Deprecated. Redis always expires and local files are always preserved.",
    )
    parser.add_argument("--poll-interval", type=float, default=5.0, help="Seconds between consent status polls.")
    parser.add_argument(
        "--session-poll-interval",
        type=float,
        default=15.0,
        help="Seconds to wait before and between FI session polls (avoids Setu retry limit).",
    )
    parser.add_argument("--consent-timeout", type=float, default=300.0, help="Max seconds to wait for consent.")
    parser.add_argument("--session-timeout", type=float, default=300.0, help="Max seconds to wait for FI session.")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.generate_key:
        print(generate_key())
        return 0

    rules_source = args.rules if args.rules else args.profile

    try:
        load_dotenv()
        if args.verify_zk:
            raise ValueError("This MVP supports signed threshold simulation only.")
        if args.keep_raw:
            print("Local inputs preserved. Live raw cache always cleared after analysis.")
        if args.from_file:
            path = Path(args.from_file)
            if path.resolve() in (Path(args.output).resolve(), Path(args.attestation_output).resolve()):
                raise ValueError("Output would overwrite the input.")
            if path.suffix == ".enc":
                payload = read_encrypted_json(path)
            else:
                text = path.read_text(encoding="utf-8-sig")
                payload = parse_rebit_xml_to_payload(text) if text.lstrip().startswith("<") else json.loads(text)
            app = uuid4().hex
            audit(app, "local_replay", args.audit_log)
            result = finish(payload, load_lender_rules(rules_source), app, "Local replay",
                            args.output, args.audit_log, not args.no_attest,
                            args.attestation_output, args.emit_handoff)
            return 0 if result["analysis_status"] in ("partial", "completed") else 1

        result = run_full_pipeline(
            vua=args.vua,
            mobile=args.mobile,
            check_availability=args.check_availability,
            data_from=args.data_from,
            data_to=args.data_to,
            rules=rules_source,
            output_path=args.output,
            audit_log_path=args.audit_log,
            encrypt_output=args.encrypt_output,
            emit_handoff=args.emit_handoff,
            attest=not args.no_attest,
            attestation_path=args.attestation_output,
            verify_zk=args.verify_zk,
            keep_raw=args.keep_raw,
            poll_interval=args.poll_interval,
            session_poll_interval=args.session_poll_interval,
            consent_timeout=args.consent_timeout,
            session_timeout=args.session_timeout,
        )
        return 0 if result.get("analysis_status") in {"completed", "partial"} else 1
    except (RedisError, RequestException) as exc:
        print("[FAIL] Redis or Setu connection error:", type(exc).__name__)
        return 1
    except (OSError, EncryptionKeyError, ValueError, TimeoutError, RuntimeError) as exc:
        print(f"[FAIL] {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
