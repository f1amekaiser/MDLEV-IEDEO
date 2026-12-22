
import requests
import os
from dotenv import load_dotenv

load_dotenv()

url = "https://orgservice-prod.setu.co/v1/users/login"

headers = {
    "client": "bridge",
    "Content-Type": "application/json"
}

payload = {
    "clientID": os.getenv("SETU_CLIENT_ID"),
    "grant_type": "client_credentials",
    "secret": os.getenv("SETU_CLIENT_SECRET")
}

print("Client ID loaded:", bool(payload["clientID"]))
print("Client Secret loaded:", bool(payload["secret"]))

response = requests.post(
    url,
    headers=headers,
    json=payload,
    timeout=30
)

print("\nHTTP Status:", response.status_code)
print("Response:", response.text)

if response.status_code == 200:
    result = response.json()
    print("\nAccess token generated:", bool(result.get("access_token")))
