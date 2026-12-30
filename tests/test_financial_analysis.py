"""Automated unit tests for Elamaran's MDLEV Suitability Analysis module.

Uses 100% synthetic financial data. Compatible with both `unittest` and `pytest`.
Run with:
    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

TESTS_DIR = Path(__file__).resolve().parent
MODULE_ROOT = TESTS_DIR.parent
for _p in (str(MODULE_ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from backend.eligibility.financial_analyzer import analyze_file, analyze_financial_data, build_zk_handoff_payload
from backend.eligibility.lender_rules import LenderRuleConfig, get_preset_rules
import synthetic_data


class TestFinancialSuitabilityAnalysis(unittest.TestCase):
    def test_01_regular_monthly_salary(self) -> None:
        raw = synthetic_data.scenario_regular_salaried()
        snapshot_before = copy.deepcopy(raw)

        result = analyze_financial_data(raw, lender_rules=get_preset_rules("standard_salaried"))

        # Original payload must never be mutated
        self.assertEqual(raw, snapshot_before)
        self.assertEqual(result["analysis_status"], "completed")
        self.assertEqual(result["overall_suitability"], "SUITABLE")

        # Refunds, cashbacks, and self-transfers must NOT be counted as income
        metrics = result["metrics"]
        self.assertEqual(metrics["average_monthly_income"], 50000.0)
        self.assertEqual(metrics["income_consistency"]["value"], 100.0)
        self.assertEqual(metrics["income_consistency"]["rating"], "VERY_CONSISTENT")
        self.assertEqual(metrics["emi_to_income_ratio"], 24.0)  # 12000 / 50000 * 100
        self.assertEqual(metrics["nsf_count"], 0)
        self.assertEqual(metrics["lowest_account_balance"], 37000.0)
        self.assertEqual(result["data_quality"]["unclassified_credit_count"], 3)

        self.assertTrue(all(result["lender_rule_results"].values()))

    def test_02_irregular_income(self) -> None:
        raw = synthetic_data.scenario_irregular_income()
        result = analyze_financial_data(raw, lender_rules=get_preset_rules("standard_salaried"))

        metrics = result["metrics"]
        # (60000 + 0 + 15000) / 3 = 25000 (loan disbursement refund excluded!)
        self.assertEqual(metrics["average_monthly_income"], 25000.0)
        # Monthly income [60000, 0, 15000] -> high CV -> low consistency score
        self.assertIsNotNone(metrics["income_consistency"]["value"])
        self.assertLess(metrics["income_consistency"]["value"], 40.0)
        self.assertEqual(metrics["income_consistency"]["rating"], "IRREGULAR")
        self.assertFalse(result["lender_rule_results"]["income_consistency"])
        self.assertEqual(result["overall_suitability"], "NOT_SUITABLE")

    def test_03_high_emi_obligations(self) -> None:
        raw = synthetic_data.scenario_high_emi()
        result = analyze_financial_data(raw, lender_rules=get_preset_rules("standard_salaried"))

        metrics = result["metrics"]
        self.assertEqual(metrics["average_monthly_income"], 40000.0)
        # (15000 + 9000) / 40000 * 100 = 60%
        self.assertEqual(metrics["emi_to_income_ratio"], 60.0)
        self.assertFalse(result["lender_rule_results"]["emi_ratio"])
        self.assertEqual(result["overall_suitability"], "NOT_SUITABLE")

    def test_04_multiple_nsf_events_deduplicated(self) -> None:
        raw = synthetic_data.scenario_multiple_nsf_with_duplicates()
        result = analyze_financial_data(raw, lender_rules=get_preset_rules("standard_salaried"))

        metrics = result["metrics"]
        # Event 1 (chq bounce + return fee on CHQ900112) = 1
        # Event 2 (duplicate txnId S4-04 removed) = 1
        # Event 3 (ECS failure in Nov) = 1
        self.assertEqual(metrics["nsf_count"], 3)
        self.assertEqual(result["data_quality"]["duplicate_transactions_removed"], 1)
        self.assertEqual(result["data_quality"]["duplicate_nsf_events_merged"], 1)
        self.assertFalse(result["lender_rule_results"]["nsf_limit"])
        self.assertEqual(result["overall_suitability"], "NOT_SUITABLE")

    def test_05_low_account_balance(self) -> None:
        raw = synthetic_data.scenario_low_balance()
        result = analyze_financial_data(raw, lender_rules=get_preset_rules("standard_salaried"))

        metrics = result["metrics"]
        self.assertEqual(metrics["lowest_account_balance"], 1250.5)
        self.assertFalse(result["lender_rule_results"]["minimum_balance"])
        self.assertEqual(result["overall_suitability"], "NOT_SUITABLE")

    def test_06_missing_transaction_descriptions(self) -> None:
        raw = synthetic_data.scenario_missing_descriptions()
        result = analyze_financial_data(raw, lender_rules=get_preset_rules("standard_salaried"))

        metrics = result["metrics"]
        self.assertEqual(result["data_quality"]["missing_description_count"], 4)
        # Must report unavailable instead of inventing false zero income / zero NSF
        self.assertIsNone(metrics["average_monthly_income"])
        self.assertIsNone(metrics["income_consistency"]["value"])
        self.assertIsNone(metrics["emi_to_income_ratio"])
        self.assertIsNone(metrics["nsf_count"])
        # Balance IS present on transactions, so lowest balance should still be calculated
        self.assertEqual(metrics["lowest_account_balance"], 35000.0)
        self.assertEqual(result["analysis_status"], "partial")
        self.assertEqual(result["overall_suitability"], "INSUFFICIENT_DATA")

    def test_07_missing_account_balances(self) -> None:
        raw = synthetic_data.scenario_missing_balances()
        result = analyze_financial_data(raw, lender_rules=get_preset_rules("standard_salaried"))

        metrics = result["metrics"]
        self.assertIsNone(metrics["lowest_account_balance"])
        self.assertEqual(result["metric_details"]["lowest_account_balance"]["status"], "unavailable")
        self.assertEqual(result["analysis_status"], "partial")
        self.assertIsNone(result["lender_rule_results"]["minimum_balance"])
        self.assertEqual(result["overall_suitability"], "INSUFFICIENT_DATA")

    def test_08_empty_and_malformed_financial_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            empty_path = Path(tmp) / "empty.json"
            empty_path.write_text("", encoding="utf-8")
            out_path = Path(tmp) / "eligibility_analysis.json"

            empty_res = analyze_file(empty_path, out_path)
            self.assertEqual(empty_res["analysis_status"], "error")
            self.assertEqual(empty_res["overall_suitability"], "INSUFFICIENT_DATA")
            self.assertTrue(out_path.exists())
            self.assertTrue(empty_res["errors"])

            bad_path = Path(tmp) / "malformed.json"
            bad_path.write_text("{not valid json", encoding="utf-8")
            bad_res = analyze_file(bad_path, out_path)
            self.assertEqual(bad_res["analysis_status"], "error")
            self.assertIn("Malformed JSON", bad_res["errors"][0])

    def test_09_multiple_bank_accounts(self) -> None:
        raw = synthetic_data.scenario_multiple_accounts()
        result = analyze_financial_data(raw, lender_rules=get_preset_rules("standard_salaried"))

        self.assertEqual(result["data_quality"]["accounts_detected"], 2)
        metrics = result["metrics"]
        # Monthly income: (40000 salary + 10000 rental) = 50000 both months
        self.assertEqual(metrics["average_monthly_income"], 50000.0)
        self.assertEqual(metrics["income_consistency"]["value"], 100.0)
        # Monthly EMI: 10000 / 50000 * 100 = 20%
        self.assertEqual(metrics["emi_to_income_ratio"], 20.0)
        # Lowest balance across both accounts is account 2's 3500.0
        self.assertEqual(metrics["lowest_account_balance"], 3500.0)
        self.assertFalse(result["lender_rule_results"]["minimum_balance"])

    def test_10_invalid_or_incomplete_transaction_records(self) -> None:
        raw = synthetic_data.scenario_invalid_records()
        result = analyze_financial_data(raw, lender_rules=get_preset_rules("standard_salaried"))

        self.assertEqual(result["data_quality"]["skipped_invalid_transactions"], 5)
        self.assertEqual(result["data_quality"]["valid_transaction_records"], 3)
        self.assertEqual(result["metrics"]["average_monthly_income"], 30000.0)
        self.assertEqual(result["metrics"]["emi_to_income_ratio"], 10.0)  # 3000 avg EMI / 30000
        self.assertEqual(result["metrics"]["lowest_account_balance"], 35000.0)

    def test_11_opening_balance_reconstruction(self) -> None:
        raw = synthetic_data.scenario_opening_balance_reconstruction()
        result = analyze_financial_data(raw)

        self.assertEqual(
            result["metric_details"]["lowest_account_balance"]["method"],
            "reconstructed_from_opening_balance",
        )
        # 10,000 + 30,000 - 32,000 = 8,000
        self.assertEqual(result["metrics"]["lowest_account_balance"], 8000.0)

    def test_12_single_month_income_consistency_unavailable(self) -> None:
        raw = synthetic_data._make_setu_v2_payload(
            [
                synthetic_data._make_account(
                    "1012",
                    [
                        synthetic_data._txn(
                            "ONE-01",
                            "2026-11-01",
                            "CREDIT",
                            "45000.00",
                            "NEFT/SALARY/SYNTH CO",
                            "55000.00",
                        )
                    ],
                )
            ]
        )
        result = analyze_financial_data(raw)
        self.assertIsNone(result["metrics"]["income_consistency"]["value"])
        self.assertEqual(result["metric_details"]["income_consistency"]["status"], "unavailable")

    def test_13_zero_income_prevents_division_by_zero(self) -> None:
        raw = synthetic_data._make_setu_v2_payload(
            [
                synthetic_data._make_account(
                    "1013",
                    [
                        synthetic_data._txn(
                            "Z-01",
                            "2026-09-05",
                            "DEBIT",
                            "8000.00",
                            "NACH/PERSONAL LOAN EMI",
                            "12000.00",
                        ),
                        synthetic_data._txn(
                            "Z-02",
                            "2026-10-05",
                            "DEBIT",
                            "8000.00",
                            "NACH/PERSONAL LOAN EMI",
                            "4000.00",
                        ),
                    ],
                )
            ]
        )
        result = analyze_financial_data(raw)
        self.assertEqual(result["metrics"]["average_monthly_income"], 0.0)
        self.assertIsNone(result["metrics"]["emi_to_income_ratio"])
        self.assertEqual(result["metric_details"]["emi_to_income_ratio"]["status"], "unavailable")

    def test_14_custom_configurable_lender_rules_and_strict_operator(self) -> None:
        raw = synthetic_data.scenario_regular_salaried()  # EMI ratio is 24%, income 50k
        strict = LenderRuleConfig(
            profile_name="strict_custom",
            minimum_average_monthly_income=60000.0,
            maximum_emi_to_income_ratio=24.0,
            emi_ratio_operator="<",
            maximum_nsf_count=0,
            minimum_account_balance=10000.0,
        )
        result = analyze_financial_data(raw, lender_rules=strict)
        self.assertFalse(result["lender_rule_results"]["minimum_income"])
        self.assertFalse(result["lender_rule_results"]["emi_ratio"])  # 24.0 is not < 24.0
        self.assertTrue(result["lender_rule_results"]["nsf_limit"])
        self.assertTrue(result["lender_rule_results"]["minimum_balance"])
        self.assertIsNone(result["lender_rule_results"]["income_consistency"])  # disabled
        self.assertEqual(result["overall_suitability"], "NOT_SUITABLE")

    def test_15_privacy_minimal_disclosure_and_zk_handoff_contract(self) -> None:
        raw = synthetic_data.scenario_regular_salaried()
        result = analyze_financial_data(raw)
        serialized = json.dumps(result)

        # Ensure raw narrations, account numbers, and transaction IDs never leak into output
        for forbidden in ("SYNTH CORP", "AMAZON REFUND", "XXXXXX1001", "SYNTH-LINK-1001", "S1-01", '"narration":', '"maskedAccNumber":', '"linkRefNumber":', '"txnId":'):
            self.assertNotIn(forbidden, serialized)
        self.assertNotIn("transactions", result)
        self.assertNotIn("fips", result)

        # Verify read-only handoff matches Rohith's sample_eligibility.json keys
        handoff = build_zk_handoff_payload(result)
        self.assertEqual(
            set(handoff.keys()),
            {"income_consistency", "avg_monthly_income", "emi_to_income_ratio", "bounce_count", "min_balance"},
        )
        self.assertEqual(handoff["avg_monthly_income"], 50000.0)
        self.assertEqual(handoff["emi_to_income_ratio"], 24.0)
        self.assertEqual(handoff["bounce_count"], 0)
        self.assertEqual(handoff["min_balance"], 37000.0)

    def test_16_dpdp_minimization_log_and_raw_deletion(self) -> None:
        raw = synthetic_data.scenario_regular_salaried()
        with tempfile.TemporaryDirectory() as tmp:
            in_path = Path(tmp) / "financial_data.json"
            out_path = Path(tmp) / "eligibility_analysis.json"
            log_path = Path(tmp) / "data_minimization_log.jsonl"
            in_path.write_text(json.dumps(raw), encoding="utf-8")

            result = analyze_file(
                input_path=in_path,
                output_path=out_path,
                audit_log_path=log_path,
                delete_raw_after_analysis=True,
            )

            self.assertEqual(result["analysis_status"], "completed")
            self.assertFalse(in_path.exists())
            self.assertTrue(out_path.exists())
            self.assertTrue(log_path.exists())

            log_text = log_path.read_text(encoding="utf-8")
            events = [json.loads(line) for line in log_text.strip().splitlines()]
            self.assertEqual([e["event_type"] for e in events], ["output_minimized", "raw_data_deleted"])
            # Ensure zero PII, narrations, or raw amounts appear in audit logs
            for forbidden in ("SYNTH CORP", "AMAZON REFUND", "XXXXXX1001", "50000", "financial_data.json"):
                self.assertNotIn(forbidden, log_text)

    def test_17_rebit_xml_parsing_and_dtd_rejection(self) -> None:
        sample_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <Account xmlns="http://api.rebit.org.in/FISchema/deposit" type="SAVINGS" maskedAccNumber="XXXXXX9999">
          <Summary currentBalance="42000.00" currency="INR" type="SAVINGS" />
          <Transactions>
            <Transaction txnId="X1" type="CREDIT" amount="40000.00" valueDate="2026-09-01" currentBalance="50000.00" narration="NEFT/SALARY/SYNTH XML" />
            <Transaction txnId="X2" type="DEBIT" amount="8000.00" valueDate="2026-09-10" currentBalance="42000.00" narration="NACH/HOME LOAN EMI" />
            <Transaction txnId="X3" type="CREDIT" amount="40000.00" valueDate="2026-10-01" currentBalance="82000.00" narration="NEFT/SALARY/SYNTH XML" />
            <Transaction txnId="X4" type="DEBIT" amount="8000.00" valueDate="2026-10-10" currentBalance="74000.00" narration="NACH/HOME LOAN EMI" />
          </Transactions>
        </Account>
        """
        dtd_xml = '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><Account>&xxe;</Account>'
        with tempfile.TemporaryDirectory() as tmp:
            xml_path = Path(tmp) / "deposit.xml"
            xml_path.write_text(sample_xml, encoding="utf-8")
            result = analyze_file(input_path=xml_path, output_path=None)
            self.assertEqual(result["analysis_status"], "completed")
            self.assertEqual(result["metrics"]["average_monthly_income"], 40000.0)
            self.assertEqual(result["metrics"]["emi_to_income_ratio"], 20.0)
            self.assertEqual(result["metrics"]["lowest_account_balance"], 42000.0)

            bad_xml_path = Path(tmp) / "bad.xml"
            bad_xml_path.write_text(dtd_xml, encoding="utf-8")
            bad_result = analyze_file(input_path=bad_xml_path, output_path=None)
            self.assertEqual(bad_result["analysis_status"], "error")
            self.assertIn("DTD", bad_result["errors"][0])

    def test_18_setu_v2_nested_schema_and_ambiguous_credits(self) -> None:
        nested_payload = {
            "id": "SYNTH-SETU-NESTED",
            "status": "COMPLETED",
            "format": "json",
            "fips": [
                {
                    "fipID": "synth-fip-2",
                    "accounts": [
                        {
                            "FIstatus": "READY",
                            "data": {
                                "account": {
                                    "linkedAccRef": "SYNTH-REF-001",
                                    "maskedAccNumber": "XXXXXXXX1234",
                                    "type": "deposit",
                                    "summary": {
                                        "currency": "INR",
                                        "currentBalance": "25000.00",
                                        "pending": {"amount": "1500.00", "transactionType": "DEBIT"},
                                        "type": "SAVINGS",
                                    },
                                    "transactions": {
                                        "transaction": [
                                            {
                                                "txnId": "SN-1",
                                                "type": "CREDIT",
                                                "mode": "CARD",
                                                "amount": "20000.00",
                                                "currentBalance": "30000.00",
                                                "narration": "CARD/CR/1001/Synthetic Person/ABCD/1234",
                                                "transactionTimestamp": "2026-09-10T10:00:00+00:00",
                                                "valueDate": "2026-09-10",
                                            },
                                            {
                                                "txnId": "SN-2",
                                                "type": "DEBIT",
                                                "mode": "FT",
                                                "amount": "28500.00",
                                                "currentBalance": "1500.00",
                                                "narration": "FT/DE/1002/Jivin Acharya/WXYZ/5678",
                                                "transactionTimestamp": "2026-10-10T10:00:00+00:00",
                                                "valueDate": "2026-10-10",
                                            },
                                        ]
                                    },
                                }
                            },
                        }
                    ],
                }
            ],
        }
        result = analyze_financial_data(nested_payload, lender_rules=get_preset_rules("standard_salaried"))
        self.assertEqual(result["analysis_status"], "partial")
        self.assertIsNone(result["metrics"]["average_monthly_income"])
        self.assertEqual(result["metric_details"]["average_monthly_income"]["status"], "unavailable")
        self.assertEqual(result["data_quality"]["ambiguous_credit_count"], 1)
        self.assertTrue(result["data_quality"]["pending_transactions_present"])
        # 'Acharya' must NOT falsely match ACH return/NSF
        self.assertEqual(result["metrics"]["nsf_count"], 0)
        self.assertEqual(result["metrics"]["lowest_account_balance"], 1500.0)
        self.assertIsNone(result["lender_rule_results"]["minimum_income"])
        self.assertFalse(result["lender_rule_results"]["minimum_balance"])
        self.assertEqual(result["overall_suitability"], "NOT_SUITABLE")


if __name__ == "__main__":
    unittest.main()
