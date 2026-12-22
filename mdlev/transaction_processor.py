"""Financial transaction processing for Setu Account Aggregator JSON payloads.

Part of Elamaran's module for Minimal-Disclosure Loan Eligibility Verification (MDLEV).
Parses Setu AA v2 / ReBIT deposit responses without mutating the source data,
classifies transactions conservatively, deduplicates records and NSF events,
and uses Pandas when installed (with an equivalent pure-Python fallback).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple
import xml.etree.ElementTree as ET

try:
    import pandas as pd  # type: ignore

    HAS_PANDAS = True
except ImportError:  # pragma: no cover - exercised only when pandas is absent
    pd = None  # type: ignore
    HAS_PANDAS = False

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Classification patterns (conservative by design: never treat every credit
# as income, and never expose raw narrations in analysis output or logs).
# ---------------------------------------------------------------------------

NON_INCOME_CREDIT_PATTERNS = re.compile(
    r"\b("
    r"refund|reversal|reversed|rev\b|chargeback|cashback|reward|voucher|"
    r"self[\s/_-]*transfer|own[\s/_-]*account|internal[\s/_-]*transfer|"
    r"fund[\s/_-]*transfer[\s/_-]*self|loan[\s/_-]*disburs|disbursement|"
    r"chq[\s/_-]*ret|cheque[\s/_-]*return|bounce[\s/_-]*rev|fee[\s/_-]*waiver|"
    r"failed[\s/_-]*(?:upi|txn|imps|neft|rtgs|debit)|auto[\s/_-]*reversal|"
    r"merchant[\s/_-]*refund|amazon[\s/_-]*refund|flipkart[\s/_-]*refund|"
    r"swiggy[\s/_-]*refund|zomato[\s/_-]*refund|redeem|redemption|fd[\s/_-]*matur|"
    r"fd[\s/_-]*closure|rd[\s/_-]*closure|sweep[\s/_-]*in"
    r")\b",
    re.IGNORECASE,
)

INCOME_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    (
        "SALARY",
        re.compile(
            r"\b(salary|sal\b|payroll|stipend|wages?|monthly[\s/_-]*pay|net[\s/_-]*pay|ctc|sal[\s/_-]*cr)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "PENSION",
        re.compile(r"\b(pension|annuity|epfo|pf[\s/_-]*pension)\b", re.IGNORECASE),
    ),
    (
        "FREELANCE_CONSULTING",
        re.compile(
            r"\b(freelanc|consult(?:ing|ancy)|retainer|honorarium|invoice[\s/_-]*(?:pay|settlement)|professional[\s/_-]*fee|creator[\s/_-]*payout)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "RENTAL_INCOME",
        re.compile(r"\b(rent(?:al)?[\s/_-]*(?:income|received|credit|cr)|lease[\s/_-]*rent)\b", re.IGNORECASE),
    ),
    (
        "BUSINESS_REVENUE",
        re.compile(
            r"\b(merchant[\s/_-]*settlement|razorpay[\s/_-]*payout|stripe[\s/_-]*payout|business[\s/_-]*receipt|sales[\s/_-]*settlement)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "INTEREST_DIVIDEND",
        re.compile(r"\b(dividend|interest[\s/_-]*(?:credit|cr|paid)|int\.?pd|sb[\s/_-]*int)\b", re.IGNORECASE),
    ),
]

INCOME_METADATA_CATEGORIES = {
    "SALARY": "SALARY",
    "PAYROLL": "SALARY",
    "INCOME": "INCOME_OTHER",
    "WAGES": "SALARY",
    "PENSION": "PENSION",
    "FREELANCE": "FREELANCE_CONSULTING",
    "RENT_INCOME": "RENTAL_INCOME",
    "DIVIDEND": "INTEREST_DIVIDEND",
    "INTEREST": "INTEREST_DIVIDEND",
}

NSF_PATTERNS = re.compile(
    r"("
    r"\bnsf\b|"
    r"non[\s/_-]*sufficient[\s/_-]*funds?|"
    r"insufficient[\s/_-]*(?:funds?|bal(?:ance)?)|"
    r"cheque[\s/_-]*(?:bounce|return|dishonou?r|ret\b)|"
    r"chq[\s/_-]*(?:bounce|return|dishonou?r|ret\b)|"
    r"i/?w[\s/_-]*chq[\s/_-]*ret|"
    r"o/?w[\s/_-]*chq[\s/_-]*ret|"
    r"(?:ecs|nach|ach|si|mandate|auto[\s/_-]*debit)[\s/_-]*(?:return|ret\b|bounce|fail(?:ed|ure)?|reject(?:ed)?|dishonou?r)|"
    r"bounce[\s/_-]*(?:chg|charge|fee|penalt)|"
    r"return[\s/_-]*(?:chg|charge|fee|penalt)|"
    r"unpaid[\s/_-]*(?:chq|cheque|ecs|nach)|"
    r"dishonou?r(?:ed)?"
    r")",
    re.IGNORECASE,
)

NSF_METADATA_CODES = {
    "NSF",
    "BOUNCE",
    "CHQ_RETURN",
    "CHEQUE_BOUNCE",
    "CHEQUE_RETURN",
    "ECS_RETURN",
    "NACH_RETURN",
    "ACH_RETURN",
    "INSUFFICIENT_FUNDS",
    "DISHONOUR",
    "DISHONORED",
    "MANDATE_FAILED",
    "R01",  # standard insufficient funds return code
    "R09",  # uncollected funds return code
}

EMI_FEE_EXCLUSION_PATTERNS = re.compile(
    r"\b(bounce|return|ret\b|penalty|penal|late[\s/_-]*fee|overdue[\s/_-]*chg|nsf|charge|chg|gst)\b",
    re.IGNORECASE,
)

EMI_PATTERNS = re.compile(
    r"("
    r"\bemi\b|"
    r"equated[\s/_-]*monthly|"
    r"loan[\s/_-]*(?:repay(?:ment)?|instal+ment|emi)|"
    r"(?:home|housing|auto|car|vehicle|personal|education|gold|business)[\s/_-]*loan|"
    r"(?:nach|ecs|ach|si)[\s/_-]*(?:emi|loan)|"
    r"\b(?:emi|loan)[\s/_-]*(?:nach|ecs|ach|debit|deduct)"
    r")",
    re.IGNORECASE,
)

EMI_METADATA_CATEGORIES = {
    "EMI",
    "LOAN_REPAYMENT",
    "LOAN_EMI",
    "HOME_LOAN",
    "PERSONAL_LOAN",
    "AUTO_LOAN",
    "EDUCATION_LOAN",
}

CHEQUE_OR_REF_PATTERN = re.compile(
    r"\b(?:chq|cheque|ecs|nach|ach|ref|mandate)[\s#:./_-]*([a-z0-9]{4,24})\b",
    re.IGNORECASE,
)

FEE_SUFFIX_PATTERN = re.compile(
    r"[-_/](?:chg|charge|fee|pen|penalty|ret|return|rev|reversal)$",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Internal normalized structures (kept strictly separate from output JSON).
# ---------------------------------------------------------------------------

@dataclass
class AccountSnapshot:
    account_key: str
    account_type: Optional[str] = None
    currency: str = "INR"
    opening_balance: Optional[float] = None
    reported_current_balance: Optional[float] = None
    balance_as_of: Optional[str] = None
    transaction_count_raw: int = 0
    transaction_count_valid: int = 0
    has_invalid_transactions: bool = False


@dataclass
class DataQualitySummary:
    processing_backend: str = "pandas" if HAS_PANDAS else "stdlib"
    accounts_detected: int = 0
    accounts_with_transactions: int = 0
    accounts_with_running_balance: int = 0
    accounts_with_opening_balance: int = 0
    accounts_with_reported_balance: int = 0
    raw_transaction_records: int = 0
    valid_transaction_records: int = 0
    duplicate_transactions_removed: int = 0
    skipped_invalid_transactions: int = 0
    missing_description_count: int = 0
    unclassified_credit_count: int = 0
    ambiguous_credit_count: int = 0
    duplicate_nsf_events_merged: int = 0
    pending_transactions_present: bool = False
    non_inr_accounts_detected: int = 0
    warnings: List[str] = field(default_factory=list)


@dataclass
class NormalizedTransaction:
    account_key: str
    txn_id: Optional[str]
    txn_date: datetime
    month_key: str
    txn_type: str  # "CREDIT" or "DEBIT"
    amount: float
    running_balance: Optional[float]
    mode: str
    description: str
    reference: str
    category: str
    status_code: str
    is_income: bool
    income_source: str
    is_emi: bool
    is_nsf: bool
    nsf_event_key: Optional[str]
    sequence_index: int


@dataclass
class ProcessedFinancialData:
    accounts: List[AccountSnapshot]
    transactions: List[NormalizedTransaction]
    dataframe: Any  # pandas.DataFrame when pandas is installed, else None
    data_quality: DataQualitySummary
    observed_months: List[str]
    period_start_month: Optional[str]
    period_end_month: Optional[str]
    has_transaction_metadata_codes: bool


# ---------------------------------------------------------------------------
# Safe parsing helpers
# ---------------------------------------------------------------------------

def _opaque_account_key(raw_id: str, index: int) -> str:
    digest = hashlib.sha256(f"{index}:{raw_id}".encode("utf-8")).hexdigest()[:10]
    return f"acct_{digest}"


def _clean_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        return str(value).strip()
    return ""


def _parse_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        if num != num or num in (float("inf"), float("-inf")):
            return None
        return num
    text = str(value).strip()
    if not text or text.lower() in {"na", "n/a", "null", "none", "-", "--"}:
        return None
    # Remove INR symbols, commas, and optional whitespace.
    cleaned = re.sub(r"[₹,\s]|^INR\s*", "", text, flags=re.IGNORECASE)
    try:
        num = float(cleaned)
    except ValueError:
        return None
    if num != num or num in (float("inf"), float("-inf")):
        return None
    return num


def _parse_datetime(raw_txn: Dict[str, Any]) -> Optional[datetime]:
    candidates = [
        raw_txn.get("transactionTimestamp"),
        raw_txn.get("transactionDateTime"),
        raw_txn.get("valueDate"),
        raw_txn.get("date"),
        raw_txn.get("txnDate"),
    ]
    for candidate in candidates:
        text = _clean_str(candidate)
        if not text:
            continue
        # Handle ISO-8601 strings ending with Z
        iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
        try:
            dt = datetime.fromisoformat(iso_candidate)
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
            return dt
        except ValueError:
            pass
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d",
            "%d-%m-%Y",
            "%d/%m/%Y",
            "%Y/%m/%d",
        ):
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
    return None


def _normalize_txn_type(raw_txn: Dict[str, Any]) -> Optional[str]:
    for key in ("action", "type", "txnType", "transactionType", "drCr"):
        val = _clean_str(raw_txn.get(key)).upper()
        if val in {"CREDIT", "CR", "C"}:
            return "CREDIT"
        if val in {"DEBIT", "DR", "D"}:
            return "DEBIT"
    return None


def _extract_mode(raw_txn: Dict[str, Any]) -> str:
    mode = _clean_str(raw_txn.get("mode")).upper()
    if mode:
        return mode
    # Setu v2 sometimes puts payment rail (UPI/NEFT/IMPS) inside `type` when `action` holds CREDIT/DEBIT.
    if raw_txn.get("action"):
        txn_rail = _clean_str(raw_txn.get("type")).upper()
        if txn_rail not in {"CREDIT", "DEBIT", "CR", "DR"}:
            return txn_rail
    return ""


def _extract_description(raw_txn: Dict[str, Any]) -> str:
    for key in ("narration", "description", "remarks", "merchant", "memo"):
        text = _clean_str(raw_txn.get(key))
        if text:
            return text
    return ""


def _extract_reference(raw_txn: Dict[str, Any]) -> str:
    for key in ("reference", "referenceNumber", "chequeNumber", "chqNo", "utr", "eventId"):
        text = _clean_str(raw_txn.get(key))
        if text:
            return text
    return ""


def _extract_metadata_fields(raw_txn: Dict[str, Any]) -> Tuple[str, str]:
    category = _clean_str(raw_txn.get("category") or raw_txn.get("txnCategory")).upper()
    status_code = _clean_str(
        raw_txn.get("errorCode")
        or raw_txn.get("returnCode")
        or raw_txn.get("reasonCode")
        or raw_txn.get("statusCode")
        or raw_txn.get("code")
    ).upper()
    meta = raw_txn.get("metadata")
    if isinstance(meta, dict):
        if not category:
            category = _clean_str(meta.get("category")).upper()
        if not status_code:
            status_code = _clean_str(
                meta.get("errorCode")
                or meta.get("returnCode")
                or meta.get("reasonCode")
                or meta.get("code")
            ).upper()
    return category, status_code


def _build_nsf_event_key(
    account_key: str,
    txn_date: datetime,
    reference: str,
    description: str,
    status_code: str,
) -> str:
    """Create a stable key to collapse paired bounce + return-fee records into one event."""
    date_part = txn_date.strftime("%Y-%m-%d")
    ref_norm = FEE_SUFFIX_PATTERN.sub("", reference.strip().upper())
    if ref_norm and ref_norm not in {"NA", "N/A", "NONE", "-"}:
        return f"{account_key}|{ref_norm}"

    match = CHEQUE_OR_REF_PATTERN.search(description)
    if match:
        token = FEE_SUFFIX_PATTERN.sub("", match.group(1).upper())
        return f"{account_key}|REF:{token}"

    # Fallback: same account and calendar date with matching return/NSF event code
    if status_code:
        return f"{account_key}|{date_part}|CODE:{status_code}"
    return f"{account_key}|{date_part}|NSF"


def _classify_transaction(
    txn_type: str,
    amount: float,
    description: str,
    category: str,
    status_code: str,
    account_key: str,
    txn_date: datetime,
    reference: str,
) -> Tuple[bool, str, bool, bool, Optional[str]]:
    """Return (is_income, income_source, is_emi, is_nsf, nsf_event_key)."""
    is_income = False
    income_source = "NONE"
    is_emi = False
    is_nsf = False
    nsf_event_key: Optional[str] = None

    # 1. NSF / Cheque bounce detection (checks both metadata codes and narration)
    if status_code in NSF_METADATA_CODES or category in NSF_METADATA_CODES:
        is_nsf = True
    elif description and NSF_PATTERNS.search(description):
        is_nsf = True

    if is_nsf:
        nsf_event_key = _build_nsf_event_key(
            account_key=account_key,
            txn_date=txn_date,
            reference=reference,
            description=description,
            status_code=status_code,
        )

    # 2. Income detection (strictly CREDIT and strictly excluding non-income/NSF reversals)
    if txn_type == "CREDIT" and amount > 0 and not is_nsf:
        is_explicit_non_income = bool(description and NON_INCOME_CREDIT_PATTERNS.search(description))
        if category in {"REFUND", "REVERSAL", "SELF_TRANSFER", "LOAN_DISBURSEMENT", "CASHBACK", "NON_INCOME"}:
            is_explicit_non_income = True

        if not is_explicit_non_income:
            if category in INCOME_METADATA_CATEGORIES:
                is_income = True
                income_source = INCOME_METADATA_CATEGORIES[category]
            elif description:
                for source_label, pattern in INCOME_PATTERNS:
                    if pattern.search(description):
                        is_income = True
                        income_source = source_label
                        break

    # 3. EMI detection (strictly DEBIT, excluding bounce/penalty fee charges)
    if txn_type == "DEBIT" and amount > 0 and not is_nsf:
        is_penalty_like = bool(description and EMI_FEE_EXCLUSION_PATTERNS.search(description))
        if not is_penalty_like:
            if category in EMI_METADATA_CATEGORIES:
                is_emi = True
            elif description and EMI_PATTERNS.search(description):
                is_emi = True

    return is_income, income_source, is_emi, is_nsf, nsf_event_key


# ---------------------------------------------------------------------------
# Setu AA v2 / ReBIT payload extraction (multi-account, non-mutating)
# ---------------------------------------------------------------------------

def _normalize_account_dict(container: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Unwrap common Setu AA v2 and ReBIT account wrappers into flat account dicts."""
    found: List[Dict[str, Any]] = []

    if not isinstance(container, dict):
        return found

    # Case 1: Setu/ReBIT nested decryptedFI -> account
    decrypted = container.get("decryptedFI")
    if isinstance(decrypted, dict):
        nested = decrypted.get("account") or decrypted.get("Account")
        if isinstance(nested, dict):
            found.append(nested)
            return found

    # Case 2: Setu v2 account entry wrapping `data.account`
    data_node = container.get("data")
    if isinstance(data_node, dict):
        nested = data_node.get("account") or data_node.get("Account")
        if isinstance(nested, dict):
            found.append(nested)
            return found
    elif isinstance(data_node, list):
        for item in data_node:
            if isinstance(item, dict):
                found.extend(_normalize_account_dict(item))
        if found:
            return found

    # Case 3: Direct account wrapper `account` / `Account`
    direct_nested = container.get("account") or container.get("Account")
    if isinstance(direct_nested, dict):
        found.append(direct_nested)
        return found

    # Case 4: Object itself looks like an account snapshot
    if any(k in container for k in ("transactions", "Transactions", "summary", "Summary", "currentBalance")):
        found.append(container)

    return found


def _extract_raw_accounts(payload: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any]]]:
    """Extract (identifier_hint, account_dict) pairs from Setu AA v2 JSON."""
    extracted: List[Tuple[str, Dict[str, Any]]] = []

    def _push(raw_wrapper: Dict[str, Any], acc: Dict[str, Any]) -> None:
        hint = (
            _clean_str(raw_wrapper.get("linkRefNumber"))
            or _clean_str(raw_wrapper.get("linkedAccRef"))
            or _clean_str(raw_wrapper.get("maskedAccNumber"))
            or _clean_str(acc.get("linkRefNumber"))
            or _clean_str(acc.get("linkedAccRef"))
            or _clean_str(acc.get("maskedAccNumber"))
            or f"account_{len(extracted) + 1}"
        )
        extracted.append((hint, acc))

    # Setu v2 standard: {"fips": [{"fipId"|"fipID", "accounts": [...]}]}
    fips = payload.get("fips")
    if isinstance(fips, list):
        for fip in fips:
            if not isinstance(fip, dict):
                continue
            fip_id = _clean_str(fip.get("fipId") or fip.get("fipID"))
            accounts = fip.get("accounts")
            if isinstance(accounts, list):
                for wrapper in accounts:
                    if not isinstance(wrapper, dict):
                        continue
                    for acc in _normalize_account_dict(wrapper):
                        hint_prefix = f"{fip_id}:" if fip_id else ""
                        hint = (
                            _clean_str(wrapper.get("linkRefNumber"))
                            or _clean_str(wrapper.get("linkedAccRef"))
                            or _clean_str(wrapper.get("maskedAccNumber"))
                            or _clean_str(acc.get("linkRefNumber"))
                            or _clean_str(acc.get("linkedAccRef"))
                            or _clean_str(acc.get("maskedAccNumber"))
                            or f"account_{len(extracted) + 1}"
                        )
                        extracted.append((hint_prefix + hint, acc))

    # ReBIT envelope: {"payload": [{"data": [{"decryptedFI": {"account": ...}}]}]}
    if not extracted and isinstance(payload.get("payload"), list):
        for item in payload["payload"]:
            if not isinstance(item, dict):
                continue
            for acc in _normalize_account_dict(item):
                _push(item, acc)

    # Top-level accounts list
    if not extracted and isinstance(payload.get("accounts"), list):
        for wrapper in payload["accounts"]:
            if isinstance(wrapper, dict):
                for acc in _normalize_account_dict(wrapper):
                    _push(wrapper, acc)

    # Single direct account payload
    if not extracted:
        for acc in _normalize_account_dict(payload):
            _push(payload, acc)

    return extracted


def _extract_summary_and_txns(account_dict: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Any]]:
    summary = account_dict.get("summary") or account_dict.get("Summary") or {}
    if not isinstance(summary, dict):
        summary = {}

    tx_block = account_dict.get("transactions") or account_dict.get("Transactions")
    raw_txns: List[Any] = []
    if isinstance(tx_block, dict):
        inner = tx_block.get("transaction")
        if inner is None:
            inner = tx_block.get("Transaction")
        if isinstance(inner, list):
            raw_txns = inner
        elif isinstance(inner, dict):
            raw_txns = [inner]
    elif isinstance(tx_block, list):
        raw_txns = tx_block

    return summary, raw_txns


def _month_range(start_month: str, end_month: str) -> List[str]:
    """Return inclusive chronological list of YYYY-MM strings."""
    start_year, start_mon = map(int, start_month.split("-"))
    end_year, end_mon = map(int, end_month.split("-"))
    months: List[str] = []
    year, mon = start_year, start_mon
    while (year, mon) <= (end_year, end_mon):
        months.append(f"{year:04d}-{mon:02d}")
        mon += 1
        if mon > 12:
            mon = 1
            year += 1
    return months


def _build_dataframe(transactions: Sequence[NormalizedTransaction]) -> Any:
    """Create a Pandas DataFrame when Pandas is installed."""
    if not HAS_PANDAS:
        return None
    columns = [
        "account_key",
        "txn_id",
        "txn_date",
        "month_key",
        "txn_type",
        "amount",
        "running_balance",
        "mode",
        "category",
        "status_code",
        "is_income",
        "income_source",
        "is_emi",
        "is_nsf",
        "nsf_event_key",
        "sequence_index",
    ]
    rows = [
        {
            "account_key": t.account_key,
            "txn_id": t.txn_id,
            "txn_date": t.txn_date,
            "month_key": t.month_key,
            "txn_type": t.txn_type,
            "amount": t.amount,
            "running_balance": t.running_balance,
            "mode": t.mode,
            "category": t.category,
            "status_code": t.status_code,
            "is_income": t.is_income,
            "income_source": t.income_source,
            "is_emi": t.is_emi,
            "is_nsf": t.is_nsf,
            "nsf_event_key": t.nsf_event_key,
            "sequence_index": t.sequence_index,
        }
        for t in transactions
    ]
    df = pd.DataFrame(rows, columns=columns)
    if not df.empty:
        df["txn_date"] = pd.to_datetime(df["txn_date"])
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
        df["running_balance"] = pd.to_numeric(df["running_balance"], errors="coerce")
    return df


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def process_financial_data(payload: Any) -> ProcessedFinancialData:
    """Parse and normalize a Setu Account Aggregator JSON payload without mutating it."""
    quality = DataQualitySummary()

    if not isinstance(payload, dict):
        quality.warnings.append("Input payload must be a JSON object.")
        return ProcessedFinancialData(
            accounts=[],
            transactions=[],
            dataframe=_build_dataframe([]),
            data_quality=quality,
            observed_months=[],
            period_start_month=None,
            period_end_month=None,
            has_transaction_metadata_codes=False,
        )

    raw_accounts = _extract_raw_accounts(payload)
    quality.accounts_detected = len(raw_accounts)

    if not raw_accounts:
        quality.warnings.append("No account records found in financial data payload.")
        return ProcessedFinancialData(
            accounts=[],
            transactions=[],
            dataframe=_build_dataframe([]),
            data_quality=quality,
            observed_months=[],
            period_start_month=None,
            period_end_month=None,
            has_transaction_metadata_codes=False,
        )

    accounts: List[AccountSnapshot] = []
    all_txns: List[NormalizedTransaction] = []
    seen_txn_fingerprints = set()
    has_metadata_codes = False

    for idx, (hint, account_dict) in enumerate(raw_accounts):
        account_key = _opaque_account_key(hint, idx)
        summary, raw_txns = _extract_summary_and_txns(account_dict)

        currency = (
            _clean_str(account_dict.get("currency") or summary.get("currency")).upper() or "INR"
        )
        if currency != "INR":
            quality.non_inr_accounts_detected += 1
            quality.warnings.append(
                f"Detected non-INR account currency ({currency}); values are not auto-converted."
            )

        opening_balance = _parse_float(
            summary.get("openingBalance")
            if "openingBalance" in summary
            else account_dict.get("openingBalance")
        )
        reported_balance = _parse_float(
            summary.get("currentBalance")
            if summary.get("currentBalance") is not None
            else account_dict.get("currentBalance")
        )
        balance_as_of = _clean_str(
            summary.get("balanceDateTime") or account_dict.get("balanceDateTime")
        ) or None

        snapshot = AccountSnapshot(
            account_key=account_key,
            account_type=_clean_str(summary.get("type") or account_dict.get("type")) or None,
            currency=currency,
            opening_balance=opening_balance,
            reported_current_balance=reported_balance,
            balance_as_of=balance_as_of,
            transaction_count_raw=len(raw_txns),
        )

        if opening_balance is not None:
            quality.accounts_with_opening_balance += 1
        if reported_balance is not None:
            quality.accounts_with_reported_balance += 1
        pending_node = summary.get("pending")
        if isinstance(pending_node, dict) and _parse_float(pending_node.get("amount")):
            quality.pending_transactions_present = True

        account_has_running_balance = False
        account_valid_count = 0

        for seq_idx, raw_txn in enumerate(raw_txns):
            quality.raw_transaction_records += 1
            if not isinstance(raw_txn, dict):
                quality.skipped_invalid_transactions += 1
                snapshot.has_invalid_transactions = True
                continue

            txn_date = _parse_datetime(raw_txn)
            txn_type = _normalize_txn_type(raw_txn)
            amount = _parse_float(raw_txn.get("amount"))

            if txn_date is None or txn_type is None or amount is None or amount < 0:
                quality.skipped_invalid_transactions += 1
                snapshot.has_invalid_transactions = True
                continue

            txn_id = _clean_str(raw_txn.get("txnId") or raw_txn.get("id")) or None
            running_balance = _parse_float(
                raw_txn.get("currentBalance")
                if raw_txn.get("currentBalance") is not None
                else raw_txn.get("balance")
            )
            if running_balance is not None:
                account_has_running_balance = True

            description = _extract_description(raw_txn)
            reference = _extract_reference(raw_txn)
            mode = _extract_mode(raw_txn)
            category, status_code = _extract_metadata_fields(raw_txn)

            if category or status_code:
                has_metadata_codes = True

            # Deduplication key: prefer txnId per account, else composite signature
            if txn_id:
                dedup_key = (account_key, "ID", txn_id.upper())
            else:
                dedup_key = (
                    account_key,
                    "SIG",
                    txn_date.isoformat(),
                    txn_type,
                    round(amount, 2),
                    reference.upper(),
                    description.upper(),
                )

            if dedup_key in seen_txn_fingerprints:
                quality.duplicate_transactions_removed += 1
                continue
            seen_txn_fingerprints.add(dedup_key)

            if not description:
                quality.missing_description_count += 1

            is_income, income_source, is_emi, is_nsf, nsf_event_key = _classify_transaction(
                txn_type=txn_type,
                amount=round(amount, 2),
                description=description,
                category=category,
                status_code=status_code,
                account_key=account_key,
                txn_date=txn_date,
                reference=reference,
            )

            if txn_type == "CREDIT" and amount > 0 and not is_income and not is_nsf:
                quality.unclassified_credit_count += 1
                is_explicit_non_income = bool(
                    (description and NON_INCOME_CREDIT_PATTERNS.search(description))
                    or category in {"REFUND", "REVERSAL", "SELF_TRANSFER", "LOAN_DISBURSEMENT", "CASHBACK", "NON_INCOME"}
                )
                if not is_explicit_non_income:
                    quality.ambiguous_credit_count += 1

            all_txns.append(
                NormalizedTransaction(
                    account_key=account_key,
                    txn_id=txn_id,
                    txn_date=txn_date,
                    month_key=txn_date.strftime("%Y-%m"),
                    txn_type=txn_type,
                    amount=round(amount, 2),
                    running_balance=round(running_balance, 2) if running_balance is not None else None,
                    mode=mode,
                    description=description,
                    reference=reference,
                    category=category,
                    status_code=status_code,
                    is_income=is_income,
                    income_source=income_source,
                    is_emi=is_emi,
                    is_nsf=is_nsf,
                    nsf_event_key=nsf_event_key,
                    sequence_index=seq_idx,
                )
            )
            account_valid_count += 1

        snapshot.transaction_count_valid = account_valid_count
        if account_valid_count > 0:
            quality.accounts_with_transactions += 1
        if account_has_running_balance:
            quality.accounts_with_running_balance += 1
        accounts.append(snapshot)

    # Sort transactions chronologically while preserving original sequence on ties
    all_txns.sort(key=lambda t: (t.account_key, t.txn_date, t.sequence_index))
    quality.valid_transaction_records = len(all_txns)

    # Count unique vs merged NSF events for transparency
    nsf_txns = [t for t in all_txns if t.is_nsf]
    unique_nsf_keys = {t.nsf_event_key for t in nsf_txns if t.nsf_event_key}
    quality.duplicate_nsf_events_merged = max(0, len(nsf_txns) - len(unique_nsf_keys))

    # Observed calendar month span
    if all_txns:
        all_months = sorted({t.month_key for t in all_txns})
        start_month = all_months[0]
        end_month = all_months[-1]
        observed_months = _month_range(start_month, end_month)
    else:
        start_month = None
        end_month = None
        observed_months = []

    if quality.skipped_invalid_transactions > 0:
        quality.warnings.append(
            f"Skipped {quality.skipped_invalid_transactions} invalid or incomplete transaction record(s)."
        )
    if quality.duplicate_transactions_removed > 0:
        quality.warnings.append(
            f"Removed {quality.duplicate_transactions_removed} duplicate transaction record(s)."
        )
    if quality.missing_description_count > 0:
        quality.warnings.append(
            f"{quality.missing_description_count} transaction(s) have missing descriptions."
        )
    if quality.ambiguous_credit_count > 0 and not any(t.is_income for t in all_txns):
        quality.warnings.append(
            f"{quality.ambiguous_credit_count} credit transaction(s) lack income/salary labels or category metadata and were not assumed to be income."
        )
    if quality.pending_transactions_present:
        quality.warnings.append(
            "Account summary reports pending unsettled activity; pending amounts are excluded from settled ledger metrics."
        )

    dataframe = _build_dataframe(all_txns)

    # Safe summary logging only (no account identifiers, narrations, or raw amounts)
    logger.info(
        "Processed financial payload: accounts=%d valid_txns=%d skipped=%d backend=%s",
        quality.accounts_detected,
        quality.valid_transaction_records,
        quality.skipped_invalid_transactions,
        quality.processing_backend,
    )

    return ProcessedFinancialData(
        accounts=accounts,
        transactions=all_txns,
        dataframe=dataframe,
        data_quality=quality,
        observed_months=observed_months,
        period_start_month=start_month,
        period_end_month=end_month,
        has_transaction_metadata_codes=has_metadata_codes,
    )


def _strip_xml_ns(tag: str) -> str:
    """Remove optional XML namespace prefix `{uri}LocalName` -> `LocalName`."""
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def parse_rebit_xml_to_payload(xml_text: str) -> Dict[str, Any]:
    """Safely parse ReBIT Account Aggregator deposit XML into the analyzer dict shape.

    Rejects DTD / ENTITY declarations to prevent XML entity expansion or external reads.
    """
    upper = xml_text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise ValueError("XML DTD and entity declarations are not permitted.")

    root = ET.fromstring(xml_text)
    account_elements: List[ET.Element] = []

    if _strip_xml_ns(root.tag).lower() == "account":
        account_elements.append(root)
    else:
        for elem in root.iter():
            if _strip_xml_ns(elem.tag).lower() == "account":
                account_elements.append(elem)

    if not account_elements:
        raise ValueError("No <Account> elements found in XML payload.")

    parsed_accounts: List[Dict[str, Any]] = []
    for acct_el in account_elements:
        acct_dict: Dict[str, Any] = {
            "maskedAccNumber": acct_el.attrib.get("maskedAccNumber", ""),
            "linkRefNumber": acct_el.attrib.get("linkRefNumber", ""),
            "type": acct_el.attrib.get("type", ""),
            "summary": {},
            "transactions": {"transaction": []},
        }
        txns_list: List[Dict[str, Any]] = []

        for child in acct_el:
            child_name = _strip_xml_ns(child.tag).lower()
            if child_name == "summary":
                summary_map = dict(child.attrib)
                for sub in child:
                    if sub.text and sub.text.strip():
                        summary_map[_strip_xml_ns(sub.tag)] = sub.text.strip()
                acct_dict["summary"] = summary_map
            elif child_name == "transactions":
                tx_container = dict(child.attrib)
                for tx_el in child:
                    if _strip_xml_ns(tx_el.tag).lower() == "transaction":
                        tx_map = dict(tx_el.attrib)
                        for sub in tx_el:
                            if sub.text and sub.text.strip():
                                tx_map[_strip_xml_ns(sub.tag)] = sub.text.strip()
                        txns_list.append(tx_map)
                tx_container["transaction"] = txns_list
                acct_dict["transactions"] = tx_container

        parsed_accounts.append(acct_dict)

    return {"accounts": parsed_accounts}

