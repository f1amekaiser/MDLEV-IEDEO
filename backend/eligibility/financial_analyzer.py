"""Analyze statements in memory for the shared workflow or from explicit local inputs.

Derived metrics stay internal. Only the signed policy predicates are lender-facing.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from backend.eligibility.eligibility_metrics import calculate_suitability_metrics
from backend.eligibility.lender_rules import (
    ILLUSTRATIVE_PRESETS,
    LenderRuleConfig,
    evaluate_lender_rules,
    load_lender_rules,
)
from backend.storage.minimization import (
    DEFAULT_AUDIT_LOG_FILE,
    append_minimization_event,
    build_minimization_event,
)
from backend.storage.encryption import (
    EncryptionError,
    decrypt_json,
    is_encrypted_envelope,
    secure_delete,
    write_encrypted_json,
)
from backend.eligibility.transaction_processor import parse_rebit_xml_to_payload, process_financial_data

logger = logging.getLogger(__name__)

DEFAULT_INPUT_FILE = "runtime/legacy/financial_data.json.enc"
DEFAULT_OUTPUT_FILE = "runtime/reports/eligibility_analysis.json"


def _error_result(
    message: str,
    rules: Optional[LenderRuleConfig] = None,
) -> Dict[str, Any]:
    """Build a minimal, privacy-safe error payload preserving the output contract."""
    profile_block = None
    if rules is not None:
        profile_block = {
            "profile_name": rules.profile_name,
            "description": rules.description,
            "thresholds": {
                "minimum_average_monthly_income": rules.minimum_average_monthly_income,
                "minimum_income_consistency": rules.minimum_income_consistency,
                "maximum_emi_to_income_ratio": rules.maximum_emi_to_income_ratio,
                "emi_ratio_operator": rules.emi_ratio_operator,
                "maximum_nsf_count": rules.maximum_nsf_count,
                "minimum_account_balance": rules.minimum_account_balance,
            },
            "insufficient_data_policy": rules.insufficient_data_policy,
        }

    return {
        "analysis_status": "error",
        "currency": "INR",
        "analysis_period": {
            "months_observed": 0,
            "start_month": None,
            "end_month": None,
        },
        "metrics": {
            "average_monthly_income": None,
            "income_consistency": {
                "value": None,
                "rating": None,
                "coefficient_of_variation": None,
                "months_analyzed": 0,
                "method": "unavailable",
            },
            "emi_to_income_ratio": None,
            "nsf_count": None,
            "lowest_account_balance": None,
        },
        "metric_details": {},
        "lender_profile": profile_block,
        "lender_rule_results": {
            "minimum_income": None,
            "income_consistency": None,
            "emi_ratio": None,
            "nsf_limit": None,
            "minimum_balance": None,
        },
        "rule_details": {},
        "overall_suitability": "INSUFFICIENT_DATA",
        "data_quality": {},
        "errors": [message],
    }


def _determine_analysis_status(metric_details: Dict[str, Dict[str, Any]]) -> str:
    statuses = [info.get("status") for info in metric_details.values()]
    if statuses and all(s == "calculated" for s in statuses):
        return "completed"
    if any(s in {"calculated", "partial"} for s in statuses):
        return "partial"
    return "error"


def analyze_financial_data(
    raw_payload: Any,
    lender_rules: Union[LenderRuleConfig, Dict[str, Any], str, Path, None] = None,
) -> Dict[str, Any]:
    """Analyze an in-memory Setu AA financial payload and evaluate lender rules.

    Does not mutate ``raw_payload`` and never copies raw transactions into the output.
    """
    try:
        rules = load_lender_rules(lender_rules)
    except (FileNotFoundError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return _error_result(f"Invalid lender rules configuration: {exc}")

    processed = process_financial_data(raw_payload)
    metrics_payload = calculate_suitability_metrics(processed)
    evaluation = evaluate_lender_rules(metrics_payload["metrics"], rules)
    analysis_status = _determine_analysis_status(metrics_payload["metric_details"])

    errors: List[str] = []
    if processed.data_quality.accounts_detected == 0:
        errors.append("No accounts found in financial data.")
    elif processed.data_quality.valid_transaction_records == 0:
        errors.append("No valid transaction records found in financial data.")

    result: Dict[str, Any] = {
        "analysis_status": analysis_status,
        "currency": "INR",
        "analysis_period": {
            "months_observed": len(processed.observed_months),
            "start_month": processed.period_start_month,
            "end_month": processed.period_end_month,
        },
        "metrics": metrics_payload["metrics"],
        "metric_details": metrics_payload["metric_details"],
        "lender_profile": evaluation["lender_profile"],
        "lender_rule_results": evaluation["lender_rule_results"],
        "rule_details": evaluation["rule_details"],
        "overall_suitability": evaluation["overall_suitability"],
        "data_quality": asdict(processed.data_quality),
        "errors": errors,
    }

    logger.info(
        "Suitability analysis finished: status=%s overall=%s",
        result["analysis_status"],
        result["overall_suitability"],
    )
    return result


def build_zk_handoff_payload(analysis_result: Dict[str, Any]) -> Dict[str, Any]:
    """Return a read-only minimal JSON contract compatible with Rohith's crypto_zk module.

    Maps Elamaran's calculated suitability metrics to the exact field names expected by
    ``crypto_zk/sample_eligibility.json`` without invoking any cryptography or ZK code.
    """
    metrics = analysis_result.get("metrics") or {}
    return {
        "income_consistency": (metrics.get("income_consistency") or {}).get("value"),
        "avg_monthly_income": metrics.get("average_monthly_income"),
        "emi_to_income_ratio": metrics.get("emi_to_income_ratio"),
        "bounce_count": metrics.get("nsf_count"),
        "min_balance": metrics.get("lowest_account_balance"),
    }


def analyze_file(
    input_path: Union[str, Path] = DEFAULT_INPUT_FILE,
    output_path: Optional[Union[str, Path]] = DEFAULT_OUTPUT_FILE,
    rules: Union[LenderRuleConfig, Dict[str, Any], str, Path, None] = None,
    *,
    audit_log_path: Optional[Union[str, Path]] = None,
    delete_raw_after_analysis: bool = False,
    encrypt_output: bool = False,
    encryption_key: Optional[bytes] = None,
) -> Dict[str, Any]:
    """Read Setu AA JSON, encrypted ``.enc`` envelope, or ReBIT XML from disk and save minimal output.

    If ``audit_log_path`` is provided, appends a zero-PII DPDP data-minimization event.
    If ``delete_raw_after_analysis`` is True and analysis completes or is partial, securely
    overwrites and deletes the raw input file.
    If ``encrypt_output`` is True, writes the output wrapped in an AES-256-GCM envelope.
    """
    in_path = Path(input_path)
    loaded_rules: Optional[LenderRuleConfig] = None

    try:
        loaded_rules = load_lender_rules(rules)
    except (FileNotFoundError, json.JSONDecodeError, TypeError, ValueError) as exc:
        result = _error_result(f"Invalid lender rules configuration: {exc}")
        if output_path is not None:
            _write_output(output_path, result, encrypt=encrypt_output, key=encryption_key)
        return result

    raw_deleted = False

    if not in_path.exists():
        result = _error_result(f"Financial data file not found: {in_path.name}", loaded_rules)
    else:
        try:
            raw_text = in_path.read_text(encoding="utf-8")
        except OSError as exc:
            result = _error_result(f"Unable to read financial data file: {exc}", loaded_rules)
        else:
            stripped = raw_text.lstrip()
            if not stripped:
                result = _error_result("Financial data file is empty.", loaded_rules)
            elif in_path.suffix.lower() == ".xml" or stripped.startswith("<"):
                try:
                    xml_payload = parse_rebit_xml_to_payload(raw_text)
                except (ValueError, Exception) as exc:
                    result = _error_result(f"Malformed or unsupported XML payload: {exc}", loaded_rules)
                else:
                    result = analyze_financial_data(xml_payload, lender_rules=loaded_rules)
            else:
                try:
                    raw_payload = json.loads(raw_text)
                except json.JSONDecodeError as exc:
                    result = _error_result(
                        f"Malformed JSON in financial data file (line {exc.lineno}, column {exc.colno}).",
                        loaded_rules,
                    )
                else:
                    if is_encrypted_envelope(raw_payload) or in_path.suffix.lower() == ".enc":
                        try:
                            raw_payload = decrypt_json(
                                raw_payload,
                                aad=in_path.name,
                                key=encryption_key,
                            )
                        except EncryptionError as exc:
                            result = _error_result(f"Failed to decrypt financial data file: {exc}", loaded_rules)
                        else:
                            result = analyze_financial_data(raw_payload, lender_rules=loaded_rules)
                    else:
                        result = analyze_financial_data(raw_payload, lender_rules=loaded_rules)

    if output_path is not None:
        _write_output(output_path, result, encrypt=encrypt_output, key=encryption_key)

    if delete_raw_after_analysis and in_path.exists() and result.get("analysis_status") in {"completed", "partial"}:
        try:
            raw_deleted = secure_delete(in_path)
        except OSError as exc:
            logger.warning("Unable to delete raw financial data file: %s", type(exc).__name__)

    if audit_log_path is not None:
        dq = result.get("data_quality") or {}
        try:
            event = build_minimization_event(
                "output_minimized",
                source_path=in_path,
                output_path=output_path,
                analysis_status=result.get("analysis_status"),
                overall_suitability=result.get("overall_suitability"),
                accounts_detected=dq.get("accounts_detected"),
                valid_transactions=dq.get("valid_transaction_records"),
                raw_data_deleted=raw_deleted,
            )
            append_minimization_event(event, log_path=audit_log_path)
            if raw_deleted:
                append_minimization_event(
                    build_minimization_event(
                        "raw_data_deleted",
                        source_path=in_path,
                        raw_data_deleted=True,
                        notes="Raw financial data file removed after suitability metrics were extracted.",
                    ),
                    log_path=audit_log_path,
                )
        except OSError as exc:
            logger.warning("Unable to append minimization audit log: %s", type(exc).__name__)

    return result


def run_suitability_analysis_safely(
    input_path: Union[str, Path] = DEFAULT_INPUT_FILE,
    output_path: Union[str, Path] = DEFAULT_OUTPUT_FILE,
    rules: Union[LenderRuleConfig, Dict[str, Any], str, Path, None] = None,
) -> Optional[Dict[str, Any]]:
    """Optional local file analysis hook.

    Logs only aggregate status information and never exposes transaction details.
    """
    try:
        result = analyze_file(input_path=input_path, output_path=output_path, rules=rules)
        print(
            "[ANALYSIS] Status:",
            result.get("analysis_status"),
            "| Overall Suitability:",
            result.get("overall_suitability"),
            "| Saved to:",
            output_path,
        )
        return result
    except Exception as exc:  # pragma: no cover - defensive integration guard
        print("[ANALYSIS WARN] Suitability analysis could not complete:", type(exc).__name__)
        return None


def _write_json(path: Union[str, Path], data: Dict[str, Any]) -> None:
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)


def _write_output(
    path: Union[str, Path],
    data: Dict[str, Any],
    *,
    encrypt: bool = False,
    key: Optional[bytes] = None,
) -> None:
    if encrypt:
        write_encrypted_json(path, data, key=key)
    else:
        _write_json(path, data)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="MDLEV Suitability Analysis and Financial Data Analysis (Elamaran's module)"
    )
    parser.add_argument(
        "--input",
        default=DEFAULT_INPUT_FILE,
        help=f"Path to Setu AA financial JSON file (default: {DEFAULT_INPUT_FILE})",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT_FILE,
        help=f"Path to write minimal suitability output JSON (default: {DEFAULT_OUTPUT_FILE})",
    )
    parser.add_argument(
        "--rules",
        default=None,
        help="Optional path to custom lender rules JSON file.",
    )
    parser.add_argument(
        "--profile",
        default=None,
        choices=sorted(ILLUSTRATIVE_PRESETS.keys()),
        help="Illustrative lender rule preset (ignored if --rules is provided).",
    )
    parser.add_argument(
        "--print-only",
        action="store_true",
        help="Print the analysis JSON to stdout without writing the output file.",
    )
    parser.add_argument(
        "--emit-handoff",
        action="store_true",
        help="Include a read-only zk_handoff object matching Rohith's sample_eligibility.json keys.",
    )
    parser.add_argument(
        "--audit-log",
        default=None,
        help=f"Optional path to append minimization events to SQLite or an explicit JSONL log (e.g. {DEFAULT_AUDIT_LOG_FILE}).",
    )
    parser.add_argument(
        "--delete-raw",
        action="store_true",
        help="Securely overwrite and delete the raw input file after successful completed/partial analysis.",
    )
    parser.add_argument(
        "--encrypt-output",
        action="store_true",
        help="Encrypt the output JSON using AES-256-GCM (requires DATA_ENCRYPTION_KEY).",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable aggregate-only INFO logging (never prints transaction details).",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s: %(message)s",
    )

    rules_source = args.rules if args.rules else args.profile
    result = analyze_file(
        input_path=args.input,
        output_path=None if args.print_only else args.output,
        rules=rules_source,
        audit_log_path=args.audit_log,
        delete_raw_after_analysis=args.delete_raw,
        encrypt_output=args.encrypt_output,
    )

    output_obj = dict(result)
    if args.emit_handoff:
        output_obj["zk_handoff"] = build_zk_handoff_payload(result)

    if args.print_only:
        print(json.dumps(output_obj, indent=2))
    else:
        print(
            f"[OK] Analysis status: {result['analysis_status']} | "
            f"Overall suitability: {result['overall_suitability']} | "
            f"Output saved to: {args.output}"
        )
        if args.emit_handoff:
            print(json.dumps({"zk_handoff": output_obj["zk_handoff"]}, indent=2))

    return 0 if result["analysis_status"] in {"completed", "partial"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
