"""Run the public browser contract with real Redis and isolated local files."""
import json
import os
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from backend.api import borrower
from backend.app import app
from backend.storage.encryption import generate_key
from backend.storage.repository import cache
from crypto_zk.attestation import provision


@unittest.skipUnless(os.getenv("MDLEV_TEST_REDIS") == "1", "Set MDLEV_TEST_REDIS=1")
class BrowserContract(unittest.TestCase):
    def test_browser_to_verifier(self):
        self.browser_contract("standard_salaried", 5)

    def test_custom_policy(self):
        self.browser_contract("Starter", 1)

    def browser_contract(self, name, count):
        from fastapi.testclient import TestClient

        payload = json.loads(Path("tests/fixtures/regular_salaried.json").read_text())
        payload["consentId"] = "test-consent"
        mocks = dict(
            request_access_token=lambda: "mock-token",
            check_account_availability=lambda *a, **k: {
                "accounts": [{"aa": "sandbox", "vua": "private", "status": True}]},
            create_consent=lambda **k: {
                "id": "test-consent", "url": "https://fiu-uat.setu.co/test",
                "detail": {"dataRange": {"from": "start", "to": "end"}}},
            check_consent_status=lambda *a, **k: {"status": "ACTIVE", "id": "test-consent"},
            create_fi_session=lambda *a, **k: {"id": "test-session"},
            fetch_fi_session_data=lambda *a, **k: payload,
        )
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(temp))
        self.enterContext(patch.dict(os.environ, DATA_ENCRYPTION_KEY=generate_key(),
                                     SETU_CLIENT_SECRET="synthetic"))
        self.enterContext(patch.multiple(borrower, **mocks))
        clock = self.enterContext(patch.object(borrower, "time"))
        clock.time.return_value = 100
        provision()
        http = self.enterContext(TestClient(app))
        from backend import auth
        passwords = auth.provision()
        self.assertEqual(http.get("/credential").status_code, 401)
        for url in ("/", "/apply", "/assets/css/borrower.css", "/assets/css/lender.css",
                    "/assets/js/borrower.js", "/assets/js/lender.js"):
            self.assertEqual(http.get(url).status_code, 200, url)
        self.assertEqual(http.get("/runtime/keys/.issuer.enc").status_code, 401)
        self.assertEqual(http.post("/flow/discover", json={}).status_code, 403)
        http.headers.update({"origin": "http://testserver", "x-mdlev": "browser"})

        def post(path, data):
            response = http.post(path, json=data)
            self.assertEqual(response.status_code, 200, path)
            return response.json()

        def login(role):
            post("/login", dict(username=role, password=passwords[role]))
        login("verifier")
        self.assertEqual(http.post("/flow/discover", json={}).status_code, 403)
        url = "/verifier/policies"
        policy = dict(profile_name="Starter", minimum_account_balance=0)
        self.assertEqual(http.post(url,json={"profile_name":"Empty"}).status_code,422)
        self.assertEqual(http.post(url,json=policy).status_code,201)
        self.assertEqual(http.post(url,json=policy).status_code,409)
        login("borrower")
        self.assertEqual(http.post(url,json=policy).status_code,403)
        self.assertEqual(http.get("/credential").status_code,403)
        lookup = post("/flow/discover", {"mobile": "9999999999", "policy": name})
        self.assertEqual(lookup["options"], ["sandbox"])
        flow = {"handle": lookup["handle"]}
        self.addCleanup(cache().delete, "mdlev:web:" + flow["handle"])
        self.assertEqual(post("/flow/step", dict(flow, choice=0))["stage"], "approval")
        self.assertEqual(http.post("/flow/share", json=flow).status_code, 409)
        clock.time.return_value = 110
        self.assertEqual(post("/flow/step", flow)["stage"], "fetch")
        clock.time.return_value = 120
        ready = post("/flow/step", flow)
        self.assertEqual(ready["stage"], "ready")
        self.assertTrue(post("/flow/share", flow)["shared"])
        post("/logout", {})
        self.assertEqual(http.get("/policies").status_code,401)
        login("verifier")
        credential = http.get("/credential").json()
        self.assertEqual(len(credential["claims"]), count)
        for private in ("fips", "metrics", "mock-token", "SYNTH-LINK", "9999999999"):
            self.assertNotIn(private, json.dumps(credential))
        query = f"?application={ready['application']}&policy={name}"
        verified = post("/verify/attestation" + query, credential)
        self.assertTrue(verified["valid"])
        self.assertIn("raw_cache_cleared", [event for _, event in verified["events"]])
        self.assertFalse(post("/verify/attestation" + query, dict(credential, claims={}))["valid"])
        zk_resp = post("/verify/zk" + query, credential)
        self.assertFalse(zk_resp["cryptographic_proof"])
        self.assertFalse(post("/verify/attestation"+query.replace(name,"flexible_micro"), credential)["valid"])
        with patch("subprocess.run", side_effect=FileNotFoundError):
            self.assertEqual(http.get("/verifier/example").json()["status"], "unavailable")
        post("/logout", {})
