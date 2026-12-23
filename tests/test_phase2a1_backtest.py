"""Phase 2A.1, block 5: the backtest engine (bars -> trades), walk-forward,
the final holdout, the variant registry with a deflated Sharpe, the
sensitivity grid and the Monte Carlo of the risk profiles. Every bar is MADE
UP (synthetic): these tests check the code, never the strategy."""

import copy
import datetime
import json
import os
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal

from _load import ROOT, load
import _phase1 as H
from _phase1 import run as cli
import test_phase2a1_strategy as TS

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import backtest as BT     # noqa: E402
from tradercore import holidays as HOL    # noqa: E402
from tradercore import profilesim as PS   # noqa: E402
from tradercore import strategy as STG    # noqa: E402

prop = load("trader-prop", "prop")
NS = 10 ** 9
CAL = H.test_calendar()
SPEC = TS.SPEC
B_PROFILE = os.path.join(ROOT, "trader-prop", "accounts.example.json")


def weekdays(start, n):
    d, out = start, []
    while len(out) < n:
        if d.weekday() < 5 and HOL.flag(d) is None:
            out.append(d)
        d += datetime.timedelta(days=1)
    return out


WIN = {"10:10": TS.bar("10:10", "21010", "21019", "21009", "21018")}
LOSS = {"10:00": TS.bar("10:00", "21007", "21020", "20999", "21010")}


def history(n=50, start=datetime.date(2027, 1, 4)):
    """n made-up winter days (no clock change): win, loss, loss, win ... and a short day now and then."""
    bars = []
    for i, d in enumerate(weekdays(start, n)):
        kind = i % 5
        if kind == 4:
            one = TS.day("sell", override={"09:51": {"open": Decimal("20993.75")}})
        else:
            one = TS.day("buy", after=WIN if kind in (0, 3) else LOSS)
        shift = (d - TS.DAY).days * 86400 * NS
        for b in one:
            bars.append(dict(b, ts_event=b["ts_event"] + shift))
    return bars


COSTS = {"MNQ": {"commission_open": "0.50", "commission_close": "0.50", "exchange_fees_per_side": "0.35",
                 "regulatory_fees_per_side": "0.02", "spread_ticks": 1, "slippage_ticks": 1}}


class Engine(unittest.TestCase):
    def test_every_day_through_the_same_engine(self):
        bars = history(10)
        res = BT.run(SPEC, "MNQ", bars, CAL, policy="cost_model")
        self.assertEqual(res["days_seen"], 10)
        self.assertEqual(len(res["trades"]), 10)
        d0 = sorted(BT.by_day(bars))[0]
        one = STG.run_day(SPEC, "MNQ", d0, BT.by_day(bars)[d0], CAL, None, "cost_model", "usable")
        self.assertEqual(res["days"][0], one)
        self.assertEqual([t["why"] for t in res["trades"][:5]],
                         ["target filled", "stop touched", "stop touched", "target filled", "flat by the close"])

    def test_rejected_days_are_skipped_never_repaired(self):
        bars = history(5)
        bad = copy.deepcopy(bars)
        d1 = sorted(BT.by_day(bars))[1]
        first = [b for b in bad if BT._et_date(b["ts_event"]) == d1][3]
        bad.append(dict(first, close=first["close"] + Decimal("1")))       # a conflicting duplicate
        res = BT.run(SPEC, "MNQ", bad, CAL, policy="cost_model")
        self.assertEqual(len(res["trades"]), 4)
        self.assertEqual(res["days"][1]["status"], "skipped")
        self.assertIn("conflicting_duplicate", res["days"][1]["reason"])

    def test_holidays_are_skipped(self):
        one = TS.day("buy")
        shift = (datetime.date(2027, 1, 18) - TS.DAY).days * 86400 * NS     # MLK day (rule-based)
        res = BT.run(SPEC, "MNQ", [dict(b, ts_event=b["ts_event"] + shift) for b in one], CAL, policy="cost_model")
        self.assertEqual(res["days"][0]["status"], "skipped")

    def test_costs_counted_once(self):
        res = BT.run(SPEC, "MNQ", history(1), CAL, policy="cost_model")
        t = res["trades"][0]
        self.assertEqual((t["pnl_ticks"], t["risk_ticks"]), (50, 25))
        # 50 ticks x $0.50 = $25 less the round turn, charged once: per side commission 0.50 + fees 0.37
        # + (spread 1 + slippage 1) ticks x $0.50 = $1.87, so $3.74; the risk is 25 ticks = $12.50 + $3.74
        self.assertEqual(BT.net_r(t, COSTS), (Decimal("25") - Decimal("3.74")) / (Decimal("12.50") + Decimal("3.74")))

    def test_the_trades_file_feeds_the_monte_carlo(self):
        res = BT.run(SPEC, "MNQ", history(50), CAL, policy="cost_model")
        with self.assertRaises(BT.BacktestError):
            BT.trades_doc(res, {"kind": "historical"})                  # no source
        doc = BT.trades_doc(res, {"kind": "synthetic", "source": "made up"})
        self.assertFalse(doc["evidence"])
        self.assertIn("orb v1", doc["provenance"]["rule"])
        with open(B_PROFILE) as fh:
            prof = json.load(fh)
        with self.assertRaises(PS.CompareError):
            PS.compare(doc, {"B": prof}, paths=50)                     # synthetic needs the flag
        self.assertEqual(PS.PATHS, 10000)                                # the default everywhere
        rep = PS.compare(doc, {"B": prof}, paths=500, allow_synthetic=True, min_trades=40, min_days=40)
        self.assertEqual(rep["status"], "ok")
        self.assertEqual(rep["profiles"]["B"]["monte_carlo"]["paths"], 500)   # 10,000 is slow for a unit test
        self.assertIn("NOT evidence", rep["label"])


class Splits(unittest.TestCase):
    def test_holdout_is_the_last_days_and_folds_never_look_ahead(self):
        days = weekdays(datetime.date(2027, 1, 4), 50)
        dev, hold = BT.split(days, "0.2")
        self.assertEqual((len(dev), len(hold)), (40, 10))
        self.assertLess(dev[-1], hold[0])
        folds = BT.walk_forward(dev, 4)
        self.assertEqual(len(folds), 4)
        for f in folds:
            self.assertLess(f["train"][-1], f["test"][0])
            self.assertFalse(set(f["test"]) & set(hold))
        self.assertEqual(sum(len(f["test"]) for f in folds) + len(folds[0]["train"]), 40)
        with self.assertRaises(BT.BacktestError):
            BT.split(days[:2], "0.2")


class Overfitting(unittest.TestCase):
    def test_deflated_sharpe_falls_with_more_trials(self):
        one = BT.deflated_sharpe(0.2, 200, [0.2])
        many = BT.deflated_sharpe(0.2, 200, [0.2, 0.05, -0.1, 0.15, 0.0, 0.1, -0.05, 0.12])
        self.assertGreater(one, many)
        self.assertIsNone(BT.deflated_sharpe(None, 200, []))

    def test_registry_counts_trials_per_data(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        reg = BT.Registry(os.path.join(d, "variants.jsonl"))
        m = {"trades": 10, "mean_r": "0.1", "sharpe_per_trade": 0.1}
        reg.record(SPEC, "abc", "development", m, "t", "p")
        reg.record(STG.variant(SPEC, **{"entry.window_to_et": "10:30"}), "abc", "development", m, "t", "p")
        reg.record(SPEC, "other", "development", m, "t", "p")
        self.assertEqual(len(reg.trials("abc")), 2)
        self.assertIn("2 variants", BT.overfit_report(reg, "abc", dict(m, skew=0, kurtosis=3))["warning"])

    def test_sensitivity_flags_fragile_parameters(self):
        bars = history(15)
        grid = {"entry.window_to_et": ["09:50", "11:30"], "invalidation.or_max_ticks": [30, 400]}
        rep = BT.sensitivity(SPEC, "MNQ", bars, grid, CAL, COSTS, policy="cost_model")
        p = rep["parameters"]
        self.assertTrue(any("09:50: no trades" in x for x in p["entry.window_to_et"]["fragile"]))
        self.assertTrue(p["invalidation.or_max_ticks"]["fragile"])          # 30 ticks drops every day
        self.assertTrue(rep["fragile"])
        self.assertEqual(len(rep["variants"]), 4)


class Cli(unittest.TestCase):
    def setUp(self):
        self.r = H.Root()
        self.bars = os.path.join(self.r.dir, "bars.json")
        rows = [dict(b, **{k: str(b[k]) for k in ("open", "high", "low", "close")}) for b in history(50)]
        with open(self.bars, "w") as fh:
            json.dump({"schema": "tradercore.records/1", "provenance": {"kind": "synthetic", "source": "made up"},
                       "bars": rows}, fh)

    def tearDown(self):
        self.r.close()

    def bt(self, *extra):
        return cli(prop, "--root", self.r.trader, "backtest", "--bars", self.bars, "--root-symbol", "MNQ",
                   "--policy", "cost_model", "--json", *extra)

    def test_synthetic_needs_the_flag_and_is_labelled(self):
        code, _, err = self.bt()
        self.assertEqual(code, 1)
        self.assertIn("--allow-synthetic", err)
        code, out, err = self.bt("--allow-synthetic")
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertFalse(doc["evidence"])
        self.assertIn("NOT evidence", doc["label"])
        self.assertEqual((doc["segment"], doc["development_days"], doc["holdout_days"]), ("development", 40, 10))
        self.assertEqual(len(doc["walk_forward"]["folds"]), 4)

    def test_the_holdout_is_used_once(self):
        code, out, err = self.bt("--allow-synthetic", "--holdout")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["days"], 10)
        code, _, err = self.bt("--allow-synthetic", "--holdout")
        self.assertEqual(code, 1)
        self.assertIn("no longer independent", err)
        code, out, _ = self.bt("--allow-synthetic", "--holdout", "--reuse-holdout")
        self.assertIn("NOT INDEPENDENT", json.loads(out)["holdout_note"])

    def test_sensitivity_registers_every_variant(self):
        code, out, err = self.bt("--allow-synthetic", "--vary", "entry.window_to_et=10:30,11:30")
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual(doc["overfitting"]["variants_tried_on_this_data"], 3)
        self.assertIn("warning", doc["overfitting"])

    def test_monte_carlo_with_profile_b(self):
        code, out, err = self.bt("--allow-synthetic", "--profile", B_PROFILE, "--paths", "200",
                                 "--out", os.path.join(self.r.dir, "trades.json"))
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual(doc["profiles"]["status"], "insufficient_data")   # 40 dev trades < 100: no statistics
        self.assertTrue(os.path.exists(os.path.join(self.r.dir, "trades.json")))

    def test_no_calendar_no_backtest(self):
        os.remove(self.r.path("calendar.json"))
        code, _, err = self.bt("--allow-synthetic")
        self.assertEqual(code, 1)
        self.assertIn("calendar", err)


if __name__ == "__main__":
    unittest.main()
