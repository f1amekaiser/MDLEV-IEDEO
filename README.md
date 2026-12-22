<<<<<<< HEAD
<div align="center">
<img width="1200" height="475" alt="GHBanner" src="https://ai.google.dev/static/site-assets/images/share-ais-513315318.png" />
</div>

# Run and deploy your AI Studio app

This contains everything you need to run your app locally.

View your app in AI Studio: https://ai.studio/apps/784cd40f-b2ce-4a29-9f68-700d7b017444

## Run Locally

**Prerequisites:**  Node.js


1. Install dependencies:
   `npm install`
2. Set the `GEMINI_API_KEY` in [.env.local](.env.local) to your Gemini API key
3. Run the app:
   `npm run dev`
=======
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
>>>>>>> 26d33957d5d144dd5d7bbc2d69c037901cfaf3fc
