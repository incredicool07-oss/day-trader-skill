"""Phase 2B preparation: ORB v2 (no trade on FOMC decision days) next to an
unchanged ORB v1, the backtest view of the calendar (no information from
later revisions), the full calendar check, and the cost sensitivity of the
exploratory cost_model policy. Every bar is MADE UP: these tests check the
code, never the strategy."""

import datetime
import json
import os
import sys
import unittest
from decimal import Decimal

from _load import ROOT, load
import _phase1 as H
from _phase1 import run as cli
import test_phase2a1_backtest as TB
import test_phase2a1_strategy as TS

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import backtest as BT     # noqa: E402
from tradercore import econcal as EC      # noqa: E402
from tradercore import session as S       # noqa: E402
from tradercore import strategy as STG    # noqa: E402

prop = load("trader-prop", "prop")
V1_SHA = "c9e348314d47a90c"            # ORB v1 as published in Phase 2A.1 (commit 22e66cf): never changes
BUILT = os.path.join(ROOT, "trader-prop", "calendar", "official-calendar-2022-2026.json")


def fomc(day):
    return {"type": "FOMC_RATE_DECISION", "date": day, "time_et": "14:00", "status": "verified",
            "verified_on": "test", "source_url": "https://www.federalreserve.gov/test-fixture"}


def at(day, hhmm):
    return S.eastern_to_utc(datetime.datetime.combine(day, datetime.datetime.strptime(hhmm, "%H:%M").time()))


class Versions(unittest.TestCase):
    def test_v1_is_unchanged_and_v2_differs_only_by_the_day_filter(self):
        v1, v2 = STG.load("orb-v1"), STG.load("orb-v2")
        self.assertEqual(v1["sha256"][:16], V1_SHA)
        self.assertNotIn("day_filters", v1)
        drop = ("sha256", "version", "_read_me", "day_filters")
        self.assertEqual({k: v for k, v in v1.items() if k not in drop}, {k: v for k, v in v2.items() if k not in drop})
        self.assertEqual(v2["day_filters"]["skip_days_with_events"], ["FOMC_RATE_DECISION"])
        self.assertEqual(v1["filters"], {"_read_me": v1["filters"]["_read_me"], "max_spread_ticks": 2,
                                         "min_volume_per_minute": 50, "liquidity_lookback_min": 5})

    def test_a_bad_day_filter_is_refused(self):
        v2 = STG.load("orb-v2")
        bad = dict({k: v for k, v in v2.items() if k != "sha256"}, day_filters={"skip_days_with_events": ["X"]})
        with self.assertRaises(STG.StrategyError):
            STG.validate(bad)

    def test_v2_skips_the_fomc_day_and_trades_like_v1_otherwise(self):
        v1, v2 = STG.load("orb-v1"), STG.load("orb-v2")
        bars = TS.day("buy", after=TB.WIN)
        cal = H.test_calendar([fomc(TS.DAY.isoformat())])
        a = STG.run_day(v1, "MNQ", TS.DAY, bars, cal, None, "cost_model")
        b = STG.run_day(v2, "MNQ", TS.DAY, bars, cal, None, "cost_model")
        self.assertEqual(a["status"], "trade")                       # 14:00 is not inside v1's entry window
        self.assertEqual(b["status"], "no_trade")
        self.assertIn("FOMC_RATE_DECISION day", b["reason"])
        quiet = H.test_calendar()
        a = STG.run_day(v1, "MNQ", TS.DAY, bars, quiet, None, "cost_model")
        b = STG.run_day(v2, "MNQ", TS.DAY, bars, quiet, None, "cost_model")
        self.assertEqual((a["status"], a["trade"]), (b["status"], b["trade"]))

    def test_v2_without_a_calendar_does_not_trade(self):
        r = STG.run_day(STG.load("orb-v2"), "MNQ", TS.DAY, TS.day("buy"), None, None, "cost_model")
        self.assertEqual(r["status"], "no_trade")
        self.assertIn("no economic calendar", r["reason"])

    def test_v2_also_skips_an_originally_scheduled_fomc_date_in_the_backtest_view(self):
        cal = H.test_calendar()
        cal["schedule_changes"] = [{"type": "FOMC_RATE_DECISION", "original_date": TS.DAY.isoformat(),
                                    "original_time_et": "14:00", "outcome": "moved (test)"}]
        r = STG.run_day(STG.load("orb-v2"), "MNQ", TS.DAY, TS.day("buy"), EC.as_known(cal), None, "cost_model")
        self.assertEqual(r["status"], "no_trade")


class BacktestView(unittest.TestCase):
    def cal(self):
        c = H.test_calendar([dict(fomc("2026-12-09"), type="CPI", time_et="10:00",
                                  source_url="https://www.bls.gov/x",
                                  change={"kind": "rescheduled", "original_date": "2026-12-08"})])
        c["schedule_changes"] = [
            {"type": "CPI", "original_date": "2026-12-08", "original_time_et": None, "outcome": "moved"},
            {"type": "PCE", "original_date": "2026-12-10", "original_time_et": "10:00", "outcome": "postponed"}]
        return c

    def test_original_dates_block_only_in_the_backtest_view(self):
        live, known = self.cal(), EC.as_known(self.cal())
        d8, d10 = datetime.date(2026, 12, 8), datetime.date(2026, 12, 10)
        self.assertTrue(EC.check(live, at(d8, "13:00"), d8)[0])          # the final calendar: nothing on the 8th
        ok, why = EC.check(known, at(d8, "13:00"), d8)
        self.assertFalse(ok)                                             # time not stated: the whole day
        self.assertIn("time not stated", why)
        self.assertFalse(EC.check(known, at(d10, "10:15"), d10)[0])      # postponed PCE, at its original time
        self.assertTrue(EC.check(known, at(d10, "11:00"), d10)[0])
        self.assertEqual(known["coverage"], live["coverage"])

    def test_a_cancelled_event_keeps_blocking_in_the_backtest(self):
        c = H.test_calendar([dict(fomc("2026-12-08"), type="CPI", time_et="10:00", source_url="https://www.bls.gov/x",
                                  change={"kind": "cancelled", "original_date": "2026-12-08"})])
        d = datetime.date(2026, 12, 8)
        self.assertTrue(EC.check(c, at(d, "10:00"), d)[0])
        self.assertFalse(EC.check(EC.as_known(c), at(d, "10:00"), d)[0])

    def test_the_view_never_unblocks_anything(self):
        live, known = self.cal(), EC.as_known(self.cal())
        start = datetime.date(2026, 12, 7)
        for i in range(5):
            d = start + datetime.timedelta(days=i)
            for h in range(8, 16):
                if not EC.check(live, at(d, "%02d:00" % h), d)[0]:
                    self.assertFalse(EC.check(known, at(d, "%02d:00" % h), d)[0])


class Verify(unittest.TestCase):
    def test_the_built_calendar_passes_the_full_check(self):
        with open(BUILT) as fh:
            cal = json.load(fh)
        rep = EC.verify(cal)
        self.assertTrue(rep["ok"], rep["failures"])
        self.assertEqual(rep["full_coverage"], ["2022-01-01", "2026-12-09"])
        known = EC.as_known(cal)
        orig = [e for e in known["events"] if e.get("as_originally_scheduled")]
        self.assertEqual(len(orig), 13)
        self.assertEqual(sum(1 for e in orig if e["time_et"] is None), 7)   # BLS: original times not stated
        d = datetime.date(2025, 10, 3)
        self.assertTrue(EC.check(cal, at(d, "10:00"), d)[0])
        self.assertFalse(EC.check(known, at(d, "10:00"), d)[0])

    def test_no_coverage_fails(self):
        cal = H.test_calendar()
        cal["coverage"] = []
        self.assertFalse(EC.verify(cal)["ok"])

    def test_the_cli(self):
        r = H.Root()
        try:
            with open(BUILT) as fh:
                r.write("calendar.json", json.load(fh))
            code, out, err = cli(prop, "--root", r.trader, "calendar", "verify")
            self.assertEqual(code, 0, out + err)
            self.assertIn("calendar OK", out)
            self.assertIn("2022-01-01 .. 2026-12-09", out)
        finally:
            r.close()


class Costs(unittest.TestCase):
    def test_higher_costs_never_improve_the_result(self):
        res = BT.run(TS.SPEC, "MNQ", TB.history(50), TB.CAL, policy="cost_model")
        rep = BT.cost_sensitivity(res["trades"], TB.COSTS, ["MNQ"])
        rows = rep["scenarios"]
        self.assertEqual(rows[0]["scenario"], "estimated")
        base = Decimal(rows[0]["metrics"]["mean_r"])
        for r in rows[1:]:
            self.assertLess(Decimal(r["metrics"]["mean_r"]), base, r["scenario"])
            self.assertGreater(Decimal(r["costs_per_contract"]["MNQ"]["round_turn_usd"]),
                               Decimal(rows[0]["costs_per_contract"]["MNQ"]["round_turn_usd"]))
        self.assertIn("NOT VERIFIED", rep["label"])
        self.assertTrue(rows[0]["costs_per_contract"]["MNQ"]["unverified"])

    def test_breakeven_ticks(self):
        res = BT.run(TS.SPEC, "MNQ", TB.history(50), TB.CAL, policy="cost_model")
        rep = BT.cost_sensitivity(res["trades"], TB.COSTS, ["MNQ"])
        be = rep["breakeven_extra_ticks_per_side"]
        if Decimal(rep["scenarios"][0]["metrics"]["mean_r"]) > 0:
            self.assertIsNotNone(be)
            worse = BT.metrics(res["trades"], BT._scaled(TB.COSTS, 0, be, 1))["mean_r"]
            better = BT.metrics(res["trades"], BT._scaled(TB.COSTS, 0, be - 1, 1))["mean_r"]
            self.assertLessEqual(Decimal(worse), 0)
            self.assertGreater(Decimal(better), 0)


class Cli(unittest.TestCase):
    def setUp(self):
        self.r = H.Root()
        self.rows = [dict(b, **{k: str(b[k]) for k in ("open", "high", "low", "close")}) for b in TB.history(50)]

    def tearDown(self):
        self.r.close()

    def bars(self, kind):
        p = os.path.join(self.r.dir, "%s.json" % kind)
        with open(p, "w") as fh:
            json.dump({"schema": "tradercore.records/1", "provenance": {"kind": kind, "source": "made up for a test"},
                       "bars": self.rows}, fh)
        return p

    def bt(self, path, *extra):
        return cli(prop, "--root", self.r.trader, "backtest", "--bars", path, "--root-symbol", "MNQ", "--json", *extra)

    def test_cost_model_is_exploratory_and_shows_the_cost_scenarios(self):
        code, out, err = self.bt(self.bars("synthetic"), "--allow-synthetic", "--policy", "cost_model")
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertIn("EXPLORATORY", doc["exploratory"])
        self.assertEqual(len(doc["cost_sensitivity"]["scenarios"]), len(BT.COST_SCENARIOS))
        self.assertTrue(doc["calendar_view"].startswith("as_known"))
        code, out, err = self.bt(self.bars("synthetic"), "--allow-synthetic")
        self.assertNotIn("exploratory", json.loads(out))

    def test_the_holdout_refuses_cost_model_on_real_data(self):
        # the "historical" label is a test of the guard: these bars are made up, and nothing is run
        code, _, err = self.bt(self.bars("historical"), "--policy", "cost_model", "--holdout")
        self.assertEqual(code, 1)
        self.assertIn("never run with policy cost_model", err)

    def test_v1_and_v2_are_two_trials_on_the_same_data(self):
        p = self.bars("synthetic")
        self.bt(p, "--allow-synthetic", "--policy", "cost_model")
        code, out, err = self.bt(p, "--allow-synthetic", "--policy", "cost_model", "--spec", "orb-v2")
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual(doc["strategy"], "orb v2")
        self.assertEqual(doc["overfitting"]["variants_tried_on_this_data"], 2)


if __name__ == "__main__":
    unittest.main()
