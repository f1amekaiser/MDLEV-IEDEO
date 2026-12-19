# Crypto, ZK & Verification Layer

## Setup
```bash
pip install cryptography fastapi uvicorn pydantic
npm install -g snarkjs
```

## Run Verification API
```bash
uvicorn crypto_zk.verify_api:app --reload --port 8001
```

## Endpoints
- `GET /` — Health check
- `POST /verify/attestation` — Verify Ed25519-signed boolean claims (`signed_attestation.json`)
- `POST /verify/zk` — Verify Groth16 income threshold proof (`proof.json`, `public.json`)

## Scripts
- `attestation.py` — Generates Ed25519 keys, signs eligibility claims, verifies signature, and runs tamper test.
- `income_threshold.circom` — Circom circuit proving `income >= threshold` without revealing raw income.
