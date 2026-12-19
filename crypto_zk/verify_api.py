import base64
import json
import subprocess
from pathlib import Path
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.exceptions import InvalidSignature

app = FastAPI(title="MDLEV Crypto & ZK Verification API")
BASE_DIR = Path(__file__).parent


class AttestationRequest(BaseModel):
    claims: dict
    signature_b64: str
    public_key_b64: str


def canonical_bytes(obj: dict) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


@app.get("/")
def health():
    return {"status": "running", "service": "crypto_zk_verifier"}


@app.post("/verify/attestation")
def verify_attestation(req: AttestationRequest):
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(req.public_key_b64))
        sig = base64.b64decode(req.signature_b64)
        pub.verify(sig, canonical_bytes(req.claims))
        return {"valid": True, "claims": req.claims}
    except (InvalidSignature, ValueError):
        return {"valid": False, "error": "Invalid signature or tampered claims"}


@app.post("/verify/zk")
def verify_zk():
    vkey = BASE_DIR / "verification_key.json"
    pub = BASE_DIR / "public.json"
    proof = BASE_DIR / "proof.json"
    if not (vkey.exists() and pub.exists() and proof.exists()):
        raise HTTPException(status_code=404, detail="ZK proof files not found")

    res = subprocess.run(
        ["snarkjs", "groth16", "verify", str(vkey), str(pub), str(proof)],
        capture_output=True,
        text=True,
    )
    ok = res.returncode == 0 and "OK!" in res.stdout
    return {
        "valid": ok,
        "public_signals": json.loads(pub.read_text(encoding="utf-8")),
    }
