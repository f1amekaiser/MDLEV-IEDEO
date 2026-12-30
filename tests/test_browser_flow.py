import unittest
from unittest.mock import patch
from fastapi import HTTPException
import backend.api.borrower as b


class BrowserFlow(unittest.TestCase):
    def setUp(self):
        self.state = dict(stage="select", id="app", token="secret", policy="standard_salaried",
                          options=[dict(aa="sandbox", vua="private")])
        self.enterContext(patch.object(b, "audit"))

    def test_isolated_workflow(self):
        state = self.state
        self.assertEqual(b.public(state)["options"], ["sandbox"])
        with patch.object(b, "create_consent", return_value=dict(
                id="c", url="https://fiu-uat.setu.co/test", detail={"dataRange": {"from":"a","to":"b"}})) as create:
            b.advance(state, 0)
            b.advance(state, 0)
            create.assert_called_once()
        self.assertEqual(state["stage"], "approval")
        self.assertNotIn("token", b.public(state))
        state["next_poll"] = 0
        with patch.object(b, "check_consent_status", return_value={"id":"c","status":"ACTIVE"}), \
             patch.object(b, "create_fi_session", return_value={"id":"s"}):
            b.advance(state, None)
        self.assertEqual(state["stage"], "fetch")
        state["next_poll"] = 0
        response = {"consentId":"c", "status":"COMPLETED", "fips":[]}
        with patch.object(b, "fetch_fi_session_data", return_value=response), \
             patch.object(b, "evaluate", return_value={"attestation":{"claims":{}}}):
            b.advance(state, None)
        self.assertEqual(b.public(state), {"stage":"ready","application":"app","policy":"standard_salaried"})

    def test_rejection(self):
        self.state.update(stage="approval", consent="c")
        with patch.object(b, "check_consent_status", return_value={"status":"REJECTED"}), \
             patch.object(b, "create_fi_session") as session:
            b.advance(self.state, None)
            session.assert_not_called()
        self.assertEqual(self.state["stage"], "failed")

    def test_invalid_aggregator(self):
        with self.assertRaises(HTTPException):
            b.advance(self.state, 2)

    def test_no_untrusted_redirect(self):
        with patch.object(b, "create_consent", return_value={"url":"https://other.invalid"}):
            with self.assertRaises(ValueError):
                b.advance(self.state, 0)

    def test_wrong_consent_is_not_processed(self):
        self.state.update(stage="fetch", refs=[], session="s", consent="c")
        with patch.object(b, "fetch_fi_session_data", return_value={"status":"COMPLETED","consentId":"other"}), \
             patch.object(b, "evaluate") as process:
            with self.assertRaises(ValueError):
                b.advance(self.state, None)
            process.assert_not_called()
