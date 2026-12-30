"""Windows desktop entry point for a configured sandbox."""
import threading
import time
import webbrowser

import requests
import uvicorn

URL = "http://127.0.0.1:8001/apply"


def available():
    try:
        response = requests.get(URL, timeout=1, allow_redirects=False)
        return response.ok and "MDLEV" in response.text and "Borrower" in response.text
    except requests.RequestException:
        return False


def open_when_ready():
    for _ in range(40):
        if available():
            webbrowser.open(URL)
            return
        time.sleep(0.25)


if __name__ == "__main__":
    if available():
        webbrowser.open(URL)
    else:
        threading.Thread(target=open_when_ready, daemon=True).start()
        uvicorn.run("backend.app:app", host="127.0.0.1", port=8001, access_log=False)
