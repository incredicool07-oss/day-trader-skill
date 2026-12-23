"""Phase 2A.1, block 3: the economic calendar (verified sources only, no
invented dates), the blackout windows, and the spread / liquidity / data
quality checks on every new futures entry. Every event below is MADE UP for
the test; none is a real release date."""

import datetime
import json
import os
import sys
import unittest

from _load import ROOT
import _phase1 as H
from _phase1 import run
import test_phase11_conservative as TC
import test_phase11_simflow as SF

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import econcal as EC   # noqa: E402
from tradercore import futcheck as FC  # noqa: E402
from tradercore import signals as SG   # noqa: E402

TEMPLATE = os.path.join(ROOT, "trader-prop", "calendar", "economic-calendar.template.json")
TD = datetime.date(2026, 12, 8)


def ev(typ="CPI", date="2026-12-08", time_et="10:00", status="verified", url=None):
    return {"type": typ, "date": date, "time_et": time_et, "status": status, "verified_on": "test fixture",
            "source_url": url or "https://www.%s/made-up" % EC.AGENCY[typ]}


def utc(et):
    from tradercore import session as S
    return S.eastern_to_utc(datetime.datetime.strptime(et, "%Y-%m-%d %H:%M"))


class Calendar(unittest.TestCase):
    def test_the_shipped_template_lists_nothing(self):
        with open(TEMPLATE) as fh:
            t = json.load(fh)
        EC.validate(t)
        self.assertEqual((t["events"], t["coverage"]), ([], []))
        self.assertEqual(set(t["windows"]), set(EC.TYPES))
        ok, why = EC.check(t, utc("2026-12-08 10:06"), TD)
        self.assertFalse(ok)
        self.assertIn("does not cover", why)

    def test_no_calendar_blocks(self):
        ok, why = EC.check(None, utc("2026-12-08 10:06"), TD)
        self.assertFalse(ok)
        self.assertIn("no economic calendar", why)

    def test_only_the_agencies_own_pages(self):
        for bad in (ev("CPI", url="https://www.federalreserve.gov/x"), ev("GDP", url="https://bea.gov.evil.com/x"),
                    ev("NFP", url="http://www.bls.gov/x"), dict(ev("PCE"), verified_on=None)):
            with self.assertRaises(EC.CalendarError):
                EC.validate(H.test_calendar([bad]))
        EC.validate(H.test_calendar([ev("CPI", url="https://www.bls.gov/x"), ev("GDP", url="https://apps.bea.gov/x"),
                                     ev("FOMC_RATE_DECISION", url="https://www.federalreserve.gov/x")]))
        EC.validate(H.test_calendar([dict(ev("CPI"), status="unverified", source_url=None)]))
        bad_cov = H.test_calendar()
        bad_cov["coverage"][0]["source_urls"]["CPI"] = "https://example.com/cpi"
        with self.assertRaises(EC.CalendarError):
            EC.validate(bad_cov)

    def test_coverage_must_include_every_type_and_the_date(self):
        cal = H.test_calendar(start="2027-01-01")
        self.assertFalse(EC.check(cal, utc("2026-12-08 10:06"), TD)[0])
        cal = H.test_calendar()
        cal["coverage"][0]["types"] = ["CPI"]
        ok, why = EC.check(cal, utc("2026-12-08 10:06"), TD)
        self.assertFalse(ok)
        self.assertIn("FOMC_RATE_DECISION", why)
        self.assertTrue(EC.check(H.test_calendar(), utc("2026-12-08 10:06"), TD)[0])

    def test_windows(self):
        cal = H.test_calendar([ev("CPI", time_et="08:30"), ev("FOMC_RATE_DECISION", date="2026-12-09",
                                                             time_et="14:00")])
        self.assertFalse(EC.check(cal, utc("2026-12-08 08:01"), TD)[0])        # 29 min before
        self.assertFalse(EC.check(cal, utc("2026-12-08 09:00"), TD)[0])        # 30 min after
        self.assertTrue(EC.check(cal, utc("2026-12-08 09:01"), TD)[0])
        td9 = datetime.date(2026, 12, 9)
        self.assertFalse(EC.check(cal, utc("2026-12-09 13:00"), td9)[0])       # 60 min before FOMC
        self.assertFalse(EC.check(cal, utc("2026-12-09 15:30"), td9)[0])       # 90 min after
        self.assertTrue(EC.check(cal, utc("2026-12-09 15:31"), td9)[0])

    def test_an_unverified_event_still_blocks(self):
        cal = H.test_calendar([dict(ev("NFP"), status="unverified", source_url=None)])
        ok, why = EC.check(cal, utc("2026-12-08 10:06"), TD)
        self.assertFalse(ok)
        self.assertIn("unverified", why)


MARKET = {"spread_ticks": 1, "spread_ok": True, "liquidity_ok": True, "quality": "usable"}


class Signals(unittest.TestCase):
    CAL = H.test_calendar()

    def ev(self, market, **st):
        crit, warns = SG.evaluate(self.CAL, utc("2026-12-08 10:06"), TD, market, st)
        return dict((c["id"], c["ok"]) for c in crit), warns

    def test_all_pass_with_quotes(self):
        ok, warns = self.ev(MARKET)
        self.assertEqual(ok, {"economic_calendar": True, "spread": True, "liquidity": True, "data_quality": True})
        self.assertEqual(warns, [])

    def test_strict_by_default_without_quotes(self):
        ok, _ = self.ev(None)
        self.assertEqual((ok["spread"], ok["liquidity"]), (False, False))

    def test_the_cost_model_policy_warns(self):
        ok, warns = self.ev(None, market_checks_without_quotes="cost_model")
        self.assertTrue(ok["spread"] and ok["liquidity"])
        self.assertEqual(len(warns), 2)
        with self.assertRaises(ValueError):
            self.ev(None, market_checks_without_quotes="ignore")

    def test_wide_spread_thin_market_rejected_data(self):
        self.assertFalse(self.ev(dict(MARKET, spread_ticks=3))[0]["spread"])
        self.assertTrue(self.ev(dict(MARKET, spread_ticks=3), max_spread_ticks=3)[0]["spread"])
        self.assertFalse(self.ev(dict(MARKET, liquidity_ok=False))[0]["liquidity"])
        self.assertFalse(self.ev(dict(MARKET, quality="rejected"))[0]["data_quality"])


class Routes(TC.RouteBase):
    doc = TC.DOC

    def test_a_release_blocks_new_entries_but_not_exits(self):
        self.r.write("calendar.json", H.test_calendar([ev("CPI", time_et="10:00")]))
        res = self.check([self.order()])
        self.assertEqual(res[0]["verdict"], "BLOCK")
        self.assertIn("economic_calendar", " ".join(res[0]["reasons"]))
        ids = [c["id"] for c in res[0]["gate"]["signal_checks"] if not c["ok"]]
        self.assertEqual(ids, ["economic_calendar"])

    def test_no_calendar_file_blocks(self):
        os.remove(self.r.path("calendar.json"))
        res = self.check([self.order()])
        self.assertIn("no economic calendar", " ".join(res[0]["reasons"]))

    def test_a_signal_without_quotes_is_blocked_by_default(self):
        o = self.order()
        o["plan"]["data"] = H.data_block(market=False)
        res = self.check([o])
        self.assertEqual(res[0]["verdict"], "BLOCK")
        self.assertIn("spread: no bid/ask quotes", " ".join(res[0]["reasons"]))

    def test_a_damaged_calendar_is_refused(self):
        with open(self.r.path("calendar.json"), "w") as fh:
            fh.write("{not json")
        with self.assertRaises(EC.CalendarError):
            self.r.ctx()


class Execution(SF.Route):
    def test_execution_cancels_an_entry_that_moved_into_a_window(self):
        code, res = self.through_risk()
        self.assertEqual(code, 0, res)
        self.ticket("approve", "--index", "1", "--reply", "yes")
        # a release (made up) at 10:20 is now 13 min away: its window began at 09:50
        self.r.write("calendar.json", H.test_calendar([ev("NFP", time_et="10:20")]))
        code, out, err = self.ticket("simulate", "--index", "1", "--price", "20997.50")
        self.assertEqual(code, 1)
        self.assertIn("economic calendar", err)
        self.assertEqual(sorted(self.ledger().values()), ["cancelled"])

    def test_an_exit_during_a_release_is_allowed(self):
        code, res = self.through_risk()
        self.ticket("approve", "--index", "1", "--reply", "yes")
        self.ticket("simulate", "--index", "1", "--price", "20997.50")
        self.r.write("calendar.json", H.test_calendar([ev("CPI", time_et="10:05")]))
        self.write_exit(10)
        code, out, _ = self.check(now="2026-12-08 10:08")
        self.assertEqual(json.loads(out)["results"][0]["verdict"], "PASS", out)


if __name__ == "__main__":
    unittest.main()
