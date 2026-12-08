"""Phase 0: tradercore.session, the CME Globex week in New York time."""

import datetime
import os
import sys
import unittest

from _load import ROOT

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import session as S  # noqa: E402

DT = datetime.datetime


def at(text, **kw):
    return S.session_info(S.parse_eastern(text), **kw)


class Clock(unittest.TestCase):
    def test_new_york_to_utc_both_seasons(self):
        self.assertEqual(S.parse_eastern("2026-12-08 10:00"), DT(2026, 12, 8, 15, 0))   # EST, -5
        self.assertEqual(S.parse_eastern("2026-07-08 10:00"), DT(2026, 7, 8, 14, 0))    # EDT, -4

    def test_spring_forward_gap_is_refused(self):
        with self.assertRaises(S.SessionError):
            S.parse_eastern("2026-03-08 02:30")
        self.assertEqual(S.parse_eastern("2026-03-08 03:00"), DT(2026, 3, 8, 7, 0))

    def test_bad_time_text(self):
        with self.assertRaises(S.SessionError):
            S.parse_eastern("tomorrow at ten")


class Week(unittest.TestCase):
    def test_regular_hours(self):
        i = at("2026-12-08 10:00")
        self.assertEqual((i["segment"], i["open"], i["tradable"], i["trade_date"]),
                         ("rth", True, True, "2026-12-08"))

    def test_daily_halt(self):
        i = at("2026-12-08 17:30")
        self.assertEqual((i["segment"], i["open"], i["tradable"]), ("halt", False, False))

    def test_evening_belongs_to_the_next_trade_date(self):
        i = at("2026-12-08 18:30")
        self.assertEqual((i["segment"], i["trade_date"]), ("eth", "2026-12-09"))

    def test_friday_close_and_weekend(self):
        self.assertEqual(at("2026-12-11 16:30")["segment"], "eth")
        self.assertEqual(at("2026-12-11 16:30")["trade_date"], "2026-12-11")
        self.assertEqual(at("2026-12-11 17:00")["segment"], "weekend")
        self.assertEqual(at("2026-12-12 12:00")["segment"], "weekend")
        self.assertEqual(at("2026-12-13 17:59")["segment"], "weekend")
        sun = at("2026-12-13 18:00")
        self.assertEqual((sun["segment"], sun["open"], sun["trade_date"]), ("eth", True, "2026-12-14"))

    def test_pre_market_is_extended_hours(self):
        self.assertEqual(at("2026-12-08 09:29")["segment"], "eth")
        self.assertEqual(at("2026-12-08 09:30")["segment"], "rth")
        self.assertEqual(at("2026-12-08 16:00")["segment"], "eth")


class Holidays(unittest.TestCase):
    def test_us_holiday_is_not_tradable_by_default(self):
        i = at("2026-11-26 10:00")
        self.assertFalse(i["tradable"])
        self.assertIn("Thanksgiving", i["holiday_flag"])
        self.assertTrue(at("2026-11-26 10:00", allow_unverified_holidays=True)["tradable"])

    def test_the_evening_before_a_holiday(self):
        i = at("2026-11-25 18:30")
        self.assertEqual(i["trade_date"], "2026-11-26")
        self.assertFalse(i["tradable"])

    def test_early_close_day(self):
        i = at("2026-12-24 10:00")
        self.assertFalse(i["tradable"])
        self.assertIn("early close", i["holiday_flag"])

    def test_years_without_a_calendar_are_not_tradable(self):
        i = at("2028-03-07 10:00")
        self.assertFalse(i["tradable"])
        self.assertIn("2028", i["holiday_flag"])

    def test_same_dates_as_trader_alerts(self):
        from _load import load
        alerts = load("trader-alerts", "alerts")
        self.assertEqual(S.NYSE_HOLIDAYS, alerts.NYSE_HOLIDAYS)
        self.assertEqual(S.NYSE_EARLY_CLOSE, alerts.NYSE_EARLY_CLOSE)


if __name__ == "__main__":
    unittest.main()
