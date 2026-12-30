"""Bounded financial cache and minimized, application-scoped audit trail."""
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

import redis
from backend.storage.encryption import decrypt_json, encrypt_json

DB = "runtime/database/mdlev.sqlite3"


@contextmanager
def database(path=DB):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS audit(
            id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
            application TEXT, event TEXT NOT NULL, detail TEXT NOT NULL)""")
        yield db


def audit(app, event, path=DB, **detail):
    with database(path) as db:
        db.execute("INSERT INTO audit(application,event,detail) VALUES (?,?,?)",
                   (app, event, json.dumps(detail, allow_nan=False)))


def cache():
    return redis.Redis.from_url(os.getenv("REDIS_URL", "redis://127.0.0.1:16379/0"),
                                socket_timeout=4, socket_connect_timeout=4)


def process(payload, rules, app, path=DB, *, client=None):
    from backend.eligibility.financial_analyzer import analyze_financial_data
    client = client if client is not None else cache()
    name = "mdlev:fi:" + uuid4().hex
    envelope = json.dumps(encrypt_json(payload, aad=name))
    if not client.set(name, envelope, nx=True, ex=300):
        raise RuntimeError("Financial cache write failed")
    try:
        audit(app, "financial_data_cached", path, ttl_seconds=300)
        stored = client.get(name)
        if stored is None:
            raise RuntimeError("Financial data expired before processing")
        result = analyze_financial_data(decrypt_json(json.loads(stored), aad=name), lender_rules=rules)
        audit(app, "eligibility_computed", path, status=result["analysis_status"])
        return result
    finally:
        client.delete(name)
        audit(app, "raw_cache_cleared", path)
