"""Synthetic Setu Account Aggregator test fixtures for Elamaran's MDLEV module.

All identifiers, account references, amounts, and narrations in this file are
100% synthetic and exist exclusively for automated unit testing.
Never place real customer banking data in this module.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List


def _make_setu_v2_payload(
    accounts: List[Dict[str, Any]],
    session_id: str = "SYNTH-SESSION-001",
    status: str = "COMPLETED",
) -> Dict[str, Any]:
    """Wrap synthetic account objects inside a Setu AA v2 session response envelope."""
    return {
        "id": session_id,
        "status": status,
        "fips": [
            {
                "fipId": "SYNTH-FIP-01",
                "fipName": "Synthetic Test Bank",
                "accounts": accounts,
            }
        ],
    }


def _make_account(
    ref: str,
    txns: List[Dict[str, Any]],
    current_balance: str | None = "25000.00",
    opening_balance: str | None = None,
    account_type: str = "SAVINGS",
    currency: str = "INR",
) -> Dict[str, Any]:
    summary: Dict[str, Any] = {"type": account_type, "currency": currency}
    if current_balance is not None:
        summary["currentBalance"] = current_balance
        summary["balanceDateTime"] = "2026-11-30T23:59:59Z"
    if opening_balance is not None:
        summary["openingBalance"] = opening_balance

    return {
        "linkRefNumber": f"SYNTH-LINK-{ref}",
        "maskedAccNumber": f"XXXXXX{ref[-4:].zfill(4)}",
        "type": account_type,
        "currency": currency,
        "summary": summary,
        "transactions": {
            "startDate": "2026-09-01T00:00:00Z",
            "endDate": "2026-11-30T23:59:59Z",
            "transaction": txns,
        },
    }


def _txn(
    txn_id: str,
    date: str,
    action: str,
    amount: str,
    narration: str,
    running_balance: str | None = None,
    reference: str = "",
    category: str = "",
    error_code: str = "",
    rail: str = "NEFT",
) -> Dict[str, Any]:
    record: Dict[str, Any] = {
        "txnId": txn_id,
        "action": action,
        "type": rail,
        "amount": amount,
        "transactionTimestamp": f"{date}T10:00:00Z",
        "valueDate": date,
        "narration": narration,
    }
    if running_balance is not None:
        record["currentBalance"] = running_balance
    if reference:
        record["reference"] = reference
    if category:
        record["category"] = category
    if error_code:
        record["errorCode"] = error_code
    return record


def scenario_regular_salaried() -> Dict[str, Any]:
    """Case 1: Regular monthly salary, manageable EMI, zero NSF, healthy balance."""
    txns = [
        # Month 1 (Sep 2026): Salary 50,000 + Refund 2,000 (not income) + EMI 12,000
        _txn("S1-01", "2026-09-01", "CREDIT", "50000.00", "NEFT/SALARY/SYNTH CORP", "65000.00", "SYN-SAL-SEP"),
        _txn("S1-02", "2026-09-05", "CREDIT", "2000.00", "UPI/AMAZON REFUND ORDER 111", "67000.00", "SYN-REF-01"),
        _txn("S1-03", "2026-09-10", "DEBIT", "12000.00", "NACH/HOME LOAN EMI/SYNTH HFC", "55000.00", "SYN-EMI-SEP", rail="NACH"),
        _txn("S1-04", "2026-09-20", "DEBIT", "18000.00", "UPI/RENT AND UTILITIES", "37000.00", "SYN-EXP-SEP", rail="UPI"),
        # Month 2 (Oct 2026): Salary 50,000 + Cashback 500 (not income) + EMI 12,000
        _txn("S1-05", "2026-10-01", "CREDIT", "50000.00", "NEFT/SALARY/SYNTH CORP", "87000.00", "SYN-SAL-OCT"),
        _txn("S1-06", "2026-10-08", "CREDIT", "500.00", "UPI/CASHBACK REWARD", "87500.00", "SYN-CB-01", rail="UPI"),
        _txn("S1-07", "2026-10-10", "DEBIT", "12000.00", "NACH/HOME LOAN EMI/SYNTH HFC", "75500.00", "SYN-EMI-OCT", rail="NACH"),
        _txn("S1-08", "2026-10-22", "DEBIT", "20000.00", "UPI/GROCERIES AND LIVING", "55500.00", "SYN-EXP-OCT", rail="UPI"),
        # Month 3 (Nov 2026): Salary 50,000 + Self transfer 10,000 (not income) + EMI 12,000
        _txn("S1-09", "2026-11-01", "CREDIT", "50000.00", "NEFT/SALARY/SYNTH CORP", "105500.00", "SYN-SAL-NOV"),
        _txn("S1-10", "2026-11-04", "CREDIT", "10000.00", "IMPS/SELF TRANSFER OWN ACCOUNT", "115500.00", "SYN-SELF-01", rail="IMPS"),
        _txn("S1-11", "2026-11-10", "DEBIT", "12000.00", "NACH/HOME LOAN EMI/SYNTH HFC", "103500.00", "SYN-EMI-NOV", rail="NACH"),
        _txn("S1-12", "2026-11-25", "DEBIT", "15000.00", "UPI/HOUSEHOLD EXPENSES", "88500.00", "SYN-EXP-NOV", rail="UPI"),
    ]
    return _make_setu_v2_payload([_make_account("1001", txns, current_balance="88500.00")], "SYNTH-REG-SAL")


def scenario_irregular_income() -> Dict[str, Any]:
    """Case 2: Freelancer with sharp income fluctuations across 3 months (0 in Oct)."""
    txns = [
        _txn("S2-01", "2026-09-04", "CREDIT", "60000.00", "NEFT/FREELANCE CONSULTING INVOICE 101", "72000.00"),
        _txn("S2-02", "2026-09-12", "DEBIT", "10000.00", "UPI/OFFICE RENT", "62000.00", rail="UPI"),
        _txn("S2-03", "2026-10-15", "DEBIT", "12000.00", "UPI/HOUSEHOLD EXPENSES", "50000.00", rail="UPI"),
        _txn("S2-04", "2026-10-19", "CREDIT", "5000.00", "UPI/LOAN DISBURSEMENT REFUND", "55000.00", rail="UPI"),
        _txn("S2-05", "2026-11-08", "CREDIT", "15000.00", "NEFT/CONSULTING RETAINER PAYOUT", "70000.00"),
    ]
    return _make_setu_v2_payload([_make_account("1002", txns, current_balance="70000.00")], "SYNTH-IRREG")


def scenario_high_emi() -> Dict[str, Any]:
    """Case 3: Borrower with high EMI obligations (>50% of income)."""
    txns = [
        _txn("S3-01", "2026-09-01", "CREDIT", "40000.00", "NEFT/SALARY/SYNTH TECH", "50000.00"),
        _txn("S3-02", "2026-09-05", "DEBIT", "15000.00", "NACH/PERSONAL LOAN EMI", "35000.00", rail="NACH"),
        _txn("S3-03", "2026-09-07", "DEBIT", "9000.00", "ECS/CAR LOAN EMI", "26000.00", rail="ECS"),
        _txn("S3-04", "2026-10-01", "CREDIT", "40000.00", "NEFT/SALARY/SYNTH TECH", "66000.00"),
        _txn("S3-05", "2026-10-05", "DEBIT", "15000.00", "NACH/PERSONAL LOAN EMI", "51000.00", rail="NACH"),
        _txn("S3-06", "2026-10-07", "DEBIT", "9000.00", "ECS/CAR LOAN EMI", "42000.00", rail="ECS"),
        _txn("S3-07", "2026-11-01", "CREDIT", "40000.00", "NEFT/SALARY/SYNTH TECH", "82000.00"),
        _txn("S3-08", "2026-11-05", "DEBIT", "15000.00", "NACH/PERSONAL LOAN EMI", "67000.00", rail="NACH"),
        _txn("S3-09", "2026-11-07", "DEBIT", "9000.00", "ECS/CAR LOAN EMI", "58000.00", rail="ECS"),
    ]
    return _make_setu_v2_payload([_make_account("1003", txns, current_balance="58000.00")], "SYNTH-HIGH-EMI")


def scenario_multiple_nsf_with_duplicates() -> Dict[str, Any]:
    """Case 4: 3 unique NSF events where 1 bounce has a paired fee charge (must not double-count)."""
    txns = [
        _txn("S4-01", "2026-09-01", "CREDIT", "35000.00", "NEFT/SALARY/SYNTH LTD", "36000.00"),
        # Event 1: Cheque bounce + paired return charge sharing reference CHQ900112
        _txn("S4-02", "2026-09-12", "DEBIT", "10000.00", "I/W CHQ RETURN CHQ900112 INSUFFICIENT FUNDS", "26000.00", reference="CHQ900112"),
        _txn("S4-03", "2026-09-12", "DEBIT", "590.00", "CHQ BOUNCE CHARGE CHQ900112", "25410.00", reference="CHQ900112-CHG"),
        # Event 2: NACH return with errorCode R01 + exact duplicate record
        _txn("S4-04", "2026-10-08", "DEBIT", "450.00", "NACH RETURN FEE", "24960.00", reference="NACH7788", error_code="R01"),
        _txn("S4-04", "2026-10-08", "DEBIT", "450.00", "NACH RETURN FEE", "24960.00", reference="NACH7788", error_code="R01"),
        # Event 3: Standalone ECS failure in November
        _txn("S4-05", "2026-11-01", "CREDIT", "35000.00", "NEFT/SALARY/SYNTH LTD", "59960.00"),
        _txn("S4-06", "2026-11-11", "DEBIT", "500.00", "ECS AUTO DEBIT FAILED NSF", "59460.00", reference="ECS3344"),
    ]
    return _make_setu_v2_payload([_make_account("1004", txns, current_balance="59460.00")], "SYNTH-NSF")


def scenario_low_balance() -> Dict[str, Any]:
    """Case 5: Steady salary and low EMI, but account dips to ₹1,250.50."""
    txns = [
        _txn("S5-01", "2026-09-01", "CREDIT", "32000.00", "NEFT/SALARY/SYNTH CORP", "33000.00"),
        _txn("S5-02", "2026-09-15", "DEBIT", "31749.50", "UPI/MEDICAL AND RENT PAYMENT", "1250.50", rail="UPI"),
        _txn("S5-03", "2026-10-01", "CREDIT", "32000.00", "NEFT/SALARY/SYNTH CORP", "33250.50"),
        _txn("S5-04", "2026-10-12", "DEBIT", "5000.00", "NACH/PERSONAL LOAN EMI", "28250.50", rail="NACH"),
        _txn("S5-05", "2026-11-01", "CREDIT", "32000.00", "NEFT/SALARY/SYNTH CORP", "60250.50"),
        _txn("S5-06", "2026-11-12", "DEBIT", "5000.00", "NACH/PERSONAL LOAN EMI", "55250.50", rail="NACH"),
    ]
    return _make_setu_v2_payload([_make_account("1005", txns, current_balance="55250.50")], "SYNTH-LOW-BAL")


def scenario_missing_descriptions() -> Dict[str, Any]:
    """Case 6: All transaction descriptions and category codes are blank."""
    txns = [
        _txn("S6-01", "2026-09-01", "CREDIT", "40000.00", "", "45000.00"),
        _txn("S6-02", "2026-09-10", "DEBIT", "10000.00", "", "35000.00"),
        _txn("S6-03", "2026-10-01", "CREDIT", "40000.00", "", "75000.00"),
        _txn("S6-04", "2026-10-10", "DEBIT", "10000.00", "", "65000.00"),
    ]
    return _make_setu_v2_payload([_make_account("1006", txns, current_balance="65000.00")], "SYNTH-NO-DESC")


def scenario_missing_balances() -> Dict[str, Any]:
    """Case 7: Neither running balances, opening balance, nor summary balance are provided."""
    txns = [
        _txn("S7-01", "2026-09-01", "CREDIT", "45000.00", "NEFT/SALARY/SYNTH CORP", running_balance=None),
        _txn("S7-02", "2026-09-10", "DEBIT", "9000.00", "NACH/HOME LOAN EMI", running_balance=None),
        _txn("S7-03", "2026-10-01", "CREDIT", "45000.00", "NEFT/SALARY/SYNTH CORP", running_balance=None),
        _txn("S7-04", "2026-10-10", "DEBIT", "9000.00", "NACH/HOME LOAN EMI", running_balance=None),
    ]
    return _make_setu_v2_payload([_make_account("1007", txns, current_balance=None)], "SYNTH-NO-BAL")


def scenario_multiple_accounts() -> Dict[str, Any]:
    """Case 9: Two linked bank accounts across two FIPs (combined income, EMI, NSF, lowest balance)."""
    acc1_txns = [
        _txn("M1-01", "2026-09-01", "CREDIT", "40000.00", "NEFT/SALARY/SYNTH EMPLOYER", "48000.00"),
        _txn("M1-02", "2026-10-01", "CREDIT", "40000.00", "NEFT/SALARY/SYNTH EMPLOYER", "88000.00"),
        _txn("M1-03", "2026-10-20", "DEBIT", "8000.00", "UPI/GROCERIES", "80000.00", rail="UPI"),
    ]
    acc2_txns = [
        _txn("M2-01", "2026-09-05", "CREDIT", "10000.00", "NEFT/RENTAL INCOME RECEIVED", "16000.00"),
        _txn("M2-02", "2026-09-10", "DEBIT", "10000.00", "NACH/AUTO LOAN EMI", "6000.00", rail="NACH"),
        _txn("M2-03", "2026-10-05", "CREDIT", "10000.00", "NEFT/RENTAL INCOME RECEIVED", "16000.00"),
        _txn("M2-04", "2026-10-10", "DEBIT", "10000.00", "NACH/AUTO LOAN EMI", "6000.00", rail="NACH"),
        _txn("M2-05", "2026-10-12", "DEBIT", "2500.00", "UPI/UTILITY BILL", "3500.00", rail="UPI"),
    ]
    return {
        "id": "SYNTH-MULTI-ACCT",
        "status": "COMPLETED",
        "fips": [
            {
                "fipId": "SYNTH-BANK-A",
                "accounts": [_make_account("2001", acc1_txns, current_balance="80000.00")],
            },
            {
                "fipId": "SYNTH-BANK-B",
                "accounts": [_make_account("2002", acc2_txns, current_balance="3500.00")],
            },
        ],
    }


def scenario_invalid_records() -> Dict[str, Any]:
    """Case 10: Mix of valid and malformed/incomplete transaction entries."""
    txns: List[Any] = [
        _txn("I1-01", "2026-09-01", "CREDIT", "30000.00", "NEFT/SALARY/SYNTH CO", "35000.00"),
        {"txnId": "BAD-DATE", "action": "CREDIT", "amount": "9000.00", "transactionTimestamp": "not-a-date", "narration": "SALARY"},
        {"txnId": "BAD-AMT", "action": "DEBIT", "amount": "invalid", "transactionTimestamp": "2026-09-05T10:00:00Z", "narration": "EMI"},
        {"txnId": "NEG-AMT", "action": "DEBIT", "amount": "-500.00", "transactionTimestamp": "2026-09-06T10:00:00Z", "narration": "TEST"},
        {"txnId": "NO-TYPE", "amount": "1200.00", "transactionTimestamp": "2026-09-07T10:00:00Z", "narration": "UNKNOWN"},
        "corrupted-string-entry",
        _txn("I1-02", "2026-10-01", "CREDIT", "30000.00", "NEFT/SALARY/SYNTH CO", "65000.00"),
        _txn("I1-03", "2026-10-10", "DEBIT", "6000.00", "NACH/PERSONAL LOAN EMI", "59000.00"),
    ]
    return _make_setu_v2_payload([_make_account("1010", txns, current_balance="59000.00")], "SYNTH-INVALID")


def scenario_opening_balance_reconstruction() -> Dict[str, Any]:
    """Bonus: Missing running balances but explicit opening balance and clean sequence."""
    txns = [
        _txn("O1-01", "2026-09-01", "CREDIT", "30000.00", "NEFT/SALARY/SYNTH CO", running_balance=None),
        _txn("O1-02", "2026-09-05", "DEBIT", "32000.00", "UPI/BIG EXPENSE", running_balance=None, rail="UPI"),
        _txn("O1-03", "2026-10-01", "CREDIT", "30000.00", "NEFT/SALARY/SYNTH CO", running_balance=None),
    ]
    # Opening balance = 10,000 -> +30,000 = 40,000 -> -32,000 = 8,000 -> +30,000 = 38,000
    return _make_setu_v2_payload(
        [_make_account("1011", txns, current_balance=None, opening_balance="10000.00")],
        "SYNTH-OPEN-BAL",
    )


def all_scenarios() -> Dict[str, Dict[str, Any]]:
    return {
        "regular_salaried": scenario_regular_salaried(),
        "irregular_income": scenario_irregular_income(),
        "high_emi": scenario_high_emi(),
        "multiple_nsf": scenario_multiple_nsf_with_duplicates(),
        "low_balance": scenario_low_balance(),
        "missing_descriptions": scenario_missing_descriptions(),
        "missing_balances": scenario_missing_balances(),
        "multiple_accounts": scenario_multiple_accounts(),
        "invalid_records": scenario_invalid_records(),
        "opening_balance_reconstruction": scenario_opening_balance_reconstruction(),
    }


def write_fixtures(output_dir: str | Path) -> List[Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    for name, payload in all_scenarios().items():
        path = out / f"{name}.json"
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        written.append(path)
    empty_path = out / "empty_file.json"
    empty_path.write_text("", encoding="utf-8")
    written.append(empty_path)
    return written


if __name__ == "__main__":
    fixtures_dir = Path(__file__).parent / "fixtures"
    files = write_fixtures(fixtures_dir)
    print(f"Generated {len(files)} synthetic fixture files in {fixtures_dir}")
