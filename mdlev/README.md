# Setu Account Aggregator Data Flow Sample

This repository contains small Python samples for exercising Setu Account
Aggregator APIs: access-token generation, account availability, consent, FI
data-fetch sessions, and webhook notifications.

The scripts use the Setu production endpoint for access-token generation and
the Setu FI sandbox endpoints for account, consent, and FI data operations.
Use sandbox credentials and approved test data only.

## Project status

The complete sample flow is implemented:

| Script | Purpose |
| --- | --- |
| `get_token.py` | Generate a client-credentials access token |
| `test.py` | Check account availability for a mobile number |
| `test_consent.py` | Create a consent and print its approval URL |
| `consent_check.py` | Read a consent ID and check its status |
| `fetch_data.py` | Create or poll an FI data-fetch session |
| `callback.py` | Run a FastAPI webhook listener and log notifications |

These scripts are interactive command-line examples. There is no test suite or
packaged application entry point yet.

## Requirements

- Python 3.9 or newer
- Setu API credentials, including a product instance ID
- A sandbox VUA (Virtual User Address) for the consent flow

## Setup (Windows PowerShell)

From this directory, create and activate a virtual environment and install the
dependencies:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Create a `.env` file in the project directory:

```dotenv
SETU_CLIENT_ID=your_client_id
SETU_CLIENT_SECRET=your_client_secret
SETU_ACCESS_TOKEN=your_access_token
SETU_PRODUCT_INSTANCE_ID=your_product_instance_id
```

Run `python get_token.py` to request an access token with the client ID and
secret. Copy a returned `access_token` into `SETU_ACCESS_TOKEN` manually; the
script does not update `.env`.

Keep `.env` private. The file and generated API JSON responses are ignored by
Git.

## Run the sample flow

Run each command from the project directory so the scripts can find `.env` and
their JSON input/output files.

1. **Get an access token**

   ```powershell
   python get_token.py
   ```

   This calls `https://orgservice-prod.setu.co/v1/users/login` and prints the
   response.

2. **Check account availability** (optional)

   ```powershell
   python test.py
   ```

   Enter a sandbox mobile number. The response is saved to
   `account_availability.json`.

3. **Create a consent request**

   ```powershell
   python test_consent.py
   ```

   The sample uses `9999999999@dashboard-aa-preprod` as its VUA and has a fixed
   data range in `test_consent.py`. Replace both with values appropriate for
   your sandbox account when needed. Complete the customer approval step using
   the returned consent URL. The response is saved to
   `consent_response.json`.

4. **Check the consent state**

   ```powershell
   python consent_check.py
   ```

   This saves the latest response to `consent_status.json`. Continue only when
   the consent status is `ACTIVE`.

5. **Create an FI data-fetch session**

   ```powershell
   python fetch_data.py
   ```

   Select `1`. The data range comes from the consent response. A successful
   `201` response is saved to `session_response.json`.

6. **Check the session and retrieve data**

   Run `python fetch_data.py` again and select `2`. If the session is still
   `PENDING`, run this step again later. A `COMPLETED` or `PARTIAL` response is
   saved to `financial_data.json`.

`consent_check.py` and `fetch_data.py` use the same `https://fiu-sandbox.setu.co`
base URL as the account-availability and consent scripts. Do not mix sandbox
data with UAT or production credentials.

## Webhook listener

To run the local callback example:

```powershell
python callback.py
```

Or use Uvicorn for reload mode:

```powershell
uvicorn callback:app --reload --host 127.0.0.1 --port 8000
```

The listener exposes:

- `GET /` - returns a running-status response.
- `POST /` - accepts Setu consent and FI-session notifications, prints a
  summary, and appends the complete payload to `setu_webhooks.jsonl`.

The local server does not automatically register or receive remote callbacks.
Configure and expose a public callback URL separately.

## Generated files

| File | Produced by |
| --- | --- |
| `account_availability.json` | `test.py` |
| `consent_response.json` | `test_consent.py` |
| `consent_status.json` | `consent_check.py` |
| `session_response.json` | `fetch_data.py`, create-session option |
| `financial_data.json` | `fetch_data.py`, when the session is completed or partial |
| `setu_webhooks.jsonl` | `callback.py` |

These files can contain provider and personally identifiable test data. They
are excluded from Git and should not be committed.

## Notes

- The scripts make real HTTP requests. Use sandbox credentials and
  provider-approved test identifiers only.
- The repository does not contain automated tests or CI configuration.
- Credentials and generated response files are ignored by `.gitignore`.

## Elamaran – Suitability Analysis and Financial Data Analysis

### Purpose

This module consumes the Setu Account Aggregator response saved in `financial_data.json` by Aditya's data-retrieval scripts, processes bank transactions across one or more accounts using Python and Pandas, calculates five minimal-disclosure loan suitability metrics, evaluates them against configurable lender thresholds, and writes only the aggregate result to `eligibility_analysis.json`.

Raw bank statements, transaction narrations, transaction IDs, masked account numbers, and personally identifiable details are never copied into `eligibility_analysis.json` or emitted in logs.

### Module Structure

| File | Responsibility |
| --- | --- |
| `transaction_processor.py` | Non-mutating Setu AA v2 / ReBIT JSON parser, deduplication, income/EMI/NSF classification, and data-quality tracking (uses Pandas DataFrames when installed, with an equivalent pure-Python fallback) |
| `eligibility_metrics.py` | Calculation of the five suitability metrics with transparent methods and explicit `unavailable` states |
| `lender_rules.py` | Configurable lender threshold schema (`LenderRuleConfig`), illustrative presets, validation, and rule evaluation |
| `financial_analyzer.py` | CLI and Python entry point, safe integration hook for `fetch_data.py`, and read-only JSON contract adapter for Rohith's module |
| `minimization_logger.py` | DPDP-aligned zero-PII JSONL audit logger (`data_minimization_log.jsonl`) recording fields shared/stripped and raw-data deletion |
| `sample_lender_rules.json` | Example configurable lender rule JSON file (illustrative values only) |
| `tests/synthetic_data.py` | 100% synthetic Setu AA v2 test payload generator and fixture builder |
| `tests/test_financial_analysis.py` | 17 automated tests covering all 10 required scenarios, edge cases, DPDP logging, raw deletion, ReBIT XML, privacy guarantees, and handoff contract |

### Input Data Format

Reads `financial_data.json` generated by `fetch_data.py` (`GET /v2/sessions/{session_id}`), as well as ReBIT deposit XML payloads:

- Setu AA v2 `fips[].accounts[]` (direct `summary` + `transactions.transaction`, or nested `data.account`)
- ReBIT `payload[].data[].decryptedFI.account`
- ReBIT deposit XML `<Account>` / `<Accounts>` (DTD/entity declarations rejected for safety)
- Multi-account payloads across multiple FIPs

Missing fields, malformed JSON/XML, empty files, invalid dates/amounts, and duplicate records are handled gracefully without mutating the source payload.

### Five Suitability Metrics

1. **Average Monthly Income (`INR`)**: Sums genuine income credits (salary, pension, freelance/consulting, rental income, business settlements, interest/dividends) while excluding refunds, reversals, cashbacks, self-transfers, and loan disbursements, divided by the number of observed calendar months in the statement period.
2. **Income Consistency (`0–100` score)**: Coefficient-of-variation stability score across observed months:
   `score = max(0, (1 - min(CV, 1)) * 100)` where `CV = population_stddev(monthly_income) / mean(monthly_income)`.
   Requires at least 2 observed months with positive total income; otherwise reported as `unavailable`.
3. **EMI-to-Income Ratio (`%`)**: `(Average Monthly EMI / Average Monthly Income) * 100`, where bounce/return penalty charges are excluded from EMI principal payments. Reports `unavailable` safely when income is zero or unavailable.
4. **Number of NSF Events (`events`)**: Unique cheque-bounce, NSF, and failed auto-debit/ECS/NACH/ACH events detected via metadata codes (`NSF`, `R01`, `R09`, `BOUNCE`, etc.) and narrations, deduplicated per account by reference/cheque number (so a bounced debit and its paired return charge count as one event).
5. **Lowest Account Balance (`INR`)**: Uses transaction-level running balances across accounts when available; reconstructs from opening balance only when `openingBalance` is explicitly present and the transaction sequence has no skipped invalid records; falls back to reported `currentBalance` only when flagged as `partial` (`reported_summary_balance_only`); otherwise reports `unavailable`. Never invents an opening balance.

### Lender-Specific Rules

Lender thresholds are completely configurable via `LenderRuleConfig`, a JSON file (`--rules`), or illustrative presets (`standard_salaried`, `conservative_bank`, `flexible_micro`):

- `minimum_average_monthly_income` (`>=`)
- `minimum_income_consistency` (`>=`)
- `maximum_emi_to_income_ratio` (`<` or `<=` via `emi_ratio_operator`)
- `maximum_nsf_count` (`<=`)
- `minimum_account_balance` (`>=`)

Setting any threshold to `null` disables that rule. `overall_suitability` resolves to `SUITABLE`, `NOT_SUITABLE`, or `INSUFFICIENT_DATA`. Preset values are illustrative only and are not hardcoded universal requirements.

### Output Format (`eligibility_analysis.json`)

```json
{
  "analysis_status": "completed",
  "currency": "INR",
  "analysis_period": {
    "months_observed": 3,
    "start_month": "2026-09",
    "end_month": "2026-11"
  },
  "metrics": {
    "average_monthly_income": 50000.0,
    "income_consistency": {
      "value": 100.0,
      "rating": "VERY_CONSISTENT",
      "coefficient_of_variation": 0.0,
      "months_analyzed": 3,
      "method": "..."
    },
    "emi_to_income_ratio": 24.0,
    "nsf_count": 0,
    "lowest_account_balance": 37000.0
  },
  "lender_rule_results": {
    "minimum_income": true,
    "income_consistency": true,
    "emi_ratio": true,
    "nsf_limit": true,
    "minimum_balance": true
  },
  "overall_suitability": "SUITABLE"
}
```

### How to Execute

Install dependencies:

```bash
pip install -r requirements.txt
```

Run standalone against `financial_data.json`:

```bash
python financial_analyzer.py
```

Run with custom paths, lender rules JSON, presets, DPDP audit logging, or raw-data cleanup:

```bash
python financial_analyzer.py --input tests/fixtures/regular_salaried.json --output eligibility_analysis.json --rules sample_lender_rules.json
python financial_analyzer.py --input tests/fixtures/irregular_income.json --profile flexible_micro --print-only
python financial_analyzer.py --input tests/fixtures/regular_salaried.json --audit-log data_minimization_log.jsonl --emit-handoff --print-only
python financial_analyzer.py --input financial_data.json --output eligibility_analysis.json --audit-log data_minimization_log.jsonl --delete-raw
```

*(Note: `--delete-raw` removes the raw input file only after `completed` or `partial` analysis succeeds, and records a `raw_data_deleted` event with no PII when `--audit-log` is supplied.)*

### How to Run the Tests

```bash
python -m unittest discover -s tests -v
```

To regenerate the synthetic JSON fixture files:

```bash
python tests/synthetic_data.py
```

### Integration With Aditya's and Rohith's Modules

```
Setu Account Aggregator
  -> Aditya's fetch_data.py
  -> financial_data.json
  -> Elamaran's financial_analyzer.py
  -> eligibility_analysis.json (minimal disclosure only)
  -> Read-only JSON contract (build_zk_handoff_payload)
  -> Rohith's crypto_zk module (untouched)
```

- **Aditya's module**: `fetch_data.py` invokes `run_suitability_analysis_safely(input_path=DATA_FILE)` inside a non-blocking `try/except` block immediately after saving `financial_data.json`. Token generation, consent creation, consent checks, Setu API calls, and webhooks remain unchanged.
- **Rohith's module**: This module does not modify, import, or replace any file in `crypto_zk/`, and does not generate keys, signatures, or ZK proofs. For compatibility, `build_zk_handoff_payload()` (or `--emit-handoff`) exposes the read-only keys `avg_monthly_income`, `emi_to_income_ratio`, `bounce_count`, and `min_balance` matching `crypto_zk/sample_eligibility.json`.

