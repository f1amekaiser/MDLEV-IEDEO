# MDLEV verification

See the [setup, API reference and demonstration](../README.md). Run from the repository root.

The issuer signs the enabled lender predicates, preserving unavailable evidence as INSUFFICIENT_DATA. The verifier uses issuer.pub independently of the submitted credential. The `/verify/zk` endpoint runs `snarkjs groth16 verify` against the local static demo proof (`proof_scope: "static_demo"`) when `snarkjs` is available, falling back to `cryptographic_proof: false` otherwise. Historical circuit and sample files are not application credentials.
