import base64
import json
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.exceptions import InvalidSignature

BASE_DIR = Path(__file__).parent
INPUT_FILE = BASE_DIR / "sample_eligibility.json"
ATTESTATION_FILE = BASE_DIR / "signed_attestation.json"


def evaluate_eligibility(data: dict) -> dict:
    """Apply sample lender rules so only derived boolean facts are disclosed."""
    return {
        "income_above_30k": data["avg_monthly_income"] >= 30000,
        "emi_ratio_under_40": data["emi_to_income_ratio"] < 40,
        "zero_bounces": data["bounce_count"] == 0,
        "min_balance_above_10k": data["min_balance"] >= 10000,
    }


def canonical_bytes(obj: dict) -> bytes:
    """Deterministic JSON encoding so signatures are always reproducible."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def main():
    # 1. Load dummy financial facts
    raw_data = json.loads(INPUT_FILE.read_text(encoding="utf-8"))
    claims = evaluate_eligibility(raw_data)

    # 2. Generate Ed25519 key pair (in production, store private key securely)
    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key()

    # 3. Sign the minimal-disclosure claims
    payload_bytes = canonical_bytes(claims)
    signature = private_key.sign(payload_bytes)

    attestation = {
        "claims": claims,
        "signature_b64": base64.b64encode(signature).decode("utf-8"),
        "public_key_b64": base64.b64encode(public_key.public_bytes_raw()).decode("utf-8"),
    }

    ATTESTATION_FILE.write_text(json.dumps(attestation, indent=2), encoding="utf-8")
    print("[OK] Signed attestation saved to signed_attestation.json")
    print("Claims shared with lender:", json.dumps(claims, indent=2))

    # 4. Verify the valid attestation (Lender side)
    try:
        public_key.verify(signature, canonical_bytes(claims))
        print("[PASS] Signature is VALID. Lender can trust the claims.")
    except InvalidSignature:
        print("[FAIL] Signature verification failed!")

    # 5. Tamper test: alter one claim and confirm verification rejects it
    tampered_claims = dict(claims, zero_bounces=False)
    try:
        public_key.verify(signature, canonical_bytes(tampered_claims))
        print("[FAIL] Tampered data was wrongly accepted!")
    except InvalidSignature:
        print("[PASS] Tampered data was REJECTED as expected.")


if __name__ == "__main__":
    main()
