"""Browser-driven Setu sandbox. Only the opaque flow handle leaves this service."""
import json
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from requests import RequestException

from crypto_zk.attestation import verify_signed_attestation
from backend.workflow import (evaluate, TERMINAL_CONSENT_FAILURES,
                              TERMINAL_SESSION_FAILURES, TERMINAL_SESSION_SUCCESS)
from backend.policies import policies
from backend.storage.repository import database
from backend.setu.authentication import request_access_token
from backend.setu.availability import check_account_availability, extract_available_vuas
from backend.setu.consent import create_consent
from backend.setu.consent_status import check_consent_status
from backend.setu.financial_fetch import (create_fi_session, fetch_fi_session_data,
                                         retrieval_status, linked_refs)
from backend.storage.encryption import encrypt_json, decrypt_json, redact_identifier
from backend.storage.repository import cache, DB, audit

load_dotenv()
router = APIRouter()


@router.get("/apply")
def borrower():
    return FileResponse(Path(__file__).resolve().parents[2] / "frontend" / "apply.html")


def local(request: Request):
    if (request.headers.get("origin") != str(request.base_url).rstrip("/")
            or request.headers.get("x-mdlev") != "browser"):
        raise HTTPException(403, "Use the local borrower page.")


class Lookup(BaseModel):
    mobile: str = Field(pattern=r"^[6-9][0-9]{9}$")
    policy: str
    saafe: bool = False


class Step(BaseModel):
    handle: str = Field(pattern=r"^[a-f0-9]{64}$")
    recheck: bool = False
    choice: int | None = Field(None, ge=0)


def store(client, name, state):
    client.set(name, json.dumps(encrypt_json(state, aad=name)), ex=1200)


def public(state):
    stage = state["stage"]
    response = dict(stage=stage, policy=state["policy"])
    if stage == "select":
        response["options"] = [item["aa"] for item in state["options"]]
    if stage == "approval":
        response["url"] = state["url"]
    if stage == "ready":
        response["application"] = state["id"]
    if stage == "failed":
        response["message"] = state["message"]
        if state.get("recheck"):
            response["recheck"] = True
            response["trace"] = state.get("trace")
    return response


@router.post("/flow/discover", dependencies=[Depends(local)])
def discover(data: Lookup):
    if data.policy not in policies():
        raise HTTPException(400, "Choose a lender policy.")
    try:
        client = cache()
        client.ping()
        token = request_access_token() if os.getenv("SETU_CLIENT_SECRET") else os.getenv("SETU_ACCESS_TOKEN")
        options = extract_available_vuas(check_account_availability(data.mobile, token=token, output_path=None))
        if data.saafe:
            options = [dict(aa="Saafe AA (existing @saafe-interop)", vua=data.mobile+"@saafe-interop")]
        if not options:
            raise HTTPException(404, "No active aggregators found for this sandbox number.")
        handle = secrets.token_hex(32)
        state = dict(id=uuid4().hex, stage="select", policy=data.policy, options=options, token=token)
        store(client, "mdlev:web:"+handle, state)
        audit(state["id"], "application_started")
        return dict(public(state), handle=handle)
    except RedisError:
        raise HTTPException(503, "Redis is unavailable. Start the local cache.")
    except (RequestException, RuntimeError, ValueError):
        raise HTTPException(502, "Discovery failed. Check Setu credentials and the sandbox number.")


def advance(state, choice):
    app, token = state["id"], state["token"]
    stage = state["stage"]
    if stage == "select":
        if choice is None:
            return
        if choice >= len(state["options"]):
            raise HTTPException(400, "Choose an available aggregator.")
        consent = create_consent(vua=state["options"][choice]["vua"], preserve_vua=True,
                                 token=token, output_path=None)
        url = urlsplit(consent["url"])
        if url.scheme != "https" or not (url.hostname or "").endswith(".setu.co"):
            raise ValueError("Unexpected consent host")
        state.update(stage="approval", consent=consent["id"], url=consent["url"],
                     dates=consent["detail"]["dataRange"], next_poll=time.time()+4)
        state.pop("options")
        audit(app, "consent_requested", consent_ref=redact_identifier(state["consent"]))
        return
    if time.time() < state.get("next_poll", 0):
        return
    if stage == "approval":
        active = check_consent_status(state["consent"], token=token, output_path=None)
        status = active["status"].upper()
        if status in TERMINAL_CONSENT_FAILURES:
            reason = active.get("error") or active.get("errorCode") or active.get("reason")
            code = reason.get("code") if isinstance(reason, dict) else reason
            safe = code if isinstance(code, str) and re.fullmatch(r"[A-Za-z_]{3,48}", code) else None
            if status == "REJECTED":
                trace = active.get("traceId")
                state.update(recheck=True, trace=trace if isinstance(trace,str) and
                             re.fullmatch(r"[A-Za-z0-9-]{8,100}",trace) else None)
            audit(app, "consent_"+status.lower(), provider_code=safe)
            state.update(stage="failed", message="Setu reported consent "+status.lower()+
                         (" ("+safe+")" if safe else "")+". No financial data was requested.")
            return
        if status != "ACTIVE":
            state["next_poll"] = time.time()+4
            return
        if active["id"] != state["consent"]:
            raise ValueError("Consent mismatch")
        audit(app, "consent_approved")
        session = create_fi_session(state["consent"], state["dates"], token=token, output_path=None)
        state.update(stage="fetch", session=session["id"], refs=list(linked_refs(active)),
                     next_poll=time.time()+2, deadline=time.time()+300)
        state.pop("url")
        audit(app, "session_created")
        return
    if stage == "fetch":
        payload = fetch_fi_session_data(state["session"], token=token)
        status = retrieval_status(payload, set(state["refs"]))
        if status in TERMINAL_SESSION_FAILURES:
            raise ValueError("FI session failed")
        if status not in TERMINAL_SESSION_SUCCESS:
            if time.time() > state["deadline"]:
                state.update(stage="failed", message="Setu did not return data within five minutes.")
                audit(app, "session_timeout")
            state["next_poll"] = time.time()+12
            return
        if payload.get("consentId") != state["consent"]:
            raise ValueError("Consent mismatch")
        audit(app, "financial_data_fetched")
        result = evaluate(payload, policies()[state["policy"]], app, "Setu sandbox", DB)
        if "attestation" not in result:
            raise ValueError("No usable financial data")
        state.update(stage="ready", credential=result["attestation"])


@router.post("/flow/step", dependencies=[Depends(local)])
def step(data: Step):
    name = "mdlev:web:"+data.handle
    try:
        client = cache()
        lock = client.lock(name+":lock", timeout=100, blocking_timeout=2)
        if not lock.acquire():
            raise HTTPException(409, "Request in progress. Check again shortly.")
        try:
            raw = client.get(name)
            if not raw:
                raise HTTPException(410, "This application expired. Start again.")
            state = decrypt_json(json.loads(raw), aad=name)
            if data.recheck and state.get("recheck"):
                state.update(stage="approval", next_poll=0)
                for key in ("recheck", "message", "trace"):
                    state.pop(key, None)
            if state["stage"] not in ("failed", "ready"):
                try:
                    advance(state, data.choice)
                except (RequestException, RuntimeError, ValueError, KeyError, OSError) as err:
                    audit(state["id"], "processing_failed", stage=state["stage"])
                    message = "Setu could not finish this step. Start again or try another aggregator."
                    if "InteropUnavailable" in str(err):
                        message = "This aggregator cannot reach the bank. Choose another route."
                    state.update(stage="failed", message=message)
                if state["stage"] in ("failed", "ready") and not state.get("recheck"):
                    state = {k:state[k] for k in ("id","policy","stage","credential","message") if k in state}
                store(client, name, state)
            return public(state)
        finally:
            lock.release()
    except RedisError:
        raise HTTPException(503, "Redis is unavailable. Check the cache and retry.")


@router.post("/flow/share", dependencies=[Depends(local)])
def share(data: Step):
    name = "mdlev:web:"+data.handle
    client = cache()
    raw = client.get(name)
    if not raw:
        raise HTTPException(410, "Application expired.")
    state = decrypt_json(json.loads(raw), aad=name)
    if state["stage"] != "ready" or not verify_signed_attestation(state["credential"], state["id"]):
        raise HTTPException(409, "No valid credential for this application.")
    credential = state["credential"]
    with database() as db:
        db.execute("CREATE TABLE IF NOT EXISTS inbox(application TEXT PRIMARY KEY, credential TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO inbox VALUES (?,?)", (state["id"], json.dumps(credential)))
    audit(state["id"], "claims_disclosed", fields_shared=list(credential["claims"]))
    return {"shared": True, "application": state["id"]}
