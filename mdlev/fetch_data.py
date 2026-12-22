
import os
import json
import requests
from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://fiu-sandbox.setu.co"

TOKEN = os.getenv("SETU_ACCESS_TOKEN")
PRODUCT_ID = os.getenv("SETU_PRODUCT_INSTANCE_ID")

CONSENT_FILE = "consent_status.json"
SESSION_FILE = "session_response.json"
DATA_FILE = "financial_data.json"

HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "Content-Type": "application/json",
    "x-product-instance-id": PRODUCT_ID
}


# STEP 1: CREATE FI DATA FETCH


def create_session():

    print("\n========== CREATE FI DATA FETCH ==========")

    try:
        # Read original consent details for dataRange
        with open("consent_response.json", "r") as file:
            original_consent = json.load(file)

        # Read updated consent status
        with open("consent_status.json", "r") as file:
            current_consent = json.load(file)

        consent_id = current_consent["id"]
        consent_status = current_consent.get("status")

        if consent_status != "ACTIVE":
            print("[FAIL] Consent is not ACTIVE:", consent_status)
            return

        # Get dataRange from original consent response
        consent_range = original_consent["detail"]["dataRange"]

    except (FileNotFoundError, KeyError, json.JSONDecodeError) as error:
        print("[FAIL] Could not read consent details:", error)
        return

    print("[OK] Consent ID:", consent_id)
    print("[OK] Consent Status:", consent_status)
    print("[OK] Data Range:", consent_range)

    payload = {
        "consentId": consent_id,
        "dataRange": {
            "from": consent_range["from"],
            "to": consent_range["to"]
        },
        "format": "json"
    }

    print("\nRequest Payload:")
    print(json.dumps(payload, indent=4))

    url = f"{BASE_URL}/v2/sessions"

    try:
        response = requests.post(
            url,
            headers=HEADERS,
            json=payload,
            timeout=30
        )

        print("\nHTTP Status:", response.status_code)

        try:
            result = response.json()
        except ValueError:
            result = {"raw_response": response.text}

        print("\nResponse:")
        print(json.dumps(result, indent=4))

        if response.status_code == 201:

            with open("session_response.json", "w") as file:
                json.dump(result, file, indent=4)

            print("\n[SUCCESS] FI data fetch initiated!")

            if result.get("id"):
                print("[OK] Session ID:", result["id"])

        else:
            print("\n[FAIL] FI data fetch creation failed.")

    except requests.RequestException as error:
        print("[ERROR]", error)


# STEP 2: CHECK SESSION STATUS / DATA

def fetch_data():

    print("\n========== FETCH FINANCIAL DATA ==========")

    try:
        with open(SESSION_FILE, "r") as file:
            session = json.load(file)

        session_id = session["id"]

    except (FileNotFoundError, KeyError, json.JSONDecodeError):
        print("[FAIL] Session ID not found.")
        print("Create a session first.")
        return

    print("[OK] Session ID:", session_id)

    url = f"{BASE_URL}/v2/sessions/{session_id}"

    try:
        response = requests.get(
            url,
            headers=HEADERS,
            timeout=30
        )

        print("\nHTTP Status:", response.status_code)

        try:
            result = response.json()
        except ValueError:
            result = {"raw_response": response.text}

        print("\nResponse:")
        print(json.dumps(result, indent=4))

        if response.status_code == 200:

            save_status = result.get("status")

            if save_status in ["COMPLETED", "PARTIAL"]:

                with open(DATA_FILE, "w") as file:
                    json.dump(result, file, indent=4)

                print("\n[SUCCESS] Response saved to", DATA_FILE)

                try:
                    from financial_analyzer import run_suitability_analysis_safely
                    run_suitability_analysis_safely(input_path=DATA_FILE)
                except Exception as analysis_error:
                    print("[ANALYSIS WARN] Skipped suitability analysis:", type(analysis_error).__name__)

            elif save_status == "PENDING":
                print("\n[WAIT] Financial data is still being fetched.")

            else:
                print("\n[INFO] Session status:", save_status)

        else:
            print("\n[FAIL] Session request failed.")

    except requests.RequestException as error:
        print("[ERROR]", error)


# MAIN PROGRAM

if __name__ == "__main__":

    if not TOKEN or not PRODUCT_ID:
        print("[FAIL] Missing credentials in .env")
        exit()

    print("\n========== SETU FI DATA FETCH V2 ==========")

    print("1. Create FI Data Fetch")
    print("2. Check Session Status / Retrieve Data")

    choice = input("\nSelect option: ")

    if choice == "1":
        create_session()

    elif choice == "2":
        fetch_data()

    else:
        print("Invalid option")
