
from fastapi import FastAPI, Request, HTTPException
from datetime import datetime, timezone
import json

app = FastAPI(title="Setu AA Webhook Server")

LOG_FILE = "setu_webhooks.jsonl"


@app.get("/")
async def health():
    return {
        "status": "running",
        "service": "Setu AA Webhook"
    }


@app.post("/")
async def receive_setu_notification(request: Request):

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(
            status_code=400,
            detail="Invalid JSON payload"
        )

    event_type = payload.get("type")
    timestamp = datetime.now(timezone.utc).isoformat()

    print("\n" + "=" * 55)
    print("SETU NOTIFICATION RECEIVED")
    print("=" * 55)

    print("Received at:", timestamp)
    print("Event:", event_type)
    print("Success:", payload.get("success"))
    print("Consent ID:", payload.get("consentId"))

    data = payload.get("data") or {}

    # ----------------------------------
    # CONSENT STATUS UPDATE
    # ----------------------------------

    if event_type == "CONSENT_STATUS_UPDATE":

        print("\nCONSENT UPDATE")

        print("Status:", data.get("status"))

        if data.get("detail"):
            accounts = data["detail"].get("accounts", [])

            for account in accounts:
                print(
                    "FIP:", account.get("fipId"),
                    "| Account:", account.get("maskedAccNumber"),
                    "| Link Ref:", account.get("linkRefNumber")
                )

        if payload.get("error"):
            print("Error:", payload["error"])

    # ----------------------------------
    # FI SESSION STATUS UPDATE
    # ----------------------------------

    elif event_type == "SESSION_STATUS_UPDATE":

        print("\nFINANCIAL INFORMATION UPDATE")

        print("Session ID:", payload.get("dataSessionId"))
        print("Session Status:", data.get("status"))
        print("Format:", data.get("format"))

        for fip in data.get("fips", []):

            print("\nFIP:", fip.get("fipID"))

            for account in fip.get("accounts", []):

                status = account.get("FIStatus")

                print(
                    "Account:", account.get("linkRefNumber"),
                    "| FI Status:", status,
                    "| Description:", account.get("description")
                )

                if status == "READY":
                    print(">>> ACCOUNT DATA IS READY TO FETCH <<<")

        if payload.get("error"):
            print("Error:", payload["error"])

    else:
        print("\nUnknown notification type:", event_type)

    # ----------------------------------
    # SAVE COMPLETE NOTIFICATION
    # ----------------------------------

    log_entry = {
        "received_at": timestamp,
        "payload": payload
    }

    with open(LOG_FILE, "a", encoding="utf-8") as file:
        file.write(json.dumps(log_entry) + "\n")

    print("\nNotification saved.")
    print("=" * 55 + "\n")

    # Acknowledge receipt
    return {"success": True}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000
    )
