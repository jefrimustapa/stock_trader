"""Unit & BVA tests for complete Paperclip prompt fields and legacy alias normalization."""
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.agent_pipeline import _normalize_deliberation_aliases
from src.paperclip_dispatcher import PaperclipDispatcher


def _extract_analysis_example(desc: str) -> dict:
    match = re.search(r'"analysis":\s*(\{.*?\})\s*\}\s*\]', desc, re.DOTALL)
    if match:
        return json.loads(match.group(1))
    match_l3 = re.search(r'"analysis":\s*(\{.*\})\s*,\s*"wake_next"', desc, re.DOTALL)
    if match_l3:
        return json.loads(match_l3.group(1))
    raise AssertionError(f"Could not extract analysis JSON example from prompt:\n{desc}")


class TestDispatcherPromptFields(unittest.TestCase):
    def setUp(self):
        self.dispatcher = PaperclipDispatcher(bridge_base_url="http://bridge:8000")

    def test_tariq_prompt_contains_all_ui_fields(self):
        _, desc = self.dispatcher._build_l1_task_spec("tariq", "CYC-1", "BUY", ["US.NVDA"])
        ex = _extract_analysis_example(desc)
        required = {
            "trading_mode",
            "s_tech",
            "passed",
            "wyckoff_phase",
            "smc_fvg_confluence",
            "support_level",
            "resistance_level",
            "structural_breakdown",
            "notes",
        }
        self.assertTrue(required.issubset(ex.keys()), f"Missing: {required - set(ex.keys())}")

    def test_nawwar_prompt_contains_all_ui_fields(self):
        _, desc = self.dispatcher._build_l1_task_spec("nawwar", "CYC-1", "BUY", ["US.NVDA"])
        ex = _extract_analysis_example(desc)
        required = {
            "trading_mode",
            "s_sent_norm",
            "s_sent_raw",
            "sentiment_label",
            "passed",
            "earnings_within_5d",
            "fomc_macro_risk",
            "buyout_hard_block",
            "news_source",
            "news_headline",
            "notes",
        }
        self.assertTrue(required.issubset(ex.keys()), f"Missing: {required - set(ex.keys())}")

    def test_haziq_prompt_contains_all_ui_fields_across_flows(self):
        buy_required = {
            "trading_mode",
            "s_total",
            "passed",
            "entry_price",
            "stop_loss_price",
            "take_profit_price",
            "allocated_shares",
            "position_value",
            "account_equity_used",
            "quantity",
            "thesis",
        }
        for flow in ("BUY", "MIXED"):
            with self.subTest(flow=flow):
                _, desc = self.dispatcher._build_l2_task_spec("CYC-1", flow, ["US.NVDA"], [])
                ex = _extract_analysis_example(desc)
                self.assertTrue(buy_required.issubset(ex.keys()), f"Missing: {buy_required - set(ex.keys())}")

        _, sell_desc = self.dispatcher._build_l2_task_spec("CYC-1", "SELL", ["US.NVDA"], [])
        sell_ex = _extract_analysis_example(sell_desc)
        self.assertTrue({"trading_mode", "held_action", "quantity", "thesis", "reason"}.issubset(sell_ex.keys()))
        self.assertIn("quantity", sell_desc)

    def test_danial_prompt_contains_notes_and_1_0_risk_example(self):
        _, desc = self.dispatcher._build_l3_task_spec("CYC-1", "US.NVDA", {"symbol": "US.NVDA"})
        ex = _extract_analysis_example(desc)
        self.assertTrue({"passed", "rule_checks", "notes", "rejection_reason", "order_request"}.issubset(ex.keys()))
        self.assertIn("Risk 1.0% <= 1.0%", ex["rule_checks"][0]["detail"])
        self.assertNotIn("Risk 1.5%", desc)


class TestNormalizeDeliberationAliasesBVA(unittest.TestCase):
    def test_non_dict_passthrough(self):
        self.assertIsNone(_normalize_deliberation_aliases("tariq", None))
        self.assertEqual(_normalize_deliberation_aliases("haziq", "raw"), "raw")
        self.assertEqual(_normalize_deliberation_aliases("danial", [1, 2]), [1, 2])

    def test_notes_alias_and_whitespace_without_mutation(self):
        for agent in ("tariq", "nawwar", "danial"):
            orig = {"rationale": "Legacy text", "notes": "   "}
            res = _normalize_deliberation_aliases(agent, orig)
            self.assertEqual(res["notes"], "Legacy text")
            self.assertEqual(orig["notes"], "   ")

            explicit = {"rationale": "Legacy", "notes": "Canonical"}
            self.assertEqual(_normalize_deliberation_aliases(agent, explicit)["notes"], "Canonical")

    def test_haziq_buy_derives_shares_and_position_value(self):
        orig = {"rationale": "BUY plan", "quantity": 10, "entry_price": 5.14}
        res = _normalize_deliberation_aliases("haziq", orig, flow_type="BUY")
        self.assertEqual(res["thesis"], "BUY plan")
        self.assertEqual(res["allocated_shares"], 10)
        self.assertEqual(res["position_value"], 51.4)
        self.assertNotIn("allocated_shares", orig)

    def test_haziq_sell_does_not_map_quantity_to_allocated_shares(self):
        orig = {"held_action": "EXIT_REQUEST", "reason": "Stop hit", "quantity": 10, "entry_price": 5.14}
        res = _normalize_deliberation_aliases("haziq", orig, flow_type="SELL")
        self.assertEqual(res["thesis"], "Stop hit")
        self.assertNotIn("allocated_shares", res)
        self.assertNotIn("position_value", res)

        # Even if flow_type is MIXED/BUY, held_action HOLD/EXIT_REQUEST must not map exit quantity
        mixed_res = _normalize_deliberation_aliases("haziq", orig, flow_type="MIXED")
        self.assertNotIn("allocated_shares", mixed_res)
        self.assertNotIn("position_value", mixed_res)

    def test_haziq_empty_string_backfills_shares_and_value(self):
        res = _normalize_deliberation_aliases(
            "haziq",
            {"allocated_shares": "", "position_value": "", "quantity": 4, "entry_price": 12.5},
            flow_type="BUY",
        )
        self.assertEqual(res["allocated_shares"], 4)
        self.assertEqual(res["position_value"], 50.0)

    def test_haziq_invalid_types_and_zero_boundary(self):
        # Zero shares is valid for rejected BUY candidates
        zero_res = _normalize_deliberation_aliases(
            "haziq", {"quantity": 0, "entry_price": 12.5}, flow_type="BUY"
        )
        self.assertEqual(zero_res["allocated_shares"], 0)
        self.assertEqual(zero_res["position_value"], 0.0)

        # Reject bool, strings, fractional floats, NaN, Inf, negatives
        for bad_qty in (True, False, "10", 1.5, -1, float("nan"), float("inf")):
            with self.subTest(bad_qty=bad_qty):
                res = _normalize_deliberation_aliases(
                    "haziq", {"quantity": bad_qty, "entry_price": 10.0}, flow_type="BUY"
                )
                self.assertNotIn("allocated_shares", res)
                self.assertNotIn("position_value", res)

        for bad_entry in (True, "10.0", 0, -5.0, float("nan"), float("inf")):
            with self.subTest(bad_entry=bad_entry):
                res = _normalize_deliberation_aliases(
                    "haziq", {"allocated_shares": 5, "entry_price": bad_entry}, flow_type="BUY"
                )
                self.assertNotIn("position_value", res)

    def test_haziq_explicit_values_never_overwritten(self):
        orig = {
            "thesis": "Explicit thesis",
            "rationale": "Fallback",
            "allocated_shares": 7,
            "quantity": 99,
            "position_value": 123.45,
            "entry_price": 10.0,
        }
        res = _normalize_deliberation_aliases("haziq", orig, flow_type="BUY")
        self.assertEqual(res["thesis"], "Explicit thesis")
        self.assertEqual(res["allocated_shares"], 7)
        self.assertEqual(res["position_value"], 123.45)


if __name__ == "__main__":
    unittest.main()
