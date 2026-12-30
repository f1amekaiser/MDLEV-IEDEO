"""Privacy-safe data-minimization audit logging for Elamaran's MDLEV module.

Aligns with the DPDP Act data-minimization recording requirement described in the
MDLEV project specification: logs processing stages, fields stripped vs. shared,
aggregate counts, and raw-file retention/deletion outcomes.

Strictly excludes raw transactions, narrations, amounts, account numbers,
mobile numbers, VUAs, and personally identifiable information.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

try:
    from backend.storage.repository import DB as DEFAULT_AUDIT_LOG_FILE
except ImportError:
    DEFAULT_AUDIT_LOG_FILE = Path("runtime/audit.db")

SHARED_METRIC_FIELDS: List[str] = [
    "average_monthly_income",
    "income_consistency",
    "emi_to_income_ratio",
    "nsf_count",
    "lowest_account_balance",
    "lender_rule_results",
    "overall_suitability",
]

STRIPPED_RAW_FIELDS: List[str] = [
    "raw_transactions",
    "transaction_narrations",
    "transaction_ids",
    "account_numbers",
    "masked_account_numbers",
    "link_ref_numbers",
    "fip_identifiers",
    "profile_pii",
]


def _opaque_file_ref(path: Union[str, Path, None]) -> Optional[str]:
    if path is None:
        return None
    name = Path(path).name
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]
    return f"file_{digest}"


def build_minimization_event(
    event_type: str,
    *,
    source_path: Union[str, Path, None] = None,
    output_path: Union[str, Path, None] = None,
    analysis_status: Optional[str] = None,
    overall_suitability: Optional[str] = None,
    accounts_detected: Optional[int] = None,
    valid_transactions: Optional[int] = None,
    raw_data_deleted: Optional[bool] = None,
    notes: Optional[str] = None,
) -> Dict[str, Any]:
    """Construct a minimal, PII-free DPDP audit log event dictionary."""
    event: Dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "module": "elamaran_suitability_analysis",
        "event_type": event_type,
        "source_ref": _opaque_file_ref(source_path),
        "output_ref": _opaque_file_ref(output_path),
        "fields_shared": SHARED_METRIC_FIELDS if event_type == "output_minimized" else [],
        "fields_stripped": STRIPPED_RAW_FIELDS if event_type == "output_minimized" else [],
    }
    if analysis_status is not None:
        event["analysis_status"] = analysis_status
    if overall_suitability is not None:
        event["overall_suitability"] = overall_suitability
    if accounts_detected is not None:
        event["accounts_detected"] = accounts_detected
    if valid_transactions is not None:
        event["valid_transactions_processed"] = valid_transactions
    if raw_data_deleted is not None:
        event["raw_data_deleted"] = raw_data_deleted
    if notes:
        event["notes"] = notes
    return event


def append_minimization_event(
    event: Dict[str, Any],
    log_path: Union[str, Path] = DEFAULT_AUDIT_LOG_FILE,
) -> None:
    """Append to SQLite by default or to a caller-selected JSONL log."""
    path = Path(log_path)
    if path.suffix != ".jsonl":
        from backend.storage.repository import audit
        audit(None, event["event_type"], path, **{k:v for k,v in event.items() if k!="event_type"})
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, separators=(",", ":")) + "\n")
