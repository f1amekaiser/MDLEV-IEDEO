"""Suitability metric calculations for MDLEV financial analysis.

Part of Elamaran's module for Minimal-Disclosure Loan Eligibility Verification (MDLEV).
Calculates five metrics from processed transactions without inventing missing values:
1. Average Monthly Income (INR)
2. Income Consistency (CV-based stability score, 0-100)
3. EMI-to-Income Ratio (%)
4. Number of Unique NSF / Cheque-Bounce Events
5. Lowest Account Balance (INR)
"""

from __future__ import annotations

from collections import defaultdict
import math
from typing import Any, Dict, List, Optional, Tuple

from backend.eligibility.transaction_processor import AccountSnapshot, HAS_PANDAS, ProcessedFinancialData

INCOME_CONSISTENCY_METHOD = (
    "Coefficient-of-variation stability score across observed months: "
    "score = max(0, (1 - min(CV, 1)) * 100), where CV = population_stddev(monthly_income) / mean(monthly_income). "
    "Requires at least 2 observed months with positive total income."
)

AVERAGE_INCOME_METHOD = (
    "Sum of identified genuine income credits (salary, pension, freelance, rental, business settlement, "
    "interest/dividend; excluding refunds, reversals, cashbacks, self-transfers, and loan disbursements) "
    "divided by the number of observed calendar months in the statement period."
)

EMI_RATIO_METHOD = (
    "(Average Monthly EMI / Average Monthly Income) * 100, where Average Monthly EMI is total "
    "EMI-classified debits (excluding bounce/penalty charges) divided by observed calendar months."
)

NSF_COUNT_METHOD = (
    "Unique NSF, cheque-bounce, and failed auto-debit/ECS/NACH/ACH events detected via metadata codes "
    "and narrations, deduplicated per account by reference/cheque number or same-day event key."
)


def _monthly_sum_by_flag(processed: ProcessedFinancialData, flag_name: str) -> Dict[str, float]:
    """Sum transaction amounts per month for rows where boolean flag is True."""
    totals: Dict[str, float] = {month: 0.0 for month in processed.observed_months}
    if not processed.observed_months:
        return totals

    if HAS_PANDAS and processed.dataframe is not None and not processed.dataframe.empty:
        df = processed.dataframe
        subset = df[df[flag_name] == True]  # noqa: E712
        if not subset.empty:
            grouped = subset.groupby("month_key")["amount"].sum()
            for month_key, value in grouped.items():
                totals[str(month_key)] = round(float(value), 2)
        return totals

    running: Dict[str, float] = defaultdict(float)
    for txn in processed.transactions:
        if getattr(txn, flag_name):
            running[txn.month_key] += txn.amount
    for month_key, value in running.items():
        totals[month_key] = round(value, 2)
    return totals


def _count_unique_nsf_events(processed: ProcessedFinancialData) -> int:
    if HAS_PANDAS and processed.dataframe is not None and not processed.dataframe.empty:
        df = processed.dataframe
        nsf_df = df[df["is_nsf"] == True]  # noqa: E712
        if nsf_df.empty:
            return 0
        return int(nsf_df["nsf_event_key"].dropna().nunique())

    keys = {t.nsf_event_key for t in processed.transactions if t.is_nsf and t.nsf_event_key}
    return len(keys)


def _consistency_rating(score: float) -> str:
    if score >= 85.0:
        return "VERY_CONSISTENT"
    if score >= 65.0:
        return "CONSISTENT"
    if score >= 45.0:
        return "MODERATE"
    return "IRREGULAR"


def _compute_account_lowest_balance(
    account: AccountSnapshot,
    processed: ProcessedFinancialData,
) -> Tuple[Optional[float], str, Optional[str]]:
    """Return (lowest_balance, method, reason_if_unavailable) for one account."""
    acct_txns = [t for t in processed.transactions if t.account_key == account.account_key]

    # Priority 1: Transaction-level running balances
    running_balances = [t.running_balance for t in acct_txns if t.running_balance is not None]
    if running_balances:
        lowest = round(min(running_balances), 2)
        # If opening balance is also explicitly provided, include it in observed balances
        if account.opening_balance is not None:
            lowest = round(min(lowest, account.opening_balance), 2)
        return lowest, "transaction_running_balance", None

    # Priority 2: Reconstruct ONLY when explicit opening balance AND complete valid sequence exist
    if (
        account.opening_balance is not None
        and acct_txns
        and not account.has_invalid_transactions
    ):
        balance = account.opening_balance
        lowest = balance
        for txn in acct_txns:
            if txn.txn_type == "CREDIT":
                balance += txn.amount
            else:
                balance -= txn.amount
            if balance < lowest:
                lowest = balance
        return round(lowest, 2), "reconstructed_from_opening_balance", None

    # Priority 3: Account-level reported summary balance (flagged clearly as snapshot only)
    if account.reported_current_balance is not None:
        return round(account.reported_current_balance, 2), "reported_summary_balance_only", None

    # Priority 4: Do not invent an opening balance or fake lowest balance
    return None, "unavailable", "No transaction running balances, opening balance, or summary balance available."


def calculate_suitability_metrics(processed: ProcessedFinancialData) -> Dict[str, Any]:
    """Compute all five suitability metrics and privacy-safe metadata."""
    dq = processed.data_quality
    months_observed = len(processed.observed_months)

    all_descriptions_missing = (
        dq.valid_transaction_records > 0
        and dq.missing_description_count == dq.valid_transaction_records
        and not processed.has_transaction_metadata_codes
    )

    # ------------------------------------------------------------------
    # 1. Average Monthly Income
    # ------------------------------------------------------------------
    monthly_income = _monthly_sum_by_flag(processed, "is_income")
    months_with_income = sum(1 for val in monthly_income.values() if val > 0)
    total_income = round(sum(monthly_income.values()), 2)

    income_status = "calculated"
    income_reason: Optional[str] = None
    avg_monthly_income: Optional[float]

    if dq.valid_transaction_records == 0 or months_observed == 0:
        avg_monthly_income = None
        income_status = "unavailable"
        income_reason = "No valid transaction records available to compute monthly income."
    elif all_descriptions_missing and total_income == 0:
        avg_monthly_income = None
        income_status = "unavailable"
        income_reason = (
            "Transaction descriptions and category metadata are missing; "
            "cannot distinguish genuine income from non-income credits."
        )
    elif total_income == 0 and dq.ambiguous_credit_count > 0:
        avg_monthly_income = None
        income_status = "unavailable"
        income_reason = (
            f"Found {dq.ambiguous_credit_count} credit transaction(s) without income, salary, "
            "or category metadata; refusing to assume unlabelled credits are income or report ₹0."
        )
    else:
        avg_monthly_income = round(total_income / months_observed, 2)

    # ------------------------------------------------------------------
    # 2. Income Consistency
    # ------------------------------------------------------------------
    consistency_value: Optional[float] = None
    consistency_cv: Optional[float] = None
    consistency_rating: Optional[str] = None
    consistency_status = "calculated"
    consistency_reason: Optional[str] = None

    if avg_monthly_income is None:
        consistency_status = "unavailable"
        consistency_reason = "Income consistency cannot be computed because average monthly income is unavailable."
    elif months_observed < 2:
        consistency_status = "unavailable"
        consistency_reason = (
            "At least 2 observed months of financial data are required to evaluate income consistency."
        )
    elif total_income <= 0:
        consistency_status = "unavailable"
        consistency_reason = "No genuine income transactions were identified across the observed period."
    else:
        series = [monthly_income[m] for m in processed.observed_months]
        mean_val = sum(series) / len(series)
        variance = sum((x - mean_val) ** 2 for x in series) / len(series)
        std_dev = math.sqrt(variance)
        cv = std_dev / mean_val if mean_val > 0 else 1.0
        consistency_cv = round(cv, 4)
        consistency_value = round(max(0.0, (1.0 - min(cv, 1.0)) * 100.0), 2)
        consistency_rating = _consistency_rating(consistency_value)

    # ------------------------------------------------------------------
    # 3. EMI-to-Income Ratio
    # ------------------------------------------------------------------
    monthly_emi = _monthly_sum_by_flag(processed, "is_emi")
    total_emi = round(sum(monthly_emi.values()), 2)
    avg_monthly_emi: Optional[float] = (
        round(total_emi / months_observed, 2) if months_observed > 0 else None
    )

    emi_ratio: Optional[float] = None
    emi_status = "calculated"
    emi_reason: Optional[str] = None

    if dq.valid_transaction_records == 0 or months_observed == 0:
        emi_status = "unavailable"
        emi_reason = "No valid transaction records available to compute EMI obligations."
    elif all_descriptions_missing and total_emi == 0:
        emi_status = "unavailable"
        emi_reason = (
            "Transaction descriptions and category metadata are missing; "
            "cannot identify EMI-related debit transactions."
        )
    elif avg_monthly_income is None:
        emi_status = "unavailable"
        emi_reason = "Cannot compute EMI-to-income ratio because average monthly income is unavailable."
    elif avg_monthly_income <= 0:
        emi_status = "unavailable"
        emi_reason = "Cannot compute EMI-to-income ratio because average monthly income is zero."
    else:
        emi_ratio = round((avg_monthly_emi / avg_monthly_income) * 100.0, 2)

    # ------------------------------------------------------------------
    # 4. Number of Unique NSF Events
    # ------------------------------------------------------------------
    nsf_count: Optional[int]
    nsf_status = "calculated"
    nsf_reason: Optional[str] = None

    if dq.valid_transaction_records == 0:
        nsf_count = None
        nsf_status = "unavailable"
        nsf_reason = "No valid transaction records available to evaluate NSF or cheque-bounce events."
    elif all_descriptions_missing:
        nsf_count = None
        nsf_status = "unavailable"
        nsf_reason = (
            "Transaction descriptions and status codes are missing; "
            "cannot verify absence of NSF or cheque-bounce events."
        )
    else:
        nsf_count = _count_unique_nsf_events(processed)

    # ------------------------------------------------------------------
    # 5. Lowest Account Balance (across all available accounts)
    # ------------------------------------------------------------------
    account_lows: List[float] = []
    methods_used: List[str] = []
    accounts_missing_balance = 0

    for account in processed.accounts:
        low, method, _ = _compute_account_lowest_balance(account, processed)
        if low is not None:
            account_lows.append(low)
            methods_used.append(method)
        else:
            accounts_missing_balance += 1

    lowest_balance: Optional[float]
    balance_status = "calculated"
    balance_reason: Optional[str] = None
    balance_method = "unavailable"

    if account_lows:
        lowest_balance = round(min(account_lows), 2)
        unique_methods = sorted(set(methods_used))
        balance_method = unique_methods[0] if len(unique_methods) == 1 else "mixed:" + ",".join(unique_methods)
        if "reported_summary_balance_only" in unique_methods:
            balance_status = "partial"
            balance_reason = (
                "Transaction-level running balances and opening balance were unavailable for at least "
                "one account; used reported summary currentBalance snapshot instead."
            )
        if accounts_missing_balance > 0:
            balance_status = "partial"
            extra = (
                f"Balance information was unavailable for {accounts_missing_balance} of "
                f"{len(processed.accounts)} account(s)."
            )
            balance_reason = f"{balance_reason} {extra}".strip() if balance_reason else extra
    else:
        lowest_balance = None
        balance_status = "unavailable"
        balance_reason = (
            "Account balances could not be determined: no transaction running balances, "
            "opening balances, or summary balances were available."
        )

    # ------------------------------------------------------------------
    # Minimal-disclosure structured result
    # ------------------------------------------------------------------
    return {
        "metrics": {
            "average_monthly_income": avg_monthly_income,
            "income_consistency": {
                "value": consistency_value,
                "rating": consistency_rating,
                "coefficient_of_variation": consistency_cv,
                "months_analyzed": months_observed,
                "method": INCOME_CONSISTENCY_METHOD,
            },
            "emi_to_income_ratio": emi_ratio,
            "nsf_count": nsf_count,
            "lowest_account_balance": lowest_balance,
        },
        "metric_details": {
            "average_monthly_income": {
                "status": income_status,
                "unit": "INR",
                "months_with_income": months_with_income,
                "months_observed": months_observed,
                "method": AVERAGE_INCOME_METHOD,
                "reason": income_reason,
            },
            "income_consistency": {
                "status": consistency_status,
                "unit": "score_0_to_100",
                "months_observed": months_observed,
                "method": INCOME_CONSISTENCY_METHOD,
                "reason": consistency_reason,
            },
            "emi_to_income_ratio": {
                "status": emi_status,
                "unit": "percent",
                "average_monthly_emi_inr": avg_monthly_emi if emi_status == "calculated" or (avg_monthly_emi is not None and not all_descriptions_missing and dq.valid_transaction_records > 0) else None,
                "method": EMI_RATIO_METHOD,
                "reason": emi_reason,
            },
            "nsf_count": {
                "status": nsf_status,
                "unit": "events",
                "duplicate_events_merged": dq.duplicate_nsf_events_merged,
                "method": NSF_COUNT_METHOD,
                "reason": nsf_reason,
            },
            "lowest_account_balance": {
                "status": balance_status,
                "unit": "INR",
                "accounts_evaluated": len(account_lows),
                "accounts_missing_balance": accounts_missing_balance,
                "aggregation": "minimum_across_available_accounts",
                "method": balance_method,
                "reason": balance_reason,
            },
        },
    }
