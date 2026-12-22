"""Configurable lender-specific suitability rule engine.

Part of Elamaran's module for Minimal-Disclosure Loan Eligibility Verification (MDLEV).
Evaluates calculated suitability metrics against a lender's configurable thresholds.
Does NOT implement cryptography, attestations, ZK proofs, or lender-side signature verification.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

VALID_EMI_OPERATORS = {"<", "<="}
VALID_INSUFFICIENT_POLICIES = {"INSUFFICIENT_DATA", "STRICT_FAIL"}


@dataclass
class LenderRuleConfig:
    """Configurable eligibility thresholds supplied by a lender.

    All numeric thresholds are optional (None disables that individual rule).
    Preset values below are illustrative only and are not universal mandates.
    """

    profile_name: str = "custom"
    description: str = "Custom lender-configured thresholds."
    minimum_average_monthly_income: Optional[float] = None
    minimum_income_consistency: Optional[float] = None
    maximum_emi_to_income_ratio: Optional[float] = None
    emi_ratio_operator: str = "<"
    maximum_nsf_count: Optional[int] = None
    minimum_account_balance: Optional[float] = None
    insufficient_data_policy: str = "INSUFFICIENT_DATA"

    def validate(self) -> None:
        if self.minimum_average_monthly_income is not None and self.minimum_average_monthly_income < 0:
            raise ValueError("minimum_average_monthly_income cannot be negative.")
        if self.minimum_income_consistency is not None and not (0.0 <= self.minimum_income_consistency <= 100.0):
            raise ValueError("minimum_income_consistency must be between 0 and 100.")
        if self.maximum_emi_to_income_ratio is not None and self.maximum_emi_to_income_ratio < 0:
            raise ValueError("maximum_emi_to_income_ratio cannot be negative.")
        if self.emi_ratio_operator not in VALID_EMI_OPERATORS:
            raise ValueError(f"emi_ratio_operator must be one of {sorted(VALID_EMI_OPERATORS)}.")
        if self.maximum_nsf_count is not None and self.maximum_nsf_count < 0:
            raise ValueError("maximum_nsf_count cannot be negative.")
        if self.insufficient_data_policy not in VALID_INSUFFICIENT_POLICIES:
            raise ValueError(
                f"insufficient_data_policy must be one of {sorted(VALID_INSUFFICIENT_POLICIES)}."
            )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# Illustrative presets only (configurable and not hardcoded as universal requirements).
ILLUSTRATIVE_PRESETS: Dict[str, LenderRuleConfig] = {
    "standard_salaried": LenderRuleConfig(
        profile_name="standard_salaried",
        description="Illustrative baseline thresholds for salaried personal loans.",
        minimum_average_monthly_income=25000.0,
        minimum_income_consistency=65.0,
        maximum_emi_to_income_ratio=40.0,
        emi_ratio_operator="<",
        maximum_nsf_count=2,
        minimum_account_balance=5000.0,
    ),
    "conservative_bank": LenderRuleConfig(
        profile_name="conservative_bank",
        description="Illustrative stricter thresholds for low-risk retail credit.",
        minimum_average_monthly_income=50000.0,
        minimum_income_consistency=80.0,
        maximum_emi_to_income_ratio=35.0,
        emi_ratio_operator="<=",
        maximum_nsf_count=0,
        minimum_account_balance=15000.0,
    ),
    "flexible_micro": LenderRuleConfig(
        profile_name="flexible_micro",
        description="Illustrative flexible thresholds for small-ticket or irregular-income borrowers.",
        minimum_average_monthly_income=15000.0,
        minimum_income_consistency=40.0,
        maximum_emi_to_income_ratio=50.0,
        emi_ratio_operator="<=",
        maximum_nsf_count=3,
        minimum_account_balance=2000.0,
    ),
}


def get_preset_rules(profile_name: str) -> LenderRuleConfig:
    if profile_name not in ILLUSTRATIVE_PRESETS:
        available = ", ".join(sorted(ILLUSTRATIVE_PRESETS))
        raise ValueError(f"Unknown lender profile '{profile_name}'. Available presets: {available}")
    return LenderRuleConfig(**ILLUSTRATIVE_PRESETS[profile_name].to_dict())


def load_lender_rules(
    source: Union[LenderRuleConfig, Dict[str, Any], str, Path, None],
) -> LenderRuleConfig:
    """Load and validate lender rules from a config object, dict, preset name, or JSON path."""
    if source is None:
        config = get_preset_rules("standard_salaried")
        config.validate()
        return config

    if isinstance(source, LenderRuleConfig):
        source.validate()
        return source

    if isinstance(source, dict):
        allowed = set(LenderRuleConfig.__dataclass_fields__.keys())
        unknown = set(source.keys()) - allowed
        if unknown:
            raise ValueError(f"Unknown lender rule field(s): {', '.join(sorted(unknown))}")
        # Support optional nested {"thresholds": {...}} convenience format
        config = LenderRuleConfig(**source)
        config.validate()
        return config

    if isinstance(source, (str, Path)):
        text = str(source)
        if text in ILLUSTRATIVE_PRESETS and not Path(text).exists():
            return get_preset_rules(text)
        path = Path(text)
        if not path.exists():
            raise FileNotFoundError(f"Lender rules file not found: {path}")
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError("Lender rules JSON file must contain an object.")
        return load_lender_rules(data)

    raise TypeError("Unsupported lender rules source type.")


def _evaluate_rule(
    metric_value: Optional[float],
    threshold: Optional[float],
    operator: str,
) -> Tuple[Optional[bool], str]:
    """Evaluate a single numeric rule safely.

    Returns (result, status) where result is True/False/None and status describes why.
    """
    if threshold is None:
        return None, "disabled"
    if metric_value is None:
        return None, "metric_unavailable"
    if operator == ">=":
        return metric_value >= threshold, "evaluated"
    if operator == "<=":
        return metric_value <= threshold, "evaluated"
    if operator == "<":
        return metric_value < threshold, "evaluated"
    if operator == ">":
        return metric_value > threshold, "evaluated"
    raise ValueError(f"Unsupported operator: {operator}")


def evaluate_lender_rules(
    metrics: Dict[str, Any],
    rules: LenderRuleConfig,
) -> Dict[str, Any]:
    """Compare calculated suitability metrics against configured lender thresholds."""
    rules.validate()

    avg_income = metrics.get("average_monthly_income")
    consistency_obj = metrics.get("income_consistency") or {}
    consistency_val = consistency_obj.get("value") if isinstance(consistency_obj, dict) else None
    emi_ratio = metrics.get("emi_to_income_ratio")
    nsf_count = metrics.get("nsf_count")
    lowest_balance = metrics.get("lowest_account_balance")

    checks = [
        ("minimum_income", avg_income, rules.minimum_average_monthly_income, ">="),
        ("income_consistency", consistency_val, rules.minimum_income_consistency, ">="),
        ("emi_ratio", emi_ratio, rules.maximum_emi_to_income_ratio, rules.emi_ratio_operator),
        ("nsf_limit", nsf_count, rules.maximum_nsf_count, "<="),
        ("minimum_balance", lowest_balance, rules.minimum_account_balance, ">="),
    ]

    rule_results: Dict[str, Optional[bool]] = {}
    rule_details: Dict[str, Dict[str, Any]] = {}
    missing_rules: List[str] = []
    failed_rules: List[str] = []

    for rule_name, actual, threshold, operator in checks:
        passed, eval_status = _evaluate_rule(actual, threshold, operator)
        rule_results[rule_name] = passed
        rule_details[rule_name] = {
            "operator": operator,
            "threshold": threshold,
            "status": eval_status,
            "passed": passed,
        }
        if eval_status == "metric_unavailable":
            missing_rules.append(rule_name)
        elif passed is False:
            failed_rules.append(rule_name)

    if failed_rules:
        overall = "NOT_SUITABLE"
    elif missing_rules:
        overall = "INSUFFICIENT_DATA" if rules.insufficient_data_policy == "INSUFFICIENT_DATA" else "NOT_SUITABLE"
    else:
        overall = "SUITABLE"

    return {
        "lender_profile": {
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
        },
        "lender_rule_results": rule_results,
        "rule_details": rule_details,
        "overall_suitability": overall,
    }
