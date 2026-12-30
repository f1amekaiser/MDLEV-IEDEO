import base64
import json
import subprocess
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives import serialization
from cryptography.exceptions import InvalidSignature

app = FastAPI(title="MDLEV Crypto & ZK Verification API")
BASE_DIR = Path(__file__).parent
ROOT_DIR = BASE_DIR.parent


class AttestationRequest(BaseModel):
    claims: dict
    signature_b64: str
    public_key_b64: Optional[str] = None


def canonical_bytes(obj: dict) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def load_pinned_public_key() -> Ed25519PublicKey:
    for candidate in (ROOT_DIR / "runtime" / "keys" / "issuer.pub", BASE_DIR / "issuer.pub"):
        if candidate.exists():
            raw = candidate.read_bytes().strip()
            try:
                return serialization.load_pem_public_key(raw)
            except ValueError:
                return Ed25519PublicKey.from_public_bytes(base64.b64decode(raw))
    raise HTTPException(status_code=503, detail="Pinned issuer.pub not found")


@app.get("/")
def health():
    return {"status": "running", "service": "crypto_zk_verifier"}


@app.post("/verify/attestation")
def verify_attestation(req: AttestationRequest):
    pinned = load_pinned_public_key()
    try:
        if req.public_key_b64:
            supplied = base64.b64decode(req.public_key_b64)
            pinned_raw = pinned.public_bytes(
                encoding=serialization.Encoding.Raw,
                format=serialization.PublicFormat.Raw,
            )
            if supplied != pinned_raw:
                return {"valid": False, "error": "Public key does not match pinned issuer.pub"}
        sig = base64.b64decode(req.signature_b64)
        pinned.verify(sig, canonical_bytes(req.claims))
        return {"valid": True, "claims": req.claims, "key_source": "pinned_issuer_pub"}
    except (InvalidSignature, ValueError):
        return {"valid": False, "error": "Invalid signature or tampered claims"}


@app.post("/verify/zk")
def verify_zk():
    vkey = BASE_DIR / "verification_key.json"
    pub = BASE_DIR / "public.json"
    proof = BASE_DIR / "proof.json"
    if not (vkey.exists() and pub.exists() and proof.exists()):
        raise HTTPException(status_code=404, detail="ZK proof files not found")

    try:
        res = subprocess.run(
            ["snarkjs", "groth16", "verify", str(vkey), str(pub), str(proof)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        ok = res.returncode == 0 and "OK!" in res.stdout
        return {
            "valid": ok,
            "proof_system": "groth16",
            "proof_scope": "static_demo",
            "public_signals": json.loads(pub.read_text(encoding="utf-8")),
        }
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, ValueError) as exc:
        return {
            "valid": False,
            "proof_system": "groth16",
            "proof_scope": "static_demo",
            "error": str(exc),
        }
