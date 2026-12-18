"""Phase 1.1: the 0.3 % daily risk profile ($75 a trade, $150 a day, $450
together, two entries a day), the 50 % rule on the second trade, the stop
that sizing may never move, every limit on the simulated routes, and the
profile comparison (backtest + Monte Carlo). All trades below are made up:
they test the software only and are never evidence of any result."""

import json
import os
import sys
import unittest
from decimal import Decimal

from _load import ROOT
import _phase1 as H
from _phase1 import run
import test_phase11_conservative as TC

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import futcheck as FC  # noqa: E402
from tradercore import positions as POS  # noqa: E402
from tradercore import profilesim as PS  # noqa: E402
from tradercore import risk as R  # noqa: E402

PROFILE = os.path.join(ROOT, "trader-prop", "profiles", "risk-0.3pct-sim.accounts.json")
with open(PROFILE, encoding="utf-8") as fh:
    DOC = json.load(fh)
RULES = DOC["accounts"][0]
TD = "2026-12-08"


def size(state, stop="20990.00", td=TD, symbol="MNQZ26", entry="21000.00"):
    return R.size(RULES, state, symbol, "buy", entry, stop, trade_date=td)


def budget(state, td=TD):
    return Decimal(size(state, td=td)["budget"]["budget"])


class Profile(unittest.TestCase):
    def test_the_numbers(self):
        self.assertEqual(DOC["mode"], "simulation")
        for a in DOC["accounts"]:
            R.validate_rules(a)
            self.assertEqual((a["risk_policy"]["max_risk_usd_per_trade"], a["daily_loss_limit"],
                              a["max_trades_per_day"], a["weekly_loss_limit"], a["review_stop_usd"]),
                             ("75", "150", 2, "150", "400"))
            # 0.15 % and 0.30 % of the nominal $50,000
            self.assertEqual(Decimal(a["risk_policy"]["max_risk_usd_per_trade"]) * 100 / Decimal(a["starting_balance"]),
                             Decimal("0.15"))
            self.assertEqual(Decimal(a["daily_loss_limit"]) * 100 / Decimal(a["starting_balance"]), Decimal("0.3"))
            self.assertFalse(any(c.get("verified") for k, c in a["costs"].items() if not k.startswith("_")))
        self.assertEqual(DOC["portfolio_limits"]["max_joint_day_loss_usd"], "450")

    def test_it_is_the_active_config_and_the_25_profile_is_kept(self):
        with open(os.path.join(ROOT, "trader", "accounts.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), DOC)
        self.assertEqual(TC.DOC["accounts"][0]["risk_policy"]["max_risk_usd_per_trade"], "25")


class FiftyPercentRule(unittest.TestCase):
    def test_first_trade_75(self):
        d = size(R.new_state(RULES))
        # 40 ticks x $0.50 = $20 + $5.04 costs = $25.04 a contract; $75 -> 2 contracts, $50.08
        self.assertEqual((d["budget"]["budget"], d["qty"], d["max_loss_usd"]), ("75.00", 2, "50.08"))

    def test_second_trade_after_a_full_loss_is_halved(self):
        s = R.record_pnl(RULES, R.new_state(RULES), "-75", TD)
        self.assertEqual(budget(s), Decimal("37.50"))           # (150 - 75) x 50 %
        self.assertEqual(size(s)["qty"], 1)

    def test_second_trade_while_the_first_is_open(self):
        s = dict(R.new_state(RULES), open_risk="75")
        self.assertEqual(budget(s), Decimal("37.50"))

    def test_two_trades_never_use_the_whole_day(self):
        s = R.record_pnl(RULES, R.new_state(RULES), "-75", TD)
        s = R.record_pnl(RULES, s, "-37.50", TD)
        # $112.50 lost at worst with two entries: the $150 day limit is never reached by the 50 % rule
        self.assertFalse(s.get("day_locked"))
        self.assertEqual(Decimal(s["day_pnl"]), Decimal("-112.50"))

    def test_the_week_binds_the_next_day(self):
        s = R.record_pnl(RULES, R.new_state(RULES), "-112.50", "2026-12-07")
        # weekly 150 kept: 37.50 left this week -> 18.75 on Tuesday
        self.assertEqual(budget(s, td="2026-12-08"), Decimal("18.75"))


class NoRecovery(unittest.TestCase):
    def test_a_loss_never_raises_the_budget(self):
        s = R.new_state(RULES)
        last = budget(s)
        for pnl in ("-20", "-15", "-10"):
            s = R.record_pnl(RULES, s, pnl, TD)
            b = budget(s)
            self.assertLessEqual(b, last)
            last = b

    def test_a_win_never_lifts_it_over_75(self):
        s = R.record_pnl(RULES, R.new_state(RULES), "500", TD)
        self.assertEqual(budget(s), Decimal("75"))


class StopNeverMoves(unittest.TestCase):
    def test_sizing_keeps_the_stop(self):
        d = size(R.new_state(RULES), stop="20990.00")
        self.assertEqual(d["stop"], "20990.00")
        self.assertEqual(d["qty"], 2)                           # fewer contracts, never a closer stop

    def test_an_order_with_a_closer_stop_than_its_plan_is_refused(self):
        r = H.Root()
        try:
            o = H.order(stop="20998.00")                        # plan says 20996.00 below
            o["plan"]["stop"] = "20996.00"
            res = FC.check_orders([(1, o)], r.ctx(), {"min_reward_risk": 1}, H.NOW_UTC)
            self.assertEqual(res[0]["verdict"], "BLOCK")
            self.assertIn("Sizing never moves the stop", " ".join(res[0]["reasons"]))
        finally:
            r.close()


class Routes(TC.RouteBase):
    doc = DOC

    def test_risk_check_caps_at_75_and_3_contracts(self):
        # H.order: stop 16 ticks: $8 + $5.04 = $13.04 a contract; $75 -> 5 by risk, capped at 3 contracts
        self.assertEqual(self.check([self.order(qty="3")])[0]["verdict"], "PASS")
        res = self.check([self.order(qty="4")])
        self.assertEqual(res[0]["verdict"], "BLOCK")
        self.assertIn("allows 3 today", " ".join(res[0]["reasons"]))

    def test_two_entries_a_day(self):
        res = self.check([self.order(intent="a"), self.order(intent="b"), self.order(intent="c")])
        self.assertEqual([x["verdict"] for x in res], ["PASS", "PASS", "BLOCK"])

    def test_joint_450_with_open_risk(self):
        for aid in ("sim-1", "sim-2"):
            self.record(aid, "-150")                           # each account's day is over: $300 lost together
        self.book.record(POS.fill_event("sim-3", "tc-held", "MESZ26", "buy", 2, "6000.00", "open", TD, 1796740000,
                                        stop="5987.50"))       # 2 x 50 ticks x $1.25 = $125 at risk
        res = self.check([self.order("sim-3", qty="2")])        # + $26.08 -> $151.08 > $450 - $300
        self.assertEqual(res[0]["verdict"], "BLOCK")
        self.assertIn("joint daily limit", " ".join(res[0]["reasons"]))

    def test_approval_and_execution_re_check(self):
        res = self.cli_check([self.order(qty="3")])
        self.assertEqual(res["pass"], 1, res)
        code, out, err = self.ticket("approve", "--index", "1", "--reply", "yes")
        self.assertEqual(code, 0, out + err)
        self.record("sim-1", "-100")                           # $50 left: budget $25, 3 contracts no longer fit
        code, _, err = self.ticket("simulate", "--index", "1", "--price", "21000.00")
        self.assertEqual(code, 1)
        self.assertIn("allows 1 now", err)

    def test_execution_books_the_75_dollar_trade(self):
        res = self.cli_check([self.order(qty="3")])
        self.ticket("approve", "--index", "1", "--reply", "yes")
        code, out, err = self.ticket("simulate", "--index", "1", "--price", "21000.00")
        self.assertEqual(code, 0, out + err)
        st = self.r.read(os.path.join("state", "prop", "sim-1.json"))
        # the "normal" scenario fills 1 tick worse (21000.25); stop 20996.00: 17 ticks x $0.50 x 3 = $25.50 open
        self.assertEqual(st["open_risk"], "25.50")
        # the planned risk was 3 x $13.04 = $39.12 with costs, inside $75


def trade(td, win, root="MNQ"):
    return {"trade_date": td, "root": root, "side": "buy", "entry": "21000.00", "stop": "20992.00",
            "exit": "21016.00" if win else "20992.00"}


def doc(trades, kind="synthetic", source="made up for the test"):
    return {"schema": PS.SCHEMA, "provenance": {"kind": kind, "source": source}, "trades": trades}


class Compare(unittest.TestCase):
    PROFILES = {"conservative-25": TC.DOC, "risk-0.3pct": DOC}

    def test_synthetic_is_refused_as_evidence(self):
        with self.assertRaises(PS.CompareError):
            PS.compare(doc([trade("2027-01-04", True)] * 200), self.PROFILES)

    def test_unsourced_or_unlabeled_is_refused(self):
        with self.assertRaises(PS.CompareError):
            PS.compare(doc([], kind="historical", source=None), self.PROFILES)
        with self.assertRaises(PS.CompareError):
            PS.compare(doc([], kind=None), self.PROFILES)

    def test_too_few_trades_gives_no_statistics(self):
        rep = PS.compare(doc([trade("2027-01-04", True)] * 10, kind="historical"), self.PROFILES)
        self.assertEqual(rep["status"], "insufficient_data")
        self.assertEqual(rep["profiles"], {})

    def test_backtest_arithmetic_on_two_days(self):
        # day 1: a loss then a win; day 2: a win
        days = [[trade("2027-01-04", False), trade("2027-01-04", True)], [trade("2027-01-05", True)]]
        cons = PS.run(TC.RULES, days)
        # $25: 32 ticks = $16 + $5.04 = $21.04 -> 1 contract. Loss -21.04. Then (50 - 21.04) x 50 % = $14.48 < $21.04:
        # the second trade is SKIPPED. Day 2: +32 - 5.04 = +26.96. Net +5.92.
        self.assertEqual((cons["trades_taken"], cons["net_usd"]), (2, "5.92"))
        self.assertEqual(sum(cons["skipped"].values()), 1)
        mod = PS.run(RULES, days)
        # $75: 3 contracts (63.12), loss -63.12; then (150 - 63.12) x 50 % = 43.44 -> 2 contracts: +64 - 10.08 = +53.92;
        # day 2: 3 contracts +96 - 15.12 = +80.88. Net +71.68
        self.assertEqual((mod["trades_taken"], mod["net_usd"]), (3, "71.68"))
        self.assertEqual(mod["max_drawdown_usd"], "63.12")

    def test_monte_carlo_is_repeatable_and_labelled(self):
        days = []
        for k in range(60):
            td = "2027-%02d-%02d" % (1 + k // 28, 1 + k % 28)
            days += [trade(td, k % 3 == 0), trade(td, k % 2 == 0)]
        d = doc(days)
        a = PS.compare(d, self.PROFILES, paths=40, seed=7, allow_synthetic=True)
        b = PS.compare(d, self.PROFILES, paths=40, seed=7, allow_synthetic=True)
        self.assertEqual(a, b)
        self.assertFalse(a["evidence"])
        self.assertIn("SYNTHETIC", a["label"])
        m = a["profiles"]["risk-0.3pct"]["monte_carlo"]
        for k in ("pct_paths_account_lost", "pct_paths_review_stop", "risk_of_ruin_pct", "net_usd",
                  "max_drawdown_usd", "worst_losing_streak"):
            self.assertIn(k, m)

    def test_cli_refuses_synthetic(self):
        r = H.Root()
        try:
            path = r.write("trades.json", doc([trade("2027-01-04", True)] * 200))
            code, _, err = run(H.prop, "--root", r.trader, "compare", "--trades", path, "--profile", PROFILE,
                               "--profile", TC.PROFILE)
            self.assertEqual(code, 1)
            self.assertIn("never evidence", err)
        finally:
            r.close()


if __name__ == "__main__":
    unittest.main()
