"""Hardened FastAPI webhook receiver for Setu Account Aggregator notifications.

Security controls:
- Fail-closed authentication via HMAC-SHA256 signature (WEBHOOK_SECRET) or
  Bearer / X-Webhook-Token shared secret (WEBHOOK_API_KEY), using constant-time
  comparison. Refuses requests with 503 when no auth secret is configured unless
  WEBHOOK_ALLOW_INSECURE=true is explicitly set for local testing.
- Strict request validation: Content-Type JSON check, bounded body size, and
  JSON object validation.
- Zero-PII logging: never logs raw payloads, account numbers, link references,
  consent/session IDs, or raw error messages.
- Minimized + AES-256-GCM encrypted at-rest storage (setu_webhooks.jsonl.enc).
- OpenAPI docs disabled by default; security headers set on every response.
- Binds to 127.0.0.1 by default (configurable via WEBHOOK_HOST / WEBHOOK_PORT).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request

from backend.storage.encryption import (
    EncryptionKeyError,
    append_encrypted_jsonl,
    redact_identifier,
)

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("setu_webhook")

LOG_FILE = os.getenv("WEBHOOK_LOG_FILE")
if not LOG_FILE or LOG_FILE == "setu_webhooks.jsonl.enc":
    LOG_FILE = "runtime/sessions/setu_webhooks.jsonl.enc"
LOG_AAD = "setu_webhook_event"
DEFAULT_MAX_BODY_BYTES = 65_536
KNOWN_EVENT_TYPES = {"CONSENT_STATUS_UPDATE", "SESSION_STATUS_UPDATE"}

_ENABLE_DOCS = os.getenv("WEBHOOK_ENABLE_DOCS", "false").lower() == "true"

_SECURITY_HEADERS = [
    (b"cache-control", b"no-store"),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
]


class SecurityHeadersMiddleware:
    """Pure ASGI middleware that attaches security headers to every HTTP response."""

    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.asgi_app(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in headers}
                for key, value in _SECURITY_HEADERS:
                    if key not in existing:
                        headers.append((key, value))
                message = {**message, "headers": headers}
            await send(message)

        await self.asgi_app(scope, receive, send_with_headers)


app = FastAPI(
    title="Setu AA Webhook Server",
    docs_url="/docs" if _ENABLE_DOCS else None,
    redoc_url="/redoc" if _ENABLE_DOCS else None,
    openapi_url="/openapi.json" if _ENABLE_DOCS else None,
)
app.add_middleware(SecurityHeadersMiddleware)


def _get_max_body_bytes() -> int:
    raw = os.getenv("WEBHOOK_MAX_BODY_BYTES", str(DEFAULT_MAX_BODY_BYTES))
    try:
        value = int(raw)
        return value if value > 0 else DEFAULT_MAX_BODY_BYTES
    except ValueError:
        return DEFAULT_MAX_BODY_BYTES


def _verify_hmac_signature(raw_body: bytes, secret: str, signature_header: str) -> bool:
    provided = signature_header.strip()
    if provided.lower().startswith("sha256="):
        provided = provided[7:].strip()
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided.lower())


def _extract_bearer_token(auth_header: Optional[str]) -> Optional[str]:
    if not auth_header:
        return None
    parts = auth_header.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def _authenticate_request(request: Request, raw_body: bytes) -> None:
    webhook_secret = os.getenv("WEBHOOK_SECRET", "").strip()
    webhook_api_key = os.getenv("WEBHOOK_API_KEY", "").strip()
    allow_insecure = os.getenv("WEBHOOK_ALLOW_INSECURE", "false").lower() == "true"

    if not webhook_secret and not webhook_api_key:
        if allow_insecure:
            return
        logger.error("Webhook auth secret not configured; rejecting request (fail-closed).")
        raise HTTPException(
            status_code=503,
            detail="Webhook authentication is not configured.",
        )

    if webhook_secret:
        sig_header = (
            request.headers.get("x-webhook-signature")
            or request.headers.get("x-setu-signature")
            or ""
        )
        if sig_header and _verify_hmac_signature(raw_body, webhook_secret, sig_header):
            return

    if webhook_api_key:
        token = (
            request.headers.get("x-webhook-token")
            or _extract_bearer_token(request.headers.get("authorization"))
            or ""
        )
        if token and hmac.compare_digest(webhook_api_key, token):
            return

    logger.warning("Rejected unauthorized webhook request.")
    raise HTTPException(status_code=401, detail="Unauthorized webhook request.")


def minimize_webhook_payload(payload: Dict[str, Any], received_at: str) -> Dict[str, Any]:
    """Strip PII/account identifiers and retain only minimal event metadata."""
    raw_type = payload.get("type")
    event_type = raw_type if raw_type in KNOWN_EVENT_TYPES else "UNKNOWN"
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}

    minimized: Dict[str, Any] = {
        "received_at": received_at,
        "event_type": event_type,
        "success": bool(payload.get("success")),
        "consent_ref": redact_identifier(payload.get("consentId")),
        "has_error": bool(payload.get("error")),
    }

    if event_type == "CONSENT_STATUS_UPDATE":
        minimized["consent_status"] = str(data.get("status")) if data.get("status") is not None else None
        detail = data.get("detail") if isinstance(data.get("detail"), dict) else {}
        accounts = detail.get("accounts") if isinstance(detail.get("accounts"), list) else []
        minimized["linked_account_count"] = len(accounts)

    elif event_type == "SESSION_STATUS_UPDATE":
        minimized["session_ref"] = redact_identifier(payload.get("dataSessionId"))
        minimized["session_status"] = str(data.get("status")) if data.get("status") is not None else None
        fips = data.get("fips") if isinstance(data.get("fips"), list) else []
        fi_statuses: List[str] = []
        account_count = 0
        for fip in fips:
            if not isinstance(fip, dict):
                continue
            accounts = fip.get("accounts") if isinstance(fip.get("accounts"), list) else []
            for account in accounts:
                if not isinstance(account, dict):
                    continue
                account_count += 1
                fi_status = account.get("FIStatus")
                if fi_status is not None:
                    fi_statuses.append(str(fi_status))
        minimized["fip_count"] = len(fips)
        minimized["account_count"] = account_count
        minimized["fi_statuses"] = sorted(set(fi_statuses))

    return minimized


@app.get("/")
async def health() -> Dict[str, str]:
    return {"status": "running"}


@app.post("/")
async def receive_setu_notification(request: Request) -> Dict[str, bool]:
    content_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(status_code=415, detail="Content-Type must be application/json.")

    max_bytes = _get_max_body_bytes()
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > max_bytes:
                raise HTTPException(status_code=413, detail="Payload too large.")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Content-Length header.")

    raw_body = await request.body()
    if len(raw_body) > max_bytes:
        raise HTTPException(status_code=413, detail="Payload too large.")

    _authenticate_request(request, raw_body)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid JSON payload.")

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="JSON payload must be an object.")

    timestamp = datetime.now(timezone.utc).isoformat()
    minimized = minimize_webhook_payload(payload, received_at=timestamp)

    try:
        append_encrypted_jsonl(LOG_FILE, minimized, aad=LOG_AAD)
        if minimized.get("consent_status") in {"ACTIVE", "REVOKED", "EXPIRED", "REJECTED", "PAUSED"}:
            from backend.storage.repository import audit
            audit(minimized["consent_ref"], "webhook_consent_" + minimized["consent_status"].lower())
    except EncryptionKeyError:
        logger.error("Encryption key not configured; refusing to store webhook event.")
        raise HTTPException(status_code=503, detail="Secure storage is not configured.")
    except OSError:
        logger.error("Failed to persist encrypted webhook event.")
        raise HTTPException(status_code=500, detail="Unable to persist notification.")

    logger.info(
        "Webhook processed: event=%s success=%s consent_ref=%s has_error=%s",
        minimized["event_type"],
        minimized["success"],
        minimized["consent_ref"],
        minimized["has_error"],
    )

    return {"success": True}


if __name__ == "__main__":
    import uvicorn

    host = os.getenv("WEBHOOK_HOST", "127.0.0.1")
    port = int(os.getenv("WEBHOOK_PORT", "8000"))
    uvicorn.run(app, host=host, port=port, access_log=False)
