"""Unit tests for AES-256-GCM storage, hardened webhook server, and automated pipeline."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from crypto_zk import attestation as issuer

import backend.api.callback as callback
import backend.eligibility.financial_analyzer as financial_analyzer
import backend.pipeline as pipeline
import backend.storage.encryption as secure_store


def _drive_coro(coro):
    """Run a non-blocking coroutine synchronously without opening a Windows loopback socketpair."""
    try:
        while True:
            coro.send(None)
    except StopIteration as stop:
        return stop.value


def _asgi_request(
    app,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> tuple[int, dict[str, str], bytes]:
    """Minimal dependency-free ASGI request runner (works without loopback sockets)."""
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": b"",
        "headers": raw_headers,
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", 8000),
    }

    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    status_code = 500
    response_headers: dict[str, str] = {}
    chunks: list[bytes] = []

    async def send(message):
        nonlocal status_code, response_headers
        if message["type"] == "http.response.start":
            status_code = message["status"]
            response_headers = {
                k.decode("latin-1").lower(): v.decode("latin-1")
                for k, v in message.get("headers", [])
            }
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    _drive_coro(app(scope, receive, send))
    return status_code, response_headers, b"".join(chunks)


def _sample_financial_payload() -> dict:
    return {
        "status": "COMPLETED",
        "fips": [
            {
                "fipID": "SYNTH-BANK-01",
                "accounts": [
                    {
                        "maskedAccNumber": "XXXX9999",
                        "summary": {"currentBalance": "40000"},
                        "transactions": {
                            "transaction": [
                                {
                                    "txnId": "T1",
                                    "type": "CREDIT",
                                    "amount": "50000",
                                    "currentBalance": "50000",
                                    "transactionTimestamp": "2026-09-01T10:00:00Z",
                                    "narration": "SALARY CREDIT ACME CORP",
                                },
                                {
                                    "txnId": "T2",
                                    "type": "DEBIT",
                                    "amount": "10000",
                                    "currentBalance": "40000",
                                    "transactionTimestamp": "2026-09-05T10:00:00Z",
                                    "narration": "LOAN EMI AUTO DEBIT",
                                },
                                {
                                    "txnId": "T3",
                                    "type": "CREDIT",
                                    "amount": "50000",
                                    "currentBalance": "90000",
                                    "transactionTimestamp": "2026-10-01T10:00:00Z",
                                    "narration": "SALARY CREDIT ACME CORP",
                                },
                                {
                                    "txnId": "T4",
                                    "type": "DEBIT",
                                    "amount": "10000",
                                    "currentBalance": "80000",
                                    "transactionTimestamp": "2026-10-05T10:00:00Z",
                                    "narration": "LOAN EMI AUTO DEBIT",
                                },
                            ]
                        },
                    }
                ],
            }
        ],
    }


class TestSecureStore(unittest.TestCase):
    def setUp(self):
        self.key_b64 = secure_store.generate_key()
        self.key = secure_store.parse_key(self.key_b64)

    def test_encrypt_decrypt_round_trip(self):
        payload = {"secret": "account-1234", "amount": 50000}
        envelope = secure_store.encrypt_json(payload, aad="test.enc", key=self.key)
        self.assertNotIn("account-1234", json.dumps(envelope))
        self.assertEqual(secure_store.decrypt_json(envelope, aad="test.enc", key=self.key), payload)

    def test_wrong_key_and_aad_mismatch_fail(self):
        envelope = secure_store.encrypt_json({"ok": True}, aad="file_a.enc", key=self.key)
        other_key = secure_store.parse_key(secure_store.generate_key())
        with self.assertRaises(secure_store.EncryptionError):
            secure_store.decrypt_json(envelope, aad="file_a.enc", key=other_key)
        with self.assertRaises(secure_store.EncryptionError):
            secure_store.decrypt_json(envelope, aad="file_b.enc", key=self.key)

    def test_missing_key_fails_closed(self):
        with patch.dict(os.environ, {"DATA_ENCRYPTION_KEY": ""}, clear=False):
            with self.assertRaises(secure_store.EncryptionKeyError):
                secure_store.get_encryption_key()

    def test_encrypted_jsonl_and_secure_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl.enc"
            secure_store.append_encrypted_jsonl(path, {"n": 1}, key=self.key)
            secure_store.append_encrypted_jsonl(path, {"n": 2}, key=self.key)
            self.assertEqual(secure_store.read_encrypted_jsonl(path, key=self.key), [{"n": 1}, {"n": 2}])
            self.assertTrue(secure_store.secure_delete(path))
            self.assertFalse(path.exists())

    def test_redact_identifier_hides_raw_value(self):
        raw = "consent-secret-uuid-9999"
        redacted = secure_store.redact_identifier(raw)
        self.assertTrue(redacted.startswith("id:"))
        self.assertNotIn(raw, redacted)


class TestHardenedCallback(unittest.TestCase):
    def setUp(self):
        self.key_b64 = secure_store.generate_key()
        self.key = secure_store.parse_key(self.key_b64)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.log_file = str(Path(self.tmpdir.name) / "webhooks.jsonl.enc")
        self.sample_event = {
            "type": "CONSENT_STATUS_UPDATE",
            "success": True,
            "consentId": "consent-secret-123",
            "data": {
                "status": "ACTIVE",
                "detail": {
                    "accounts": [
                        {
                            "fipId": "FIP-1",
                            "maskedAccNumber": "XXXX4321",
                            "linkRefNumber": "LINK-SECRET-999",
                        }
                    ]
                },
            },
            "error": "sensitive provider message",
        }

    def tearDown(self):
        self.tmpdir.cleanup()

    def _run_post(self, body: bytes, headers: dict[str, str], env: dict[str, str]):
        with patch.dict(os.environ, env, clear=False), patch.object(callback, "LOG_FILE", self.log_file), patch("backend.storage.repository.audit"):
            return _asgi_request(callback.app, "POST", "/", headers=headers, body=body)

    def test_fail_closed_when_auth_not_configured(self):
        body = json.dumps(self.sample_event).encode("utf-8")
        status, _, _ = self._run_post(
            body,
            {"content-type": "application/json"},
            {
                "WEBHOOK_SECRET": "",
                "WEBHOOK_API_KEY": "",
                "WEBHOOK_ALLOW_INSECURE": "false",
                "DATA_ENCRYPTION_KEY": self.key_b64,
            },
        )
        self.assertEqual(status, 503)

    def test_rejects_bad_hmac_and_bad_bearer(self):
        body = json.dumps(self.sample_event).encode("utf-8")
        status, _, _ = self._run_post(
            body,
            {
                "content-type": "application/json",
                "x-webhook-signature": "sha256=deadbeef",
                "authorization": "Bearer wrong",
            },
            {
                "WEBHOOK_SECRET": "top-secret",
                "WEBHOOK_API_KEY": "api-secret",
                "DATA_ENCRYPTION_KEY": self.key_b64,
            },
        )
        self.assertEqual(status, 401)

    def test_accepts_valid_hmac_and_stores_minimized_encrypted_record(self):
        secret = "hmac-shared-secret"
        body = json.dumps(self.sample_event).encode("utf-8")
        sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()

        status, resp_headers, _ = self._run_post(
            body,
            {"content-type": "application/json", "x-webhook-signature": f"sha256={sig}"},
            {
                "WEBHOOK_SECRET": secret,
                "WEBHOOK_API_KEY": "",
                "DATA_ENCRYPTION_KEY": self.key_b64,
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(resp_headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(resp_headers.get("cache-control"), "no-store")

        raw_file_text = Path(self.log_file).read_text(encoding="utf-8")
        for sensitive in ["XXXX4321", "LINK-SECRET-999", "consent-secret-123", "sensitive provider message"]:
            self.assertNotIn(sensitive, raw_file_text)

        records = secure_store.read_encrypted_jsonl(self.log_file, aad=callback.LOG_AAD, key=self.key)
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec["event_type"], "CONSENT_STATUS_UPDATE")
        self.assertEqual(rec["consent_status"], "ACTIVE")
        self.assertEqual(rec["linked_account_count"], 1)
        self.assertTrue(rec["has_error"])
        self.assertNotIn("maskedAccNumber", json.dumps(rec))
        self.assertNotIn("linkRefNumber", json.dumps(rec))
        self.assertNotIn("consent-secret-123", json.dumps(rec))

    def test_rejects_non_json_and_oversized_payload(self):
        status, _, _ = self._run_post(
            b"hello",
            {"content-type": "text/plain"},
            {"WEBHOOK_API_KEY": "k", "DATA_ENCRYPTION_KEY": self.key_b64},
        )
        self.assertEqual(status, 415)

        big_body = b'{"x":"' + (b"a" * 200) + b'"}'
        status, _, _ = self._run_post(
            big_body,
            {"content-type": "application/json", "x-webhook-token": "k"},
            {
                "WEBHOOK_API_KEY": "k",
                "WEBHOOK_MAX_BODY_BYTES": "64",
                "DATA_ENCRYPTION_KEY": self.key_b64,
            },
        )
        self.assertEqual(status, 413)

    def test_docs_disabled_by_default(self):
        status, _, _ = _asgi_request(callback.app, "GET", "/docs")
        self.assertEqual(status, 404)


class TestAnalyzerAndPipeline(unittest.TestCase):
    def setUp(self):
        self.key_b64 = secure_store.generate_key()
        self.key = secure_store.parse_key(self.key_b64)

    def test_analyzer_reads_encrypted_input_and_secure_deletes(self):
        with tempfile.TemporaryDirectory() as tmp:
            in_path = Path(tmp) / "financial_data.json.enc"
            out_path = Path(tmp) / "eligibility_analysis.json.enc"
            secure_store.write_encrypted_json(in_path, _sample_financial_payload(), key=self.key)

            result = financial_analyzer.analyze_file(
                input_path=in_path,
                output_path=out_path,
                delete_raw_after_analysis=True,
                encrypt_output=True,
                encryption_key=self.key,
            )
            self.assertEqual(result["analysis_status"], "completed")
            self.assertFalse(in_path.exists())
            decrypted_out = secure_store.read_encrypted_json(out_path, key=self.key)
            self.assertEqual(decrypted_out["overall_suitability"], result["overall_suitability"])

    def test_extract_available_vuas_filters_inactive_entries(self):
        import backend.setu.availability as avail_mod

        sample = {
            "accounts": [
                {"aa": "dashboard-aa-preprod", "vua": "9999999999@dashboard-aa-preprod", "status": True},
                {"aa": "finvu", "vua": "9999999999@finvu", "status": True},
                {"aa": "onemoney", "vua": "9999999999", "status": True},
                {"aa": "anumati"},
                {"aa": "disabled", "vua": "9999999999@disabled", "status": False},
            ]
        }
        options = avail_mod.extract_available_vuas(sample)
        self.assertEqual(
            options,
            [
                {"aa": "dashboard-aa-preprod", "vua": "9999999999@dashboard-aa-preprod"},
                {"aa": "finvu", "vua": "9999999999@finvu"},
                {"aa": "onemoney", "vua": "9999999999"},
            ],
        )

    def test_select_vua_from_options_picks_exact_entry(self):
        options = [
            {"aa": "dashboard-aa-preprod", "vua": "9999999999@dashboard-aa-preprod"},
            {"aa": "onemoney", "vua": "9999999999"},
        ]
        choices = iter(["bad", "9", "2"])
        selected = pipeline._select_vua_from_options(options, input_fn=lambda _: next(choices))
        self.assertEqual(selected, "9999999999")

    def test_vua_normalization_appends_default_handle(self):
        import backend.setu.consent as test_consent
        self.assertEqual(test_consent._normalize_vua("9999999999"), "9999999999@dashboard-aa-preprod")
        self.assertEqual(
            test_consent._normalize_vua("9999999999@dashboard-aa-preprod"),
            "9999999999@dashboard-aa-preprod",
        )
        self.assertEqual(
            test_consent._normalize_vua("user@custom-aa"),
            "user@custom-aa",
        )

    def test_full_pipeline_end_to_end_mocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "eligibility_analysis.json"
            audit_path = Path(tmp) / "audit.sqlite3"
            data_enc = Path(tmp) / "financial_data.json.enc"

            consent_statuses = iter([
                {"id": "c-1", "status": "PENDING"},
                {"id": "c-1", "status": "ACTIVE"},
            ])
            session_statuses = iter([
                {"id": "s-1", "status": "PENDING"},
                _sample_financial_payload(),
            ])

            def fake_fetch(**kwargs):
                resp = next(session_statuses)
                self.assertNotIn("data_output_path", kwargs)
                return resp

            with (
                patch.dict(
                    os.environ,
                    {
                        "DATA_ENCRYPTION_KEY": self.key_b64,
                        "SETU_PRODUCT_INSTANCE_ID": "prod-1",
                        "SETU_CLIENT_ID": "cid-test",
                        "SETU_CLIENT_SECRET": "csecret-test",
                        "SETU_ACCESS_TOKEN": "stale-token-should-be-ignored",
                    },
                    clear=False,
                ),
                patch.object(issuer, "PRIVATE", Path(tmp)/"test.enc"),
                patch.object(issuer, "PUBLIC", Path(tmp)/"test.pub"),
                patch("backend.pipeline.cache"),
                patch("backend.storage.repository.cache") as redis_factory,
                patch.object(pipeline, "DATA_FILE", str(data_enc)),
                patch.object(pipeline, "request_access_token", return_value="tok-secret") as mock_tok,
                patch.object(pipeline, "check_account_availability", return_value={"accounts": [
                    {"aa": "dashboard-aa-preprod", "vua": "9999999999@dashboard-aa-preprod", "status": True}
                ]}) as mock_avail,
                patch.object(
                    pipeline,
                    "create_consent",
                    return_value={
                        "id": "c-1",
                        "url": "https://example.invalid/approve",
                        "detail": {"dataRange": {"from": "2026-09-01T00:00:00Z", "to": "2026-11-01T00:00:00Z"}},
                    },
                ) as mock_consent,
                patch.object(pipeline, "check_consent_status", side_effect=lambda **_: next(consent_statuses)),
                patch.object(pipeline, "create_fi_session", return_value={"id": "s-1"}) as mock_sess,
                patch.object(pipeline, "fetch_fi_session_data", side_effect=fake_fetch),
            ):
                issuer.provision()
                cache = redis_factory.return_value
                cache.get.side_effect = lambda name: cache.set.call_args.args[1]
                result = pipeline.run_full_pipeline(
                    vua="9999999999@dashboard-aa-preprod",
                    mobile="9999999999",
                    check_availability=True,
                    output_path=out_path,
                    audit_log_path=audit_path,
                    emit_handoff=True,
                    attestation_path=Path(tmp) / "attestation.json",
                    keep_raw=False,
                    poll_interval=0.0,
                    sleep_fn=lambda _: None,
                )

            cache.delete.assert_called_once()
            self.assertEqual(cache.set.call_args.kwargs, {"ex": 300, "nx": True})
            self.assertNotIn("ACME", cache.set.call_args.args[1])
            mock_tok.assert_called_once()
            mock_avail.assert_called_once()
            mock_consent.assert_called_once()
            mock_sess.assert_called_once()
            self.assertEqual(result["analysis_status"], "completed")
            self.assertIn("zk_handoff", result)
            self.assertTrue(result.get("attestation_verified"))
            self.assertIn("attestation", result)
            self.assertTrue(out_path.exists())
            self.assertFalse(data_enc.exists())
            self.assertTrue(audit_path.exists())
            self.assertNotIn("SALARY CREDIT ACME CORP", out_path.read_text(encoding="utf-8"))
            self.assertNotIn(b"tok-secret", audit_path.read_bytes())
            import sqlite3
            with sqlite3.connect(audit_path) as db:
                events = [x[0] for x in db.execute("SELECT event FROM audit ORDER BY id")]
            db.close()
            self.assertIn("consent_approved", events)
            self.assertIn("raw_cache_cleared", events)
            self.assertIn("attestation_issued", events)

    def test_crypto_zk_attestation_sign_verify_and_tamper_reject(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"DATA_ENCRYPTION_KEY": self.key_b64}), \
             patch.object(issuer,"PRIVATE",Path(tmp)/"issuer.enc"), patch.object(issuer,"PUBLIC",Path(tmp)/"issuer.pub"):
            issuer.provision()
            fixture = json.loads(Path("tests/fixtures/regular_salaried.json").read_text())
            result = financial_analyzer.analyze_financial_data(fixture)
            att = issuer.create_signed_attestation(result)
            self.assertTrue(issuer.verify_signed_attestation(att))
            browser = json.loads(json.dumps(att), parse_float=lambda x: int(float(x)) if float(x).is_integer() else float(x))
            self.assertTrue(issuer.verify_signed_attestation(browser))
            self.assertEqual(len(att["claims"]), 5)
            self.assertTrue(all(c["result"]=="PASS" for c in att["claims"].values()))
            self.assertFalse(issuer.verify_signed_attestation(dict(att, claims={})))
            self.assertFalse(issuer.verify_signed_attestation(att, "different"))
            with patch("crypto_zk.attestation.time.time",return_value=att["expires"]):
                self.assertFalse(issuer.verify_signed_attestation(att))
            result = financial_analyzer.analyze_financial_data(fixture, lender_rules={"minimum_average_monthly_income":60000})
            signed = issuer.create_signed_attestation(result)
            self.assertEqual(signed["claims"]["minimum_income"]["result"], "FAIL")
            self.assertEqual(len(signed["claims"]),1)
            result["metrics"]["average_monthly_income"] = None
            result["rule_details"]["minimum_income"].update(passed=None,status="metric_unavailable")
            self.assertEqual(issuer.create_signed_attestation(result)["claims"]["minimum_income"]["result"],"INSUFFICIENT_DATA")
            issuer.PUBLIC.write_bytes(os.urandom(32))
            self.assertFalse(issuer.verify_signed_attestation(att))

    def test_cache_cleared_on_error(self):
        from backend.storage.repository import process
        cache = Mock()
        cache.get.side_effect = lambda name: cache.set.call_args.args[1]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"DATA_ENCRYPTION_KEY":self.key_b64}), \
             patch("backend.eligibility.financial_analyzer.analyze_financial_data", side_effect=RuntimeError("analysis failed")):
            with self.assertRaisesRegex(RuntimeError, "analysis failed"):
                process({"secret":"raw-record"},None,"test",Path(tmp)/"audit.sqlite3",client=cache)
            self.assertNotIn("raw-record",cache.set.call_args.args[1])
            cache.delete.assert_called_once_with(cache.set.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
