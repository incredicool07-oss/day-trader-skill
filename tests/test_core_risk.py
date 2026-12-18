"""Phase 0: tradercore.risk, sizing from the drawdown left. Every number below
is worked out by hand in the comments."""

import copy
import json
import os
import sys
import unittest
from decimal import Decimal

from _load import ROOT

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import risk as R  # noqa: E402

from _policy import base_formula  # noqa: E402

D = Decimal
with open(os.path.join(ROOT, "trader-prop", "accounts.example.json"), encoding="utf-8") as fh:
    TEMPLATE = base_formula(json.load(fh)["accounts"][0])   # Phase 1.1: see tests/_policy.py


def rules(**changes):
    r = copy.deepcopy(TEMPLATE)
    for k, v in changes.items():
        r[k] = v
    return r


class Buffer(unittest.TestCase):
    def test_fresh_account(self):
        r = rules()
        b = R.trade_budget(r, R.new_state(r))
        # 50,000 - 2,000 = 48,000; daily 1,000 is tighter; 10 % of 1,000 = 100.00
        self.assertEqual(b["liquidation_level"], "48000")
        self.assertEqual(b["drawdown_left"], "2000")
        self.assertEqual(b["daily_left"], "1000")
        self.assertEqual(b["bound_by"], "daily loss limit")
        self.assertEqual(b["budget"], "100.00")
        self.assertEqual(b["budget_bound_by"], "10 % of the buffer")

    def test_no_daily_limit_uses_the_drawdown(self):
        r = rules(daily_loss_limit=None)
        b = R.trade_budget(r, R.new_state(r))
        self.assertEqual((b["buffer"], b["bound_by"], b["budget"]), ("2000", "drawdown", "200.00"))

    def test_cap_per_trade(self):
        r = rules(risk_policy={"max_risk_pct_of_buffer": "100", "max_risk_usd_per_trade": "200"})
        b = R.trade_budget(r, R.new_state(r))
        self.assertEqual((b["budget"], b["budget_bound_by"]), ("200", "max risk per trade"))

    def test_open_risk_reduces_the_buffer(self):
        r = rules()
        s = R.new_state(r)
        s["open_risk"] = "400"
        self.assertEqual(R.buffer(r, s)["buffer"], "600")


class Drawdown(unittest.TestCase):
    def test_trailing_end_of_day(self):
        r = rules()
        s = R.record_pnl(r, R.new_state(r), "1500", "2026-12-08")
        self.assertEqual(R.liquidation_level(r, s), D("48000"))    # moves only at the close
        s = R.close_day(r, s, "2026-12-08")
        self.assertEqual(s["high_water"], "51500")
        self.assertEqual(R.liquidation_level(r, s), D("49500"))    # 51,500 - 2,000
        s = R.close_day(r, R.record_pnl(r, s, "1000", "2026-12-09"), "2026-12-09")
        self.assertEqual(R.liquidation_level(r, s), D("50100"))    # 50,500 capped by lock_at 50,100
        self.assertEqual(R.buffer(r, s)["drawdown_left"], "2400")  # 52,500 - 50,100

    def test_a_losing_day_does_not_lower_the_high_water(self):
        r = rules()
        s = R.close_day(r, R.record_pnl(r, R.new_state(r), "1000", "2026-12-08"), "2026-12-08")
        s = R.close_day(r, R.record_pnl(r, s, "-500", "2026-12-09"), "2026-12-09")
        self.assertEqual(s["high_water"], "51000")
        self.assertEqual(R.liquidation_level(r, s), D("49000"))

    def test_static(self):
        r = rules(drawdown={"type": "static", "amount": "2000"})
        s = R.close_day(r, R.record_pnl(r, R.new_state(r), "3000", "2026-12-08"), "2026-12-08")
        self.assertEqual(R.liquidation_level(r, s), D("48000"))

    def test_trailing_intraday_follows_peak_equity(self):
        r = rules(drawdown={"type": "trailing_intraday", "amount": "2000"})
        s = R.record_pnl(r, R.new_state(r), "500", "2026-12-08", peak_equity="50800")
        self.assertEqual(R.liquidation_level(r, s), D("48800"))
        self.assertEqual(R.buffer(r, s)["drawdown_left"], "1700")  # 50,500 - 48,800

    def test_breach(self):
        r = rules(daily_loss_limit=None)
        s = R.record_pnl(r, R.new_state(r), "-2000", "2026-12-08")
        self.assertTrue(s["breached"])
        d = R.size(r, s, "MNQ", "buy", "21000.25", "20990.25", trade_date="2026-12-09")
        self.assertEqual(d["verdict"], "BLOCK")
        self.assertTrue(any("breached" in x for x in d["reasons"]))

    def test_daily_lock_then_next_day(self):
        r = rules()
        s = R.record_pnl(r, R.new_state(r), "-1000", "2026-12-08")
        self.assertTrue(s["day_locked"])
        self.assertFalse(s["breached"])
        today = R.size(r, s, "MES", "buy", "6000", "5990", trade_date="2026-12-08")
        self.assertEqual(today["verdict"], "BLOCK")
        tomorrow = R.size(r, s, "MES", "buy", "6000", "5990", trade_date="2026-12-09")
        # balance 49,000, liquidation 48,000: 1,000 left, daily 1,000 -> budget 100
        self.assertEqual(tomorrow["budget"]["budget"], "100.00")
        self.assertEqual(tomorrow["verdict"], "OK")


class Size(unittest.TestCase):
    def setUp(self):
        self.r = rules()
        self.s = R.new_state(self.r)

    def test_mnq_long(self):
        d = R.size(self.r, self.s, "MNQ", "buy", "21000.25", "20990.25")
        # 40 ticks x 0.50 = 20.00 + 2 ticks slippage 1.00 + commission 1.00 = 22.00
        # floor(100.00 / 22.00) = 4 contracts, 88.00 at the stop
        self.assertEqual(d["risk_per_unit"]["total"], "22.00")
        self.assertEqual((d["qty"], d["max_loss_usd"], d["verdict"]), (4, "88.00", "OK"))
        self.assertEqual(d["pct_of_drawdown_left"], "4.40")        # 88 / 2,000
        self.assertEqual(d["pct_of_nominal"], "0.17")              # 88 / 50,000 = 0.176
        self.assertEqual(d["drawdown_left_after_stop"], "1912.00")

    def test_mes_short(self):
        d = R.size(self.r, self.s, "MESZ26", "sell", "6000.00", "6006.00")
        # 24 ticks x 1.25 = 30.00 + 2.50 + 1.00 = 33.50 -> floor(100 / 33.50) = 2
        self.assertEqual((d["qty"], d["max_loss_usd"]), (2, "67.00"))

    def test_stop_too_far_is_a_refusal_not_a_smaller_order(self):
        d = R.size(self.r, self.s, "MES", "buy", "6000", "5980")
        # 80 ticks x 1.25 = 100 + 2.50 + 1.00 = 103.50 > 100
        self.assertEqual((d["qty"], d["verdict"]), (0, "BLOCK"))
        self.assertIn("too far", d["reasons"][0])

    def test_max_contracts(self):
        r = rules(max_contracts={"MNQ": 2})
        d = R.size(r, R.new_state(r), "MNQ", "buy", "21000.25", "20990.25")
        self.assertEqual((d["qty"], d["qty_by_risk"]), (2, 4))
        self.assertIn("max contracts", d["bound_by"])

    def test_untradable_symbol_and_asset(self):
        d = R.size(self.r, self.s, "NQ", "buy", "21000", "20999")
        self.assertEqual(d["verdict"], "OK")
        r = rules(max_contracts={"MNQ": 20})
        self.assertEqual(R.size(r, R.new_state(r), "MES", "buy", "6000", "5999")["verdict"], "BLOCK")
        stock = R.size(self.r, self.s, "TSLA", "buy", "364.18", "358.32")
        self.assertEqual(stock["verdict"], "BLOCK")
        self.assertTrue(any("stock trading is not allowed" in x for x in stock["reasons"]))

    def test_bad_prices(self):
        for entry, stop in (("21000.10", "20990.25"), ("21000.25", "21010.25")):
            d = R.size(self.r, self.s, "MNQ", "buy", entry, stop)
            self.assertEqual(d["verdict"], "BLOCK")

    def test_outside_guards_block(self):
        d = R.size(self.r, self.s, "MNQ", "buy", "21000.25", "20990.25", blocked_by=["kill switch on: test"])
        self.assertEqual(d["verdict"], "BLOCK")
        self.assertEqual(d["qty"], 4)          # the numbers are still shown

    def test_deterministic_and_verifiable(self):
        a = R.size(self.r, self.s, "MNQ", "buy", "21000.25", "20990.25")
        b = R.size(copy.deepcopy(self.r), copy.deepcopy(self.s), "MNQ", "buy", "21000.25", "20990.25")
        self.assertEqual(a, b)
        s2 = dict(self.s, balance="49999")
        c = R.size(self.r, s2, "MNQ", "buy", "21000.25", "20990.25")
        self.assertNotEqual(a["inputs_sha256"], c["inputs_sha256"])

    def test_bad_rules(self):
        for bad in ({"model": "magic"}, {"drawdown": {"type": "weird", "amount": "1"}},
                    {"drawdown": {"type": "static", "amount": "0"}},
                    {"risk_policy": {"max_risk_pct_of_buffer": "150", "max_risk_usd_per_trade": "1"}}):
            with self.assertRaises(R.RiskError, msg=bad):
                R.validate_rules(rules(**bad))

    def test_record_pnl_does_not_mutate(self):
        before = copy.deepcopy(self.s)
        R.record_pnl(self.r, self.s, "-50", "2026-12-08")
        self.assertEqual(self.s, before)


if __name__ == "__main__":
    unittest.main()
