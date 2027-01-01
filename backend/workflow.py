"""Shared Setu lifecycle states, encrypted processing and policy-bound issuance."""
from backend.storage.repository import process, audit
from crypto_zk.attestation import create_signed_attestation

TERMINAL_CONSENT_FAILURES = {"REJECTED", "EXPIRED", "REVOKED", "PAUSED"}
TERMINAL_SESSION_SUCCESS = {"COMPLETED", "PARTIAL"}
TERMINAL_SESSION_FAILURES = {"FAILED", "EXPIRED", "REJECTED", "TIMEOUT", "CANCELLED"}


def evaluate(payload, rules, app, source, db, *, attest=True, target=None):
    result = process(payload, rules, app, db)
    if attest and result["analysis_status"] in ("completed", "partial"):
        credential = create_signed_attestation(result, application=app, source=source, output_path=target)
        result["attestation"] = credential
        result["attestation_verified"] = True
        audit(app, "attestation_issued", db, fields=list(credential["claims"]))
    from backend.storage.minimization import STRIPPED_RAW_FIELDS
    audit(app, "output_minimized", db, fields_shared=[], fields_prepared=list(result.get("attestation", {}).get("claims", {})), fields_stripped=STRIPPED_RAW_FIELDS)
    return result
