"""Phase 1.1: the new risk protections, on the account template as shipped.
Every number is worked out by hand in the comments. Simulation only."""

import copy
import json
import os
import sys
import unittest

from _load import ROOT

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import costs as CO  # noqa: E402
from tradercore import contracts as C  # noqa: E402
from tradercore import risk as R  # noqa: E402

with open(os.path.join(ROOT, "trader-prop", "accounts.example.json"), encoding="utf-8") as fh:
    DOC = json.load(fh)
TEMPLATE = DOC["accounts"][0]


def rules(**changes):
    r = copy.deepcopy(TEMPLATE)
    for k, v in changes.items():
        r[k] = v
    return r


def policy(**changes):
    r = rules()
    r["risk_policy"].update(changes)
    return r


class SafetyMargin(unittest.TestCase):
    def test_template_keeps_20_percent_unused(self):
        r = rules()
        b = R.trade_budget(r, R.new_state(r))
        # drawdown 2,000 - 20 % (400) = 1,600; daily 1,000 - 20 % (200) = 800 -> buffer 800
        self.assertEqual(b["safety_margin_usd"], "400.00")
        self.assertEqual(b["internal_drawdown_left"], "1600.00")
        self.assertEqual(b["internal_daily_left"], "800.00")
        self.assertEqual(b["buffer"], "800.00")
        self.assertEqual(b["budget"], "80.00")                     # 10 % of 800
        self.assertEqual(b["drawdown_left"], "2000")               # the real figures are still shown

    def test_margin_eats_the_buffer_before_the_firm_would(self):
        r = rules(daily_loss_limit=None)
        s = R.new_state(r)
        s["balance"] = "48300"                                      # 300 above liquidation 48,000
        b = R.buffer(r, s)
        # 300 left, margin 400 -> nothing to risk although the firm would allow 300
        self.assertEqual((b["drawdown_left"], b["buffer"]), ("300", "0"))
        d = R.size(r, s, "MNQZ26", "buy", "21000.00", "20990.00")
        self.assertEqual(d["verdict"], "BLOCK")

    def test_margin_is_configurable_and_validated(self):
        r = policy(safety_margin_pct="50")
        self.assertEqual(R.buffer(r, R.new_state(r))["buffer"], "500.00")      # min(1000, 500)
        for bad in ("100", "-1", "abc"):
            with self.assertRaises(Exception, msg=bad):
                R.validate_rules(policy(safety_margin_pct=bad))


class TradeCeiling(unittest.TestCase):
    def test_one_trade_never_takes_more_than_half(self):
        r = policy(max_risk_pct_of_buffer="100", max_risk_usd_per_trade="5000")
        b = R.trade_budget(r, R.new_state(r))
        # 100 % of 800 would be 800; the ceiling is 50 % -> 400
        self.assertEqual(b["budget"], "400.00")
        self.assertIn("internal risk budget", b["budget_bound_by"])

    def test_ceiling_above_50_is_refused_in_simulation(self):
        for bad in ("51", "100", "0"):
            with self.assertRaises(Exception, msg=bad):
                R.validate_rules(policy(max_trade_share_pct=bad))
        R.validate_rules(policy(max_trade_share_pct="50"))

    def test_missing_ceiling_defaults_to_50(self):
        r = rules()
        del r["risk_policy"]["max_trade_share_pct"]
        r["risk_policy"].update(max_risk_pct_of_buffer="90", max_risk_usd_per_trade="5000")
        self.assertEqual(R.trade_budget(r, R.new_state(r))["budget"], "400.00")


class ContractLimits(unittest.TestCase):
    def test_cap_per_trade_whatever_the_stop(self):
        r = policy(max_risk_pct_of_buffer="50", max_risk_usd_per_trade="5000")
        # stop 2.00 points = 8 ticks = $4.00 + $4.04 costs = $8.04; budget 400 -> 49 by risk
        d = R.size(r, R.new_state(r), "MNQZ26", "buy", "21000.00", "20998.00")
        self.assertEqual(d["qty_by_risk"], 49)
        self.assertEqual(d["qty"], 10)
        self.assertIn("max contracts per trade", d["bound_by"])
        self.assertEqual(d["verdict"], "OK")

    def test_minimum_stop_distance(self):
        r = rules()
        d = R.size(r, R.new_state(r), "MNQZ26", "buy", "21000.00", "20999.00")   # 4 ticks < 8
        self.assertEqual(d["verdict"], "BLOCK")
        self.assertIn("8-tick minimum", " ".join(d["reasons"]))
        ok = R.size(r, R.new_state(r), "MNQZ26", "buy", "21000.00", "20998.00")  # 8 ticks
        self.assertNotIn("minimum", " ".join(ok["reasons"]))

    def test_minis_capped_at_one_per_trade(self):
        r = policy(max_risk_pct_of_buffer="50", max_risk_usd_per_trade="5000")
        d = R.size(r, R.new_state(r), "MESZ26", "buy", "6000.00", "5999.00")
        self.assertLessEqual(d["qty"], 10)
        e = R.size(r, R.new_state(r), "ESZ26", "buy", "6000.00", "5999.00")
        self.assertLessEqual(e["qty"], 1)

    def test_limits_must_be_whole_numbers(self):
        with self.assertRaises(Exception):
            R.validate_rules(rules(max_contracts_per_trade={"MNQ": 2.5}))


class Costs(unittest.TestCase):
    def test_itemised_costs_per_side(self):
        cm = CO.model(CO.for_root(TEMPLATE["costs"], "MNQ"), C.get_spec("MNQ"))
        # open: 0.50 commission + 0.52 fees + 1 spread tick 0.50 + 1 slippage tick 0.50 = 2.02
        self.assertEqual(cm["open_usd"], "2.02")
        self.assertEqual(cm["close_usd"], "2.02")
        self.assertEqual(cm["round_turn_usd"], "4.04")
        self.assertFalse(cm["legacy_form"])

    def test_placeholders_are_flagged_unverified(self):
        cm = CO.model(CO.for_root(TEMPLATE["costs"], "MES"), C.get_spec("MES"))
        self.assertIn("commission_open", cm["unverified"])
        self.assertIn("exchange_fees_per_side", cm["unverified"])
        self.assertIsNone(cm["source"])
        d = R.size(rules(), R.new_state(rules()), "MESZ26", "buy", "6000.00", "5998.00")
        self.assertTrue(d["costs_unverified"])

    def test_legacy_round_turn_is_unverified(self):
        cm = CO.model({"commission_round_turn": "1.00", "slippage_ticks": 2}, C.get_spec("MNQ"))
        self.assertTrue(cm["legacy_form"])
        self.assertEqual(cm["round_turn_usd"], "2.00")            # 1.00 + 2 ticks x 0.50, once
        self.assertTrue(cm["unverified"])

    def test_bad_costs_block_the_trade(self):
        r = rules()
        r["costs"]["MNQ"]["commission_open"] = "-1"
        d = R.size(r, R.new_state(r), "MNQZ26", "buy", "21000.00", "20990.00")
        self.assertEqual(d["verdict"], "BLOCK")
        self.assertIn("costs", " ".join(d["reasons"]))

    def test_open_pnl_from_the_marks_reduces_the_buffer(self):
        r = rules(daily_loss_limit=None)
        s = R.new_state(r)
        s["open_pnl"] = "-1000"
        # equity 49,000, liquidation 48,000, left 1,000 - margin 400 = 600
        self.assertEqual(R.buffer(r, s)["buffer"], "600.00")


if __name__ == "__main__":
    unittest.main()
