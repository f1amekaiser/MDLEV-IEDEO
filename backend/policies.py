"""Named, immutable policies for the single-verifier sandbox."""
import json
import sqlite3
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.eligibility.lender_rules import ILLUSTRATIVE_PRESETS, evaluate_lender_rules, load_lender_rules
from backend.storage.repository import database

router = APIRouter()


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    profile_name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9 _-]{1,47}$")
    minimum_average_monthly_income: int | None = Field(None, ge=0, le=10**10)
    minimum_income_consistency: int | None = Field(None, ge=0, le=100)
    maximum_emi_to_income_ratio: int | None = Field(None, ge=0, le=100)
    emi_ratio_operator: Literal["<", "<="] = "<"
    maximum_nsf_count: int | None = Field(None, ge=0, le=10000)
    minimum_account_balance: int | None = Field(None, ge=0, le=10**10)

    @model_validator(mode="after")
    def valid(self):
        if self.profile_name.strip() != self.profile_name:
            raise ValueError("Remove spaces at the ends of the name.")
        if not any(isinstance(v, int) for v in self.model_dump().values()):
            raise ValueError("Enable at least one rule.")
        return self


def setup(db):
    db.execute("CREATE TABLE IF NOT EXISTS policies(name TEXT PRIMARY KEY COLLATE NOCASE, rules TEXT NOT NULL)")


@router.get("/policies")
def policies():
    with database() as db:
        setup(db)
        result = {name: config.to_dict() for name, config in ILLUSTRATIVE_PRESETS.items()}
        result.update({k:json.loads(v) for k,v in db.execute("SELECT name,rules FROM policies ORDER BY rowid")})
        return result


@router.post("/verifier/policies", status_code=201)
def publish(policy: Policy):
    if policy.profile_name.lower() in ILLUSTRATIVE_PRESETS:
        raise HTTPException(409, "Choose a different policy name.")
    try:
        with database() as db:
            setup(db)
            db.execute("INSERT INTO policies VALUES (?,?)", (policy.profile_name, policy.model_dump_json()))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "That name already exists. Use a new version name.")
    return policy


def matches(credential, name):
    config = policies().get(name)
    if not config or credential["policy"] != name:
        return False
    details = evaluate_lender_rules({}, load_lender_rules(config))["rule_details"]
    expected = {k:(r["operator"],r["threshold"]) for k,r in details.items() if r["status"]!="disabled"}
    actual = {k:(r["operator"],r["threshold"]) for k,r in credential["claims"].items()}
    return actual == expected

