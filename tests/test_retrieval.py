import unittest
from unittest.mock import Mock, patch

import backend.setu.financial_fetch as fetch_data
from backend.pipeline import poll_until_session_complete


def delivered():
    account = {"FIstatus": "READY", "linkRefNumber": "ref",
               "data": {"account": {"transactions": {"transaction": [{"amount": "1"}]}}}}
    return {"status": "PENDING", "fips": [{"fipID": "setu-fip-2", "accounts": [account]}]}


def response(code, body):
    return Mock(status_code=code, json=Mock(return_value=body))


class RetrievalTests(unittest.TestCase):
    @patch("backend.setu.financial_fetch.requests.get")
    def test_pending_envelope_ready_xml_account(self, get):
        body = delivered()
        entry = body["fips"][0]["accounts"][0]
        entry["data"] = ('<Account linkRefNumber="ref"><Transactions>'
                         '<Transaction amount="1"/></Transactions></Account>')
        get.return_value = response(200, body)
        result = poll_until_session_complete("session", product_id="product", token="test",
                                             expected_refs={"ref"}, poll_interval=0, timeout_seconds=1)
        self.assertIn("account", result["fips"][0]["accounts"][0]["data"])


    @patch("backend.setu.financial_fetch.write_encrypted_json")
    @patch("backend.setu.financial_fetch.requests.get")
    def test_pending_error_then_delivered(self, get, save):
        result = delivered()
        get.side_effect = [
            response(400, {"errorCode": "InvalidRequest", "errorMsg":
                           "FI data session not active. FI data session status: PENDING"}),
            response(200, result),
        ]
        payload = poll_until_session_complete("session", product_id="product", token="test",
                                              expected_refs={"ref"}, poll_interval=0)
        self.assertEqual(payload["status"], "PENDING")
        self.assertEqual(get.call_count, 2)
        save.assert_not_called()

    def test_incomplete_responses(self):
        result = delivered()
        self.assertEqual(fetch_data.retrieval_status(result, {"ref", "missing"}), "PENDING")
        for incomplete in [None, {}, {"accounts": []}, {"accounts": [{"FIstatus": "READY"}]},
                           {"accounts": [{"FIstatus": "PENDING"}]}]:
            with self.subTest(incomplete=incomplete):
                self.assertEqual(fetch_data.retrieval_status(
                    {"status": "PENDING", "fips": result["fips"] + [incomplete]}), "PENDING")

    @patch("backend.setu.financial_fetch.requests.get")
    def test_invalid_request_is_not_retried(self, get):
        get.return_value = response(400, {"errorCode": "InvalidRequest", "errorMsg": "Bad ID"})
        with self.assertRaisesRegex(RuntimeError, "400"):
            poll_until_session_complete("session", token="test", product_id="product")
        get.assert_called_once()

    @patch("backend.setu.financial_fetch.requests.post")
    def test_unavailable(self, post):
        post.return_value = response(503, {"errorCode": "InteropUnavailable"})
        with self.assertRaisesRegex(RuntimeError, "InteropUnavailable"):
            fetch_data.create_fi_session("consent", {"from": "start", "to": "end"},
                                         token="test", product_id="product")

    @patch("backend.setu.financial_fetch.requests.get")
    def test_timeout(self, get):
        get.return_value = response(200, {"status": "PENDING", "fips": None})
        with self.assertRaisesRegex(TimeoutError, "Resume"):
            poll_until_session_complete("session", product_id="product", token="test",
                                        timeout_seconds=0)
