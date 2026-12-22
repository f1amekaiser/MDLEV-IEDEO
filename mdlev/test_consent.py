import os
import requests
import json
from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://fiu-sandbox.setu.co"

TOKEN = os.getenv("SETU_ACCESS_TOKEN")
PRODUCT_ID = os.getenv("SETU_PRODUCT_INSTANCE_ID")

headers = {
    "Authorization": f"Bearer {TOKEN}",
    "Content-Type": "application/json",
    "x-product-instance-id": PRODUCT_ID
}

''' mobile = input("Enter mobile number: ")
print() '''

vua = "9999999999@dashboard-aa-preprod"

payload = {
    "consentDuration": {
        "unit": "MONTH",
        "value": "1"
    },
    "vua": vua,
    "dataRange": {
        "from": "2026-09-01T00:00:00Z",
        "to": "2026-12-01T00:00:00Z"
    },
    "context": [],
    "dataLife": {
        "unit": "DAY",
        "value": "1"
    }
}


url = BASE_URL + "/v2/consents"

response = requests.post(
    url,
    headers=headers,
    json=payload,
    timeout=30
)

print("HTTP Status:", response.status_code)

try:
    result = response.json()
except ValueError:
    result = {"response": response.text}

print(json.dumps(result, indent=4))

if response.status_code in (200, 201):
    with open("consent_response.json", "w") as f:
        json.dump(result, f, indent=4)

    print("\nConsent response saved!")

    if result.get("url"):
        print("Consent URL:", result["url"])
