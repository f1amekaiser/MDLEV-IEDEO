"""Issue only policy predicates. The verifier trusts a separately provisioned public key."""
import base64
import json
import time
from pathlib import Path
from uuid import uuid4
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from backend.storage.encryption import read_encrypted_json, write_encrypted_json

ATTESTATION_FILE = Path("runtime/credentials/signed_attestation.json")
PRIVATE = Path("runtime/keys/.issuer.enc")
PUBLIC = Path("runtime/keys/issuer.pub")


def provision():
    if PRIVATE.exists() or PUBLIC.exists():
        raise RuntimeError("Issuer already provisioned. Refusing to replace keys.")
    key = Ed25519PrivateKey.generate()
    write_encrypted_json(PRIVATE, base64.b64encode(key.private_bytes_raw()).decode())
    PUBLIC.parent.mkdir(parents=True, exist_ok=True)
    PUBLIC.write_bytes(key.public_key().public_bytes_raw())


def canonical_bytes(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def create_signed_attestation(result, *, application=None, source="local", output_path=None):
    if result["analysis_status"] not in ("completed", "partial"):
        raise ValueError("Analysis failed. No credential issued.")
    claims = {}
    for name, rule in result["rule_details"].items():
        if rule["status"] == "disabled":
            continue
        passed = rule["passed"]
        # Browser JSON serialization turns 25000.0 into 25000. Sign the wire representation.
        threshold = rule["threshold"]
        if isinstance(threshold, float) and threshold.is_integer():
            threshold = int(threshold)
        claims[name] = dict(operator=rule["operator"], threshold=threshold,
                            result="INSUFFICIENT_DATA" if passed is None else "PASS" if passed else "FAIL")
    if not claims:
        raise ValueError("No enabled rules")
    now = int(time.time())
    body = dict(issuer="MDLEV sandbox", application=application or uuid4().hex, source=source,
                issued=now, expires=now + 86400, policy=result["lender_profile"]["profile_name"],
                claims=claims)
    from crypto_zk import live
    values = {"minimum_balance": result["metrics"].get("lowest_account_balance"),
              "minimum_income": result["metrics"].get("average_monthly_income")}
    predicate = next((k for k in values if k in claims and values[k] is not None), None)
    if predicate:
        expected = "PASS" if values[predicate] >= claims[predicate]["threshold"] else "FAIL"
        if expected != claims[predicate]["result"]:
            raise ValueError("Inconsistent threshold result")
    else:
        expected = "INSUFFICIENT_DATA"
    body["threshold_demo"] = dict(mode="signed_only", predicate=predicate,
                                  result=expected)
    if predicate and live.KEY.exists() and isinstance(claims[predicate]["threshold"], int):
        proof = live.generate(body, predicate, values[predicate])
        body["threshold_demo"].update(mode="groth16", **proof)
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(read_encrypted_json(PRIVATE)))
    att = dict(body, signature_b64=base64.b64encode(key.sign(canonical_bytes(body))).decode())
    if not verify_signed_attestation(att):
        raise RuntimeError("Issuer key mismatch")
    if output_path:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text(json.dumps(att, indent=2), encoding="utf8")
    return att


def verify_signed_attestation(att, application=None):
    try:
        body = dict(att)
        signature = base64.b64decode(body.pop("signature_b64"), validate=True)
        Ed25519PublicKey.from_public_bytes(PUBLIC.read_bytes()).verify(signature, canonical_bytes(body))
        return (body["issuer"] == "MDLEV sandbox" and body["issued"] <= time.time() < body["expires"]
                and (application is None or body["application"] == application))
    except (InvalidSignature, ValueError, KeyError, TypeError, OSError):
        return False


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    provision()
    print("Issuer initialized. Keep .issuer.enc private and pin issuer.pub on the verifier.")
