"""Phase 2A: Parquet storage, the A / B / C risk profiles, the funded-account
firm profiles and the statistics engine. Every record and trade below is made
up: it tests the software only and is never evidence of any result."""

import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal

from _load import ROOT
import _phase1 as H
from _phase1 import run
import test_phase11_conservative as TC
import test_phase11_risk03 as T3

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import datastore as DS   # noqa: E402
from tradercore import firms as FI       # noqa: E402
from tradercore import profilesim as PS  # noqa: E402
from tradercore import propctx as PC     # noqa: E402
from tradercore import stats as ST       # noqa: E402

PROFILES = os.path.join(ROOT, "trader-prop", "profiles")
FIRMS = os.path.join(PROFILES, "firms")


def jload(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


EXP = jload(os.path.join(PROFILES, "experiments.json"))
A = jload(os.path.join(PROFILES, EXP["profiles"]["A"]["file"]))
B = jload(os.path.join(PROFILES, EXP["profiles"]["B"]["file"]))
C = jload(os.path.join(PROFILES, EXP["profiles"]["C"]["file"]))


@unittest.skipUnless(DS.available(), "pyarrow is not installed: Parquet storage is optional")
class Parquet(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    RECS = [{"ts_event": 1765890000000000000, "instrument_id": 42, "open": Decimal("21000.25"),
             "high": Decimal("21001.000000001"), "low": Decimal("20999.75"), "close": Decimal("21000.50"),
             "volume": 7, "symbol": "MNQH7"}]
    PROV = {"kind": "historical", "source": "test fixture, made up"}

    def test_round_trip_is_exact(self):
        p = DS.write(self.dir, "GLBX.MDP3", "ohlcv-1m", "MNQ.v.0", "2026-12-18", self.RECS, self.PROV)
        self.assertTrue(p.endswith(os.path.join("GLBX.MDP3", "ohlcv-1m", "MNQ.v.0", "2026", "2026-12-18.parquet")))
        rows, man = DS.read(p)
        self.assertEqual(rows[0]["high"], Decimal("21001.000000001"))
        self.assertEqual(rows[0]["symbol"], "MNQH7")
        self.assertEqual(man["provenance"]["kind"], "historical")
        self.assertEqual(DS.days(self.dir, "GLBX.MDP3", "ohlcv-1m", "MNQ.v.0"), [p])

    def test_tampering_and_overwrite_are_refused(self):
        p = DS.write(self.dir, "GLBX.MDP3", "ohlcv-1m", "MNQ.v.0", "2026-12-18", self.RECS, self.PROV)
        with self.assertRaises(DS.StoreError):
            DS.write(self.dir, "GLBX.MDP3", "ohlcv-1m", "MNQ.v.0", "2026-12-18", self.RECS, self.PROV)
        with open(p, "ab") as fh:
            fh.write(b"x")
        with self.assertRaises(DS.StoreError):
            DS.read(p)

    def test_labels(self):
        for prov in ({"kind": None, "source": "x"}, {"kind": "historical", "source": ""}, {"kind": "delayed",
                                                                                           "source": "x"}):
            with self.assertRaises(DS.StoreError):
                DS.write(self.dir, "GLBX.MDP3", "ohlcv-1m", "MNQ.v.0", "2026-12-18", self.RECS, prov)
        p = DS.write(self.dir, "GLBX.MDP3", "ohlcv-1m", "MNQ.v.0", "2026-12-18", self.RECS,
                     {"kind": "synthetic", "source": "tradercore.synthetic"})
        self.assertIn("_synthetic", p)
        with self.assertRaises(DS.StoreError):
            DS.path_for(self.dir, "GLBX.MDP3", "../x", "MNQ", "2026-12-18")


class Profiles(unittest.TestCase):
    def test_a_b_c(self):
        ra, rb, rc = A["accounts"][0], B["accounts"][0], C["accounts"][0]
        self.assertEqual((ra["risk_policy"]["max_risk_usd_per_trade"], ra["weekly_loss_limit"]), ("25", "150"))
        self.assertEqual((rb["risk_policy"]["max_risk_usd_per_trade"], rb["weekly_loss_limit"]), ("75", "150"))
        self.assertEqual((rc["risk_policy"]["max_risk_usd_per_trade"], rc["weekly_loss_limit"]), ("75", "300"))

    def test_c_is_b_with_only_the_weekly_limit_changed(self):
        for b, c in zip(B["accounts"], C["accounts"]):
            b2, c2 = copy.deepcopy(b), copy.deepcopy(c)
            for x in (b2, c2):
                x.pop("weekly_loss_limit")
                x.pop("label")
            self.assertEqual(b2, c2)
        self.assertEqual(B["portfolio_limits"], C["portfolio_limits"])

    def test_b_is_active_and_the_active_week_is_still_150(self):
        self.assertEqual(EXP["active"], "B")
        active = jload(os.path.join(ROOT, "trader", "accounts.json"))
        self.assertEqual(active, B)
        self.assertTrue(all(r["weekly_loss_limit"] == "150" for r in active["accounts"]))
        self.assertEqual(C["use"], "comparison_only")
        self.assertNotIn("use", B)

    def test_c_can_never_be_the_active_config(self):
        r = H.Root()
        try:
            r.write("accounts.json", C)
            code, _, err = run(H.prop, "--root", r.trader, "status")
            self.assertEqual(code, 1)
            self.assertIn("comparison-only", err)
            with self.assertRaises(PC.PropContextError):
                PC.load(r.accounts)
        finally:
            r.close()


def firm_doc(**over):
    d = FI.blank("test", "Test Firm", "Test Plan")
    vals = {"account_size_usd": "50000", "funding_model": "direct", "evaluation_fee_usd": "100",
            "activation_fee_usd": "50", "monthly_fee_usd": "none", "reset_fee_usd": "80",
            "commission_round_turn_micro_usd": "1.00", "commission_round_turn_mini_usd": "4.00",
            "profit_target_usd": "3000", "drawdown_type": "trailing_eod", "drawdown_usd": "2000",
            "drawdown_stops_trailing_at_usd": "50100", "daily_loss_limit_usd": "100", "max_contracts_minis": 4,
            "max_contracts_micros": 40, "consistency_rule_pct": "40", "min_trading_days": 5,
            "news_trading_restricted": False, "payout_min_days": 5, "payout_min_winning_days": 3,
            "payout_winning_day_min_usd": "100", "payout_buffer_usd": "none", "payout_profit_split_pct": "90",
            "payout_max_usd": "none", "payout_frequency": "weekly", "automation_allowed": True,
            "copy_trading_own_accounts_allowed": True, "max_accounts_per_person": 5, "platforms": ["Tradovate"]}
    vals.update(over)
    for k, v in vals.items():
        d["fields"][k] = {"value": v, "source": "made up for the test", "verified_on": "2026-12-22"}
    return d


class Firms(unittest.TestCase):
    def test_the_seven_plans_ship_with_nothing_invented(self):
        docs = FI.load_dir(FIRMS)
        self.assertEqual(sorted(d["plan"] for d in docs), sorted(p for _, _, p in FI.FIRMS))
        self.assertEqual(len(docs), 7)
        for d in docs:
            self.assertEqual(d["status"], "unverified")
            self.assertEqual(FI.pending(d), list(FI.FIELD_NAMES))
            self.assertIsNone(FI.payout_rules(d))
            self.assertIsNone(FI.replacement_fee(d))
            self.assertIsNone(FI.start_cost(d))
            with self.assertRaises(FI.FirmError):
                FI.to_rules(d, T3.RULES)
        rep = FI.rank(docs)
        self.assertEqual(rep["ranked"], [])
        self.assertEqual(len(rep["not_rankable"]), 7)

    def test_a_value_needs_a_source_and_a_date(self):
        d = FI.blank("x", "X", "X")
        d["fields"]["evaluation_fee_usd"]["value"] = "99"
        with self.assertRaises(FI.FirmError):
            FI.validate(d)
        d = FI.blank("x", "X", "X")
        d["status"] = "verified"
        with self.assertRaises(FI.FirmError):
            FI.validate(d)
        with self.assertRaises(FI.FirmError):
            FI.validate(firm_doc(drawdown_type="weekly"))

    def test_screens_and_ranking_on_verified_values(self):
        cheap = firm_doc(evaluation_fee_usd="80")
        cheap["plan"] = "Cheap"
        dear = firm_doc()
        dear["plan"] = "Dear"
        bot = firm_doc(automation_allowed=False)
        bot["plan"] = "No bots"
        few = firm_doc(max_accounts_per_person=2)
        few["plan"] = "Two accounts"
        rep = FI.rank([dear, cheap, bot, few])
        self.assertEqual([r["plan"] for r in rep["ranked"]], ["Cheap", "Dear"])
        self.assertEqual(rep["ranked"][0]["to_start_usd"], "390")           # (80 + 50) x 3
        self.assertEqual(sorted(x["plan"] for x in rep["excluded"]), ["No bots", "Two accounts"])

    def test_firm_rules_never_loosen_the_users_limits(self):
        r = FI.to_rules(firm_doc(), T3.RULES)
        self.assertEqual(r["daily_loss_limit"], "100")                      # firm tighter than $150
        self.assertEqual(r["max_contracts"]["MNQ"], 3)                      # user's 3, not the firm's 40
        self.assertEqual(r["risk_policy"], T3.RULES["risk_policy"])
        r = FI.to_rules(firm_doc(daily_loss_limit_usd="1000"), T3.RULES)
        self.assertEqual(r["daily_loss_limit"], "150")
        self.assertEqual(FI.payout_rules(firm_doc())["profit_target_usd"], "3000")
        self.assertEqual(FI.replacement_fee(firm_doc()), "150")

    def test_cli(self):
        code, out, _ = run(H.prop, "firms")
        self.assertEqual(code, 0)
        self.assertIn("No ranking", out)
        self.assertIn("29 of 29 fields pending", out)


def tr(td, pnl_ticks, root="MNQ"):
    """A made-up trade: stop 16 ticks under 21000, exit pnl_ticks from the entry."""
    ex = Decimal("21000.00") + Decimal(pnl_ticks) * Decimal("0.25")
    return {"trade_date": td, "root": root, "side": "buy", "entry": "21000.00", "stop": "20996.00",
            "exit": str(ex)}


def made_up_days(n=60):
    days = []
    for k in range(n):
        td = "2027-%02d-%02d" % (1 + k // 28, 1 + k % 28)
        days.append([tr(td, 32 if k % 3 == 0 else -16)])
    return days


class Stats(unittest.TestCase):
    def test_summary_arithmetic(self):
        p = [Decimal(x) for x in ("10", "-5", "-5", "20", "-5")]
        s = ST.summary(p, p, Decimal(50000))
        self.assertEqual(s["expectancy_usd"], "3.00")
        self.assertEqual(s["profit_factor"], "2.000")                       # 30 / 15
        self.assertEqual(s["win_rate_pct"], "40.0")
        self.assertEqual((s["worst_losing_streak"], s["losing_streaks"]), (2, {"1": 1, "2": 1}))
        self.assertIsNotNone(s["sharpe_annual"])
        self.assertIsNotNone(s["sortino_annual"])
        none = ST.summary([Decimal(1)], [Decimal(1)], Decimal(50000))
        self.assertEqual((none["profit_factor"], none["sharpe_annual"]), (None, None))

    def test_sharpe_value(self):
        sh, so = ST.sharpe_sortino([Decimal(100), Decimal(-50)], Decimal(50000))
        # mean 0.0005, stdev 0.0021213, x sqrt(252)
        self.assertAlmostEqual(sh, 0.0005 / 0.00212132034 * 252 ** 0.5, places=6)
        self.assertAlmostEqual(so, 0.0005 / (0.001 / 2 ** 0.5) * 252 ** 0.5, places=6)

    def test_payout_tracker(self):
        rules = {"profit_target_usd": "300", "min_trading_days": 3, "min_winning_days": 2,
                 "winning_day_min_usd": "100", "buffer_usd": None, "consistency_max_day_pct": "60"}
        t = ST.PayoutTracker(rules, "50000")
        self.assertFalse(t.close_day(Decimal(200), "50200"))
        self.assertFalse(t.close_day(Decimal(150), "50350"))               # only 2 days
        self.assertTrue(t.close_day(Decimal(0), "50350"))
        self.assertEqual(t.reached_on_day, 3)
        t = ST.PayoutTracker(rules, "50000")
        t.close_day(Decimal(300), "50300")
        t.close_day(Decimal(100), "50400")
        self.assertFalse(t.close_day(Decimal(0), "50400"))                 # best day 300 > 60 % of 400

    def test_out_of_sample_split(self):
        o = PS.out_of_sample(T3.RULES, made_up_days(), "0.3")
        self.assertEqual((o["in_sample_days"], o["out_of_sample_days"]), (42, 18))
        self.assertEqual(o["first_out_of_sample_day"], made_up_days()[42][0]["trade_date"])
        self.assertIn("expectancy_usd", o["out_of_sample"]["stats"])
        with self.assertRaises(PS.CompareError):
            PS.out_of_sample(T3.RULES, made_up_days(), "1")

    def test_replicated_accounts_are_one_strategy(self):
        d = T3.doc([t for day in made_up_days(120) for t in day], kind="historical")
        with self.assertRaises(PS.CompareError):
            PS.compare(d, {"B": B}, paths=5, independent_accounts=True)

    def test_default_is_10000_paths(self):
        self.assertEqual(PS.PATHS, 10000)
        import inspect
        self.assertEqual(inspect.signature(PS.compare).parameters["paths"].default, 10000)
        self.assertEqual(inspect.signature(PS.monte_carlo).parameters["paths"].default, 10000)

    def test_full_report_on_made_up_trades(self):
        trades = [t for day in made_up_days(120) for t in day]
        d = T3.doc(trades)
        payout = FI.payout_rules(firm_doc(profit_target_usd="200", payout_min_days=3, payout_min_winning_days=1,
                                          consistency_rule_pct="none"))
        rep = PS.compare(d, {"A": A, "B": B, "C": C}, paths=30, seed=3, allow_synthetic=True, payout=payout,
                         replacement_fee_usd="150")
        self.assertFalse(rep["evidence"])
        self.assertIn("SYNTHETIC", rep["label"])
        for name in ("A", "B", "C"):
            x = rep["profiles"][name]
            for k in ("expectancy_usd", "profit_factor", "sharpe_annual", "sortino_annual", "losing_streaks"):
                self.assertIn(k, x["backtest"]["stats"])
            m = x["monte_carlo"]
            self.assertFalse(m["independent_accounts"])
            self.assertIsNotNone(m["pct_paths_payout_possible"])
            fee = m["replacement_cost_usd"]
            self.assertEqual(fee["if_lost_all_accounts"], "450")
            self.assertEqual(Decimal(fee["expected_over_horizon"]),
                             (Decimal(450) * Decimal(m["pct_paths_account_lost"]) / 100).quantize(Decimal("0.01")))
            self.assertIn("out_of_sample", x)
        pend = PS.compare(d, {"B": B}, paths=5, allow_synthetic=True)["profiles"]["B"]["monte_carlo"]
        self.assertIsNone(pend["pct_paths_payout_possible"])
        self.assertIn("pending", pend["payout_note"])
        self.assertIsNone(pend["replacement_cost_usd"])

    def test_weekly_300_lets_c_trade_on_after_b_stops(self):
        # two full losing days in one week: B ($150 a week) stops trading, C ($300) goes on
        L, W = T3.trade, T3.trade
        days = [[L("2027-01-04", False), L("2027-01-04", False)], [L("2027-01-05", False), L("2027-01-05", False)],
                [W("2027-01-06", True)]]
        b, c = PS.run(B["accounts"][0], days), PS.run(C["accounts"][0], days)
        # B: -63.12 -42.08 on Monday leaves 44.80 of the week; Tuesday 1 contract (-21.04), then nothing fits
        self.assertEqual(b["trades_taken"], 3)
        self.assertGreater(c["trades_taken"], b["trades_taken"])
        self.assertLess(Decimal(c["max_drawdown_usd"]), Decimal(300))

    def test_still_no_results_without_verifiable_data(self):
        d = T3.doc([tr("2027-01-04", 32)] * 10, kind="historical")
        self.assertEqual(PS.compare(d, {"B": B}, paths=5)["status"], "insufficient_data")
        with self.assertRaises(PS.CompareError):
            PS.compare(T3.doc([tr("2027-01-04", 32)] * 300), {"B": B}, paths=5)

    def test_cli_compare_with_a_pending_firm(self):
        r = H.Root()
        try:
            path = r.write("trades.json", T3.doc([tr("2027-01-04", 32)] * 200))
            code, _, err = run(H.prop, "--root", r.trader, "compare", "--trades", path, "--profile", T3.PROFILE,
                               "--firm", os.path.join(FIRMS, "topstep.firm.json"))
            self.assertEqual(code, 1)
            self.assertIn("never evidence", err)
        finally:
            r.close()


if __name__ == "__main__":
    unittest.main()
