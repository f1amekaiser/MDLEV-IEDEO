"""Verify issued predicates without receiving or serving statement data."""
import json
from pathlib import Path
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from crypto_zk.attestation import ATTESTATION_FILE, verify_signed_attestation
from backend.storage.repository import audit, database
from backend.policies import matches

router = APIRouter()


@router.get("/")
def dashboard():
    return FileResponse(Path(__file__).resolve().parents[2] / "frontend" / "index.html")


@router.get("/credential")
def latest():
    with database() as db:
        db.execute("CREATE TABLE IF NOT EXISTS inbox(application TEXT PRIMARY KEY, credential TEXT NOT NULL)")
        row = db.execute("SELECT credential FROM inbox ORDER BY rowid DESC LIMIT 1").fetchone()
    if row:
        att = json.loads(row[0])
        if not verify_signed_attestation(att):
            raise HTTPException(409, "Latest shared credential expired or invalid.")
        return att
    try:
        att = json.loads(ATTESTATION_FILE.read_text(encoding="utf8"))
    except (OSError, ValueError):
        raise HTTPException(404, "Run the issuer pipeline first.")
    if not verify_signed_attestation(att):
        raise HTTPException(409, "Credential expired or invalid. Issue a fresh credential.")
    audit(att["application"], "claims_disclosed", fields_shared=list(att["claims"]))
    return att


@router.post("/verify/attestation")
def verify_attestation(credential: dict, application: str, policy: str):
    valid = verify_signed_attestation(credential, application) and matches(credential, policy)
    audit(application if valid else None, "verification_passed" if valid else "verification_failed")
    if not valid:
        return {"valid": False}
    with database() as db:
        events = db.execute("SELECT created,event FROM audit WHERE application=? ORDER BY id DESC LIMIT 15",
                            (application,)).fetchall()
    return {"valid": True, "claims": credential["claims"], "events": events}


@router.post("/verify/zk")
def threshold(credential: dict, application: str, policy: str):
    if not verify_signed_attestation(credential, application) or not matches(credential, policy):
        raise HTTPException(400, "Invalid credential")
    demo = credential["threshold_demo"]
    claim = credential["claims"].get(demo["predicate"])
    consistent = bool(claim and demo["result"] == claim["result"])

    proved = demo.get("mode") == "groth16"
    if proved:
        from crypto_zk.live import verify
        try:
            if not consistent or not verify(credential):
                raise HTTPException(400, "Proof rejected")
        except ValueError:
            raise HTTPException(503, "Proof verification unavailable")
    return {"predicate": demo["predicate"], "result": demo["result"], "consistent": consistent,
            "cryptographic_proof": proved, "proof_scope": "application" if proved else "signed_predicate"}


@router.get("/verifier/example")
def example():
    import subprocess
    import shutil
    zk_dir = Path(__file__).resolve().parents[2] / "crypto_zk"
    vkey, pub, proof = zk_dir / "verification_key.json", zk_dir / "public.json", zk_dir / "proof.json"
    if vkey.exists() and pub.exists() and proof.exists():
        try:
            res = subprocess.run(
                [shutil.which("snarkjs") or "snarkjs", "groth16", "verify", str(vkey), str(pub), str(proof)],
                capture_output=True, text=True, timeout=15
            )
            zk_valid = res.returncode == 0 and "OK!" in res.stdout
            return {
                "status": "verified" if zk_valid else "failed",
                "cryptographic_proof": zk_valid,
                "proof_system": "groth16",
                "proof_scope": "static_demo",
                "public_signals": json.loads(pub.read_text(encoding="utf8")),
            }
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError, ValueError):
            pass

    return {"proof_scope":"static_demo", "status":"unavailable", "cryptographic_proof":False}
