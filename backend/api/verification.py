"""Verify issued predicates without receiving or serving statement data."""
import json
from pathlib import Path
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from crypto_zk.attestation import ATTESTATION_FILE, verify_signed_attestation
from backend.storage.repository import audit, database

router = APIRouter()


@router.get("/")
def dashboard():
    return FileResponse(Path(__file__).resolve().parents[2] / "frontend" / "index.html")


@router.get("/credential")
def latest():
    try:
        att = json.loads(ATTESTATION_FILE.read_text(encoding="utf8"))
    except (OSError, ValueError):
        raise HTTPException(404, "Run the issuer pipeline first.")
    if not verify_signed_attestation(att):
        raise HTTPException(409, "Credential expired or invalid. Issue a fresh credential.")
    audit(att["application"], "claims_disclosed", fields=list(att["claims"]))
    return att


@router.post("/verify/attestation")
def verify_attestation(credential: dict, application: str, policy: str):
    valid = verify_signed_attestation(credential, application) and credential["policy"] == policy
    audit(application if valid else None, "verification_passed" if valid else "verification_failed")
    if not valid:
        return {"valid": False}
    with database() as db:
        events = db.execute("SELECT created,event FROM audit WHERE application=? ORDER BY id DESC LIMIT 15",
                            (application,)).fetchall()
    return {"valid": True, "claims": credential["claims"], "events": events}


@router.post("/verify/zk")
def threshold(credential: dict, application: str, policy: str):
    import subprocess
    if not verify_signed_attestation(credential, application) or credential["policy"] != policy:
        raise HTTPException(400, "Invalid credential")
    demo = credential["threshold_demo"]
    claim = credential["claims"].get(demo["predicate"])
    consistent = bool(claim and demo["result"] == claim["result"])

    zk_dir = Path(__file__).resolve().parents[2] / "crypto_zk"
    vkey, pub, proof = zk_dir / "verification_key.json", zk_dir / "public.json", zk_dir / "proof.json"
    if vkey.exists() and pub.exists() and proof.exists():
        try:
            res = subprocess.run(
                ["snarkjs", "groth16", "verify", str(vkey), str(pub), str(proof)],
                capture_output=True, text=True, timeout=15
            )
            zk_valid = res.returncode == 0 and "OK!" in res.stdout
            return {
                **demo,
                "consistent": consistent,
                "cryptographic_proof": zk_valid,
                "proof_system": "groth16",
                "proof_scope": "static_demo",
                "public_signals": json.loads(pub.read_text(encoding="utf8")),
            }
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError, ValueError):
            pass

    return {**demo, "consistent": consistent, "cryptographic_proof": False}
