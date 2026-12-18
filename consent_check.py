
import os
import json
import requests
from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://fiu-sandbox.setu.co"

TOKEN = os.getenv("SETU_ACCESS_TOKEN")
PRODUCT_ID = os.getenv("SETU_PRODUCT_INSTANCE_ID")

INPUT_FILE = "consent_response.json"
OUTPUT_FILE = "consent_status.json"


def check_consent():

    print("\nCONSENT STATUS CHECK\n")

    if not TOKEN or not PRODUCT_ID:
        print("[FAIL] Missing credentials in .env")
        return

    try:
        with open(INPUT_FILE, "r") as file:
            data = json.load(file)

        consent_id = data["id"]

    except (FileNotFoundError, json.JSONDecodeError, KeyError):
        print("[FAIL] Could not read consent ID from consent_response.json")
        return

    print("[OK] Consent ID loaded:", consent_id)

    # Check consent status
    url = f"{BASE_URL}/v2/consents/{consent_id}"

    headers = {
        "Authorization": f"Bearer {TOKEN}",
        "Content-Type": "application/json",
        "x-product-instance-id": PRODUCT_ID
    }

    try:
        response = requests.get(
            url,
            headers=headers,
            timeout=30
        )

        print("\nHTTP Status:", response.status_code)

        try:
            result = response.json()
        except ValueError:
            result = {"raw_response": response.text}

        print("\nResponse:")
        print(json.dumps(result, indent=4))

        with open(OUTPUT_FILE, "w") as file:
            json.dump(result, file, indent=4)

        print("\n[OK] Response saved to", OUTPUT_FILE)

        if response.status_code == 200:
            print("\nConsent Status:", result.get("status"))

            if result.get("status") == "ACTIVE":
                print("[SUCCESS] Consent approved! Ready for data flow.")

            elif result.get("status") == "PENDING":
                print("[WAIT] Customer approval is still pending.")

            elif result.get("status") == "REJECTED":
                print("[INFO] Customer rejected the consent.")

    except requests.RequestException as error:
        print("[ERROR]", error)


if __name__ == "__main__":
    check_consent()
