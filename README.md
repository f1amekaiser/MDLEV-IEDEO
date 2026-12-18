# Setu Financial Data Flow Sample

Small Python scripts for trying the Setu account-availability, consent, and
financial-information (FI) data APIs. The API calls use the Setu sandbox; use
sandbox credentials and test data only.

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

Create a `.env` file in the project directory with your credentials:

```dotenv
SETU_CLIENT_ID=your_client_id
SETU_CLIENT_SECRET=your_client_secret
SETU_ACCESS_TOKEN=your_access_token
SETU_PRODUCT_INSTANCE_ID=your_product_instance_id
```

Keep `.env` private; it is ignored by Git. Run `python get_token.py` to request
an access token with the client ID and secret, then copy the returned
`access_token` into `SETU_ACCESS_TOKEN` in `.env`. The token script does not
write credentials to the file.

## Sample flow

Run each command from the project directory so the scripts can find `.env` and
their JSON input/output files.

1. **Check account availability** (optional):

   ```powershell
   python test.py
   ```

   Enter a sandbox mobile number. The response is saved to
   `account_availability.json`.

2. **Create a consent request**:

   ```powershell
   python test_consent.py
   ```

   The sample uses `9999999999@dashboard-aa-preprod` as its VUA. Replace that value in
   `test_consent.py` with the VUA associated with your sandbox test account if
   needed. Complete the customer approval step using the returned consent URL.
   The response is saved to `consent_response.json`.

3. **Check the consent state**:

   ```powershell
   python consent_check.py
   ```

   This saves the latest response to `consent_status.json`. Continue only when
   the consent status is `ACTIVE`.

4. **Create an FI data-fetch session**:

   ```powershell
   python fetch_data.py
   ```

   Select `1`. A successful response is saved to `session_response.json`.

5. **Check the session and retrieve data**:

   Run `python fetch_data.py` again and select `2`. If the session is still
   `PENDING`, run this step again later. A `COMPLETED` or `PARTIAL` response is
   saved to `financial_data.json`.

`consent_check.py` and `fetch_data.py` use the same sandbox API base URL as the
account-availability and consent scripts. Do not mix sandbox data with UAT or
production credentials.

## Optional callback listener

To run the local callback example:

```powershell
uvicorn callback:app --reload --host 127.0.0.1 --port 8000
```

It exposes `GET /` and `POST /setu-callback` on your machine. Configure a
provider callback URL separately if you want Setu to send notifications; this
local address is not automatically registered with Setu.

## Notes

- The scripts make real HTTP requests to provider endpoints. Use sandbox
  credentials and provider-approved test identifiers only.
- Generated API response JSON files and local credentials are excluded by
  `.gitignore`.
