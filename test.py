import os
import requests
import json
from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://fiu-sandbox.setu.co"

TOKEN = os.getenv("SETU_ACCESS_TOKEN")
PRODUCT_ID = os.getenv("SETU_PRODUCT_INSTANCE_ID")


def test_setu():

    print("\nSETU API TEST\n")

    if not TOKEN or not PRODUCT_ID:
        print("[FAIL] Missing access token or product ID")
        return

    mobile = input("Enter mobile number: ")
    print()

    headers = {
        "Authorization": f"Bearer {TOKEN}",
        "Content-Type": "application/json",
        "x-product-instance-id": PRODUCT_ID
    }

    payload = {
        "mobileNumber": mobile
    }

    try:
        response = requests.post(
            BASE_URL + "/v2/account-availability",
            headers=headers,
            json=payload,
            timeout=30
        )

        print("HTTP Status:", response.status_code)

        try:
            result = response.json()
        except ValueError:
            result = {"raw_response": response.text}

        print("\nResponse:")
        print(json.dumps(result, indent=4))

        with open("account_availability.json", "w") as file:
            json.dump(result, file, indent=4)

        print("\n[OK] Response saved to account_availability.json")

        if response.status_code == 200:
            print("[SUCCESS] Setu API request successful!")
        else:
            print("[FAIL] API request unsuccessful.")

    except requests.RequestException as error:
        print("[ERROR]", error)


if __name__ == "__main__":
    test_setu()
