"""Phase 2A.1, block 4: ORB v1, the versioned reference strategy, with ONE
engine for the backtest and the simulated route. Every bar below is MADE UP
(synthetic): it tests the code, never the strategy."""

import copy
import datetime
import json
import os
import sys
import unittest
from decimal import Decimal

from _load import ROOT
import _phase1 as H

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import session as S    # noqa: E402
from tradercore import strategy as ST  # noqa: E402

NS = 10 ** 9
DAY = datetime.date(2026, 12, 8)
CAL = H.test_calendar()
SPEC = ST.load("orb-v1")


def ns(hhmm, day=DAY):
    u = S.eastern_to_utc(datetime.datetime.combine(day, datetime.datetime.strptime(hhmm, "%H:%M").time()))
    return int((u - datetime.datetime(1970, 1, 1)).total_seconds()) * NS


def bar(hhmm, o, h, l, c, v=100, day=DAY):
    return {"ts_event": ns(hhmm, day), "open": Decimal(o), "high": Decimal(h), "low": Decimal(l),
            "close": Decimal(c), "volume": v}


def minutes(start, end):
    t = datetime.datetime.strptime(start, "%H:%M")
    stop = datetime.datetime.strptime(end, "%H:%M")
    while t <= stop:
        yield t.strftime("%H:%M")
        t += datetime.timedelta(minutes=1)


def day(breakout="buy", after=None, skip=(), override=None):
    """Range 20995 - 21005 (40 MNQ ticks) from 09:30; a breakout bar at 09:50."""
    bars = []
    for m in minutes("09:30", "09:44"):
        bars.append(bar(m, "21000", "21005" if m == "09:31" else "21002", "20995" if m == "09:33" else "20998",
                        "21000"))
    for m in minutes("09:45", "09:49"):
        bars.append(bar(m, "21000", "21003", "20997", "21000"))
    if breakout == "buy":
        bars.append(bar("09:50", "21003", "21006.50", "21002", "21006"))
    elif breakout == "sell":
        bars.append(bar("09:50", "20997", "20998", "20993.50", "20994"))
    else:
        bars.append(bar("09:50", "21000", "21003", "20997", "21000"))
    rest = after or {}
    for m in minutes("09:51", "15:59"):
        if m in rest:
            bars.append(rest[m])
        elif breakout == "sell":
            bars.append(bar(m, "20994", "20995", "20993", "20994"))
        elif breakout == "none":
            bars.append(bar(m, "21000", "21003", "20997", "21000"))
        else:
            bars.append(bar(m, "21006.25" if m == "09:51" else "21007", "21008", "21006", "21007"))
    bars = [b for b in bars if S.to_eastern(datetime.datetime(1970, 1, 1) + datetime.timedelta(
        seconds=b["ts_event"] // NS)).strftime("%H:%M") not in skip]
    for k, v in (override or {}).items():
        for b in bars:
            if b["ts_event"] == ns(k):
                b.update(v)
    return bars


def run(bars, policy="cost_model", calendar=CAL, spec=SPEC, quotes=None):
    return ST.run_day(spec, "MNQ", DAY, bars, calendar, quotes, policy)


class Spec(unittest.TestCase):
    def test_the_spec_is_versioned_by_its_hash(self):
        self.assertEqual((SPEC["name"], SPEC["version"]), ("orb", "1"))
        self.assertEqual(SPEC["sha256"], ST.spec_hash(SPEC))
        self.assertEqual(ST.load("orb-v1")["sha256"], SPEC["sha256"])          # reproducible
        bad = dict(SPEC, opening_range_minutes=30)
        with self.assertRaises(ST.StrategyError):
            ST.validate(bad)                                                  # edited, old hash
        v = ST.variant(SPEC, **{"entry.window_to_et": "10:30"})
        self.assertNotEqual(v["sha256"], SPEC["sha256"])
        self.assertTrue(v["version"].startswith("1+"))
        with self.assertRaises(ST.StrategyError):
            ST.variant(SPEC, **{"entry.nothing": 1})
        with self.assertRaises(ST.StrategyError):
            ST.variant(SPEC, **{"exit.ambiguous_bar": "target_first"})

    def test_the_file_says_it_is_not_evidence(self):
        with open(os.path.join(ROOT, "trader-prop", "strategies", "orb-v1.json")) as fh:
            text = fh.read()
        self.assertIn("NOT evidence", text)
        self.assertIn("NOT optimised", text)


class Rules(unittest.TestCase):
    def test_long_breakout_to_the_target(self):
        r = run(day("buy", after={"10:10": bar("10:10", "21010", "21019", "21009", "21018")}))
        t = r["trade"]
        self.assertEqual(r["status"], "trade", r)
        self.assertEqual(r["opening_range"], {"high": "21005", "low": "20995"})
        self.assertEqual((t["entry"], t["stop"], t["target"]), ("21006.25", "21000.00", "21018.75"))
        self.assertEqual(t["why"], "target filled")
        self.assertEqual(t["exit_ts"], ns("10:10"))
        self.assertEqual(t["pnl_ticks"], 50)

    def test_short_breakout(self):
        bars = day("sell", override={"09:51": {"open": Decimal("20993.75")}})
        r = run(bars)
        t = r["trade"]
        self.assertEqual((t["side"], t["entry"], t["stop"]), ("sell", "20993.75", "21000.00"))
        self.assertEqual(t["why"], "flat by the close")
        self.assertEqual(t["exit_ts"], ns("15:54"))

    def test_a_bar_touching_both_is_the_stop(self):
        r = run(day("buy", after={"10:00": bar("10:00", "21007", "21020", "20999", "21010")}))
        self.assertEqual((r["trade"]["why"], r["trade"]["exit"]), ("stop touched", "21000.00"))

    def test_a_gap_through_the_stop_fills_at_the_open(self):
        r = run(day("buy", after={"10:00": bar("10:00", "20990", "20992", "20985", "20991")}))
        self.assertEqual(r["trade"]["exit"], "20990.00")
        self.assertIn("gapped", r["trade"]["why"])
        self.assertEqual(r["trade"]["pnl_ticks"], -65)

    def test_flat_by_bar_missing(self):
        r = run(day("buy", skip=("15:54",)))
        self.assertEqual(r["trade"]["exit_ts"], ns("15:55"))
        self.assertIn("next bar's open", r["trade"]["why"])
        self.assertTrue(any("flat-by bar missing" in f for f in r["flags"]))

    def test_invalidations(self):
        self.assertIn("opening range incomplete", run(day(skip=("09:37",)))["reason"])
        narrow = day(override=dict((m, {"high": Decimal("21000.50"), "low": Decimal("20999.75")})
                                   for m in minutes("09:30", "09:44")))
        self.assertIn("outside 8 .. 400", run(narrow)["reason"])
        self.assertIn("back inside the range", run(day(override={"09:51": {"open": Decimal("21004")}}))["reason"])
        self.assertIn("is missing", run(day(skip=("09:51",)))["reason"])
        self.assertIn("no breakout", run(day("none"))["reason"])
        thin = day(override=dict((m, {"volume": 3}) for m in minutes("09:45", "09:50")))
        self.assertIn("liquidity", run(thin)["reason"])

    def test_the_strict_policy_needs_quotes(self):
        r = run(day(), policy="block")
        self.assertEqual(r["status"], "no_trade")
        self.assertIn("spread: no bid/ask quotes", r["reason"])
        q = {ns("09:50"): {"max_ticks": 1, "last_ticks": 1, "quotes": 3, "one_sided": 0, "crossed": 0}}
        self.assertEqual(run(day(), policy="block", quotes=q)["status"], "trade")
        q[ns("09:50")]["max_ticks"] = 5
        self.assertIn("spread", run(day(), policy="block", quotes=q)["reason"])

    def test_the_calendar_window_invalidates(self):
        cal = H.test_calendar([{"type": "CPI", "date": "2026-12-08", "time_et": "10:00", "status": "unverified"}])
        r = run(day(), calendar=cal)
        self.assertIn("economic_calendar", r["reason"])
        self.assertIn("no economic calendar", run(day(), calendar=None)["reason"])

    def test_one_attempt_a_day(self):
        r = run(day(override={"09:51": {"open": Decimal("21004")}}))
        self.assertEqual(r["status"], "no_trade")        # no second try on the later bars


class NoLookAhead(unittest.TestCase):
    def test_future_bars_never_change_a_past_decision(self):
        base = day("buy", after={"11:00": bar("11:00", "21010", "21019", "21009", "21018")})
        full = ST.Engine(SPEC, "MNQ", DAY, CAL, policy="cost_model")
        for b in base:
            full.on_bar(b)
        for k in range(5, 40):
            cut = base[k]["ts_event"]
            other = copy.deepcopy(base)
            for b in other[k:]:                      # a completely different future
                b.update(open=Decimal("20000"), high=Decimal("20001"), low=Decimal("19999"), close=Decimal("20000"))
            eng = ST.Engine(SPEC, "MNQ", DAY, CAL, policy="cost_model")
            for b in other:
                eng.on_bar(b)
            self.assertEqual([x for x in eng.log if x[0] is not None and x[0] < cut],
                             [x for x in full.log if x[0] is not None and x[0] < cut], k)

    def test_the_signal_is_made_before_the_fill_bar_exists(self):
        bars = day()
        eng = ST.Engine(SPEC, "MNQ", DAY, CAL, policy="cost_model")
        for b in bars:
            eng.on_bar(b)
            if b["ts_event"] == ns("09:50"):
                self.assertEqual((eng.state, eng.trade), ("pending", None))
        self.assertEqual(eng.trade["entry_ts"], ns("09:51"))


class SameRulesForBoth(unittest.TestCase):
    def test_the_route_feeding_bar_by_bar_equals_the_backtest(self):
        for bars in (day("buy"), day("sell"), day("buy", after={"10:00": bar("10:00", "21007", "21020", "20999",
                                                                            "21010")}), day(skip=("09:51",))):
            back = run(bars)
            live = ST.Engine(SPEC, "MNQ", DAY, CAL, policy="cost_model")
            plans = []
            for b in bars:                                # one bar at a time, as each completes
                live.on_bar(b)
                p = ST.plan_for_route(live)
                if p and not plans:
                    plans.append(p)
            self.assertEqual(json.dumps(live.finish(), sort_keys=True), json.dumps(back, sort_keys=True))
            if back["trade"]:
                p = plans[0]
                self.assertEqual((p["entry"], p["stop"], p["target"], p["side"]),
                                 (back["trade"]["entry"], back["trade"]["stop"], back["trade"]["target"],
                                  back["trade"]["side"]))
                self.assertEqual(p["spec_sha256"], SPEC["sha256"])
                self.assertEqual(p["symbol"], "MNQZ26")

    def test_out_of_order_bars_are_refused(self):
        bars = day()
        with self.assertRaises(ST.StrategyError):
            run([bars[1], bars[0]])


if __name__ == "__main__":
    unittest.main()
