# MDLEV · Minimal-Disclosure Loan Eligibility Verification

MDLEV lets a borrower approve a Setu sandbox request and share signed answers to up to five lender questions. A lender can check the signature, application, policy and expiry without receiving a bank statement. Use sandbox accounts or synthetic fixtures only.

## Run the demo

**Already configured on Windows?** Start Docker Desktop, double-click [Start MDLEV.cmd](Start%20MDLEV.cmd) and leave the server window open. Go to [Sign in](http://127.0.0.1:8001/login). The [lender desk](http://127.0.0.1:8001/) and [API reference](http://127.0.0.1:8001/docs) run on the same server. No Node build is needed.

On first setup or when upgrading, run `python -m backend.auth` in the project virtual environment once. Save the two generated passwords privately. Only salted hashes are stored in `runtime/keys/accounts.json`. Sessions expire after one hour. Use separate browser profiles for concurrent roles or sign out between roles.

### Test credentials (demo)

Use these credentials for the local demo environment (or regenerate them with `python -m backend.auth`):

| Role | Username | Password |
| --- | --- | --- |
| Borrower | `borrower` | `-NC6Vkc6OIZuouuu` |
| Lender | `verifier` | `mKs7SsROgyyV6IuT` |

For custom checks, sign in as **verifier**, open **Create lending policy**, name it and fill in one or more thresholds. Blank fields disable checks. Publish and sign out. Use a new name for revisions.

1. Sign in as **borrower**. Enter a sandbox mobile number, choose a policy and click **Find aggregators**.
2. Select an available AA, for example `dashboard-aa-preprod`, and choose **Create consent request**.
3. Open the hosted approval link. Choose **Setu FIP 2**, an available aggregator such as Saafe, and a sandbox savings account. Use test credentials only on the hosted page. Review the purpose, dates and frequency before approving.
4. Return to the original tab even if the provider redirects the other tab elsewhere. Keep the original tab open for automatic polling, retrieval and processing. A refresh in that tab resumes the flow.
5. Note the application prefix, choose **Share with verifier**, then sign out.
6. Sign in as **verifier**. Match the application prefix, policy and enabled checks. Try **Test a modified copy**, then **Verify signature**. Signing out or starting over does not revoke Setu consent.

The signature establishes who issued the claims. It does not establish loan approval. An unclassified deposit does not count as salary. When the evidence is inadequate, the affected checks show **INSUFFICIENT DATA**.

## First installation

Use Python 3.11 or newer, Git and Docker Desktop with Linux containers. Run PowerShell commands from the repository root. On systems without the Windows Python launcher, substitute the path to your Python interpreter for `py`.

```powershell
py -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
.\venv\Scripts\python.exe -m backend.pipeline --generate-key
```

Put the generated key in `DATA_ENCRYPTION_KEY` in your private `.env` on first installation. Preserve an existing key. The sandbox also requires `SETU_CLIENT_ID`, `SETU_CLIENT_SECRET` and `SETU_PRODUCT_INSTANCE_ID`. Set `SETU_DATA_FORMAT=json` (default) or `xml` for ReBIT XML account payloads. The browser asks for the mobile number. `CUSTOMER_MOBILE` and `SETU_VUA` are optional CLI settings. Leave the VUA blank for interactive discovery. Keep PINs, OTPs and private approval links out of the repository.

```powershell
docker compose up -d redis
.\venv\Scripts\python.exe -m crypto_zk.attestation
```

Provision once. This generates the encrypted issuer key and verifier public key in `runtime/keys/`. Protect the public key from replacement and keep the private key and encryption secret private. The command refuses to overwrite existing keys. For an older installation, move the original `.issuer.enc` and `issuer.pub` together into that directory before starting. Preserve the original filenames and encryption key.

Start with the Windows launcher or run the following after Redis starts.

```powershell
.\venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8001 --no-access-log
```

Stop the server with Ctrl+C and the cache with `docker compose stop redis`.

## Architecture

```mermaid
flowchart LR
    B[Borrower] -->|Consent| AA[Account Aggregator]
    F[Setu FIP 2 • Financial Information Provider] --> AA
    AA --> I[MDLEV • Sandbox Financial Information User]
    I --> R[Encrypted Redis cache]
    R --> E[Metrics and policy checks]
    E --> S[Ed25519 issuer]
    S -->|Borrower shares predicates| L[Lender verifier]
    I --> A[(SQLite audit)]
    E --> A
    L --> A
```

| Location | Responsibility |
| --- | --- |
| [backend/app.py](backend/app.py) and [api](backend/api/) | FastAPI, browser flow, lender verification and optional standalone webhook |
| [backend/setu](backend/setu/) | Authentication, availability, consent and FI sessions |
| [backend/eligibility](backend/eligibility/) | JSON/XML processing, metrics and configurable policies |
| [backend/storage](backend/storage/) | AES-GCM, Redis, SQLite and minimization events |
| [workflow.py](backend/workflow.py) and [pipeline.py](backend/pipeline.py) | Shared processing and signing, optional CLI orchestration |
| [crypto_zk](crypto_zk/) | Issuer and verifier functions, separate circuit and example files |
| [frontend](frontend/) | Borrower and lender pages with local JS and CSS |
| [config](config/) and [tests](tests/) | Sample policy, synthetic fixtures and regression tests |
| [docs](docs/) | Project reference material |
| `runtime/` | Private local keys, database, CLI sessions, reports and credentials. Git ignores this directory. |

## Policy and evidence

The default policy is `standard_salaried`. The other presets are `conservative_bank` and `flexible_micro`. The CLI also accepts [custom rules](config/sample_lender_rules.json). Give changed rules a distinct versioned policy name. For CLI custom credentials, publish matching rules on the dashboard first. Verification checks the application, policy name, enabled checks, operators and thresholds.

| Check | Calculation | Standard policy |
| --- | --- | --- |
| Monthly income | Identified income credits divided by observed months | ≥ ₹25,000 |
| Income regularity | 100 × (1 − capped coefficient of variation of monthly income), at least two months | ≥ 65 |
| EMI ratio | Average monthly EMI divided by average monthly income, as a percentage | < 40% |
| Bounced payments | Deduplicated NSF, cheque and failed debit events | ≤ 2 |
| Minimum balance | Lowest available balance from ledger evidence or available balance fallback | ≥ ₹5,000 |

The signed result includes enabled rule predicates, outcomes, an application reference, policy, source, issuer and 24-hour validity. The issuer can attach one real Groth16 proof per application for the first available enabled minimum balance or monthly income check, in that order. Other checks are signed only. Missing evidence or no local setup means no proof. The verifier checks a salted Poseidon commitment and the result for the signed application, policy and whole-rupee threshold. The issuer is trusted to derive the private value from Setu. This is a local development ceremony, not production setup. The historical proof example is separate.

### Enable application proofs before starting the server

Run once from the repository root with Node 22 and npm on PATH (or use the virtual environment with `pip install nodejs-wheel==22.14.0`).

```powershell
npm ci --prefix crypto_zk --ignore-scripts
node crypto_zk/setup.cjs
```

Preserve the generated keys in `runtime/zk`. The issuer passes private inputs to Node via stdin. The dashboard checks the signed credential and verifies its proof against the locally provisioned key.


## Synthetic disclosure comparison

This works without Setu credentials after local key provisioning and Redis startup.

```powershell
.\venv\Scripts\python.exe -m backend.pipeline --from-file tests/fixtures/regular_salaried.json --rules config/sample_lender_rules.json
```

Compare [the synthetic statement](tests/fixtures/regular_salaried.json) on the FIU side with `runtime/credentials/signed_attestation.json` using **Open credential** on the lender desk. The lender receives predicates without transaction rows, descriptions, account identifiers or exact borrower amounts. Change the expected policy to check rejection. **Load latest** loads the most recently shared credential. If the inbox is empty it checks the default CLI file.

For a terminal-only live run use `.\venv\Scripts\python.exe -m backend.pipeline --check-availability --profile standard_salaried`. Resume an existing CLI session with `.\venv\Scripts\python.exe -m backend.setu.financial_fetch`, option 2. Resume rechecks consent and uses the standard policy. Browser sessions are separate.

## Storage and privacy boundaries

- Browser flow metadata is encrypted in Redis and expires 20 minutes after its last write. The original browser tab holds only an opaque handle. Browser applications do not overwrite CLI reports.
- The statement cache uses AES-256-GCM and a random authenticated key name. Redis sets a **300-second TTL** atomically with the write. Processing clears the entry in a finally block. Compose uses loopback port 16379, disables snapshots and append-only persistence and mounts temporary storage. Processing fails if Redis is unavailable.
- The CLI stores encrypted metadata under `runtime/sessions/`, an encrypted internal report under `runtime/reports/` and signed JSON under `runtime/credentials/`. Keep raw local inputs and reports private. `--keep-raw` does not extend Redis retention. The TTL does not apply to pre-existing files.
- SQLite stores immutable policies, signed shared credentials and minimized events in `runtime/database/mdlev.sqlite3`. The dashboard shows the last 15 matching events. The optional webhook server runs separately with `python -m backend.api.callback` and requires a webhook secret or API key. Polling works independently.
- This single-machine demo assumes trusted local access. It has no production user authentication, credential revocation service or automated retirement of persistent reports and audit records. An observed consent revocation does not revoke an already issued credential. Use synthetic data only.

## API and tests

| Route | Purpose |
| --- | --- |
| POST /flow/discover | Mobile and published or preset policy to available AAs and a flow handle |
| POST /flow/step | Handle and optional choice index to advance the application |
| POST /flow/share | Release the signed credential after borrower confirmation |
| GET /credential | Latest shared credential or CLI fallback if the inbox is empty |
| POST /verify/attestation | Check signed JSON with expected application and policy query parameters |
| POST /verify/zk | Verify the application Groth16 proof when present or report signed-only scope |
| GET /verifier/example | Independent Groth16 sample with snarkjs when installed |
| POST /login and /logout | Start or end a local session |
| GET /policies | Both roles can review published rules |
| POST /verifier/policies | Verifier publishes a named policy |

All browser POSTs require same-origin requests and the `X-MDLEV: browser` header. No endpoint serves a raw statement.

```powershell
docker compose up -d redis
$env:MDLEV_TEST_REDIS='1'
.\venv\Scripts\python.exe -m unittest discover -s tests -v
.\venv\Scripts\python.exe -m pip check
```

Tests use fixtures and mock Setu. Without the flag, integration tests requiring Redis are skipped. A fresh live approval is a separate manual check.

## Troubleshooting

| Symptom | Action |
| --- | --- |
| Redis unavailable | Check Docker Desktop and `docker compose ps`. Confirm REDIS_URL matches the loopback port. |
| No accounts or InteropUnavailable | Check sandbox credentials and mobile, then try an available AA or retry later. |
| Provider says PENDING | Keep the borrower tab open. The poller recognizes READY accounts with delivered JSON and matching known references. A pending error without data is retried. |
| Missing or expired credential | Issue a fresh credential and check that the verifier has the matching public key. |
| Missing income evidence | Use the synthetic comparison to demonstrate all five rules. Do not relabel ambiguous credits. |
