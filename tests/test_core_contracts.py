"""Phase 0: tradercore.contracts, exact tick arithmetic for MNQ, MES, ES and NQ."""

import datetime
import os
import sys
import unittest
from decimal import Decimal

from _load import ROOT

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import contracts as C  # noqa: E402

D = Decimal


class Specs(unittest.TestCase):
    def test_tick_values(self):
        self.assertEqual(C.SPECS["MES"].tick_value, D("1.25"))
        self.assertEqual(C.SPECS["MNQ"].tick_value, D("0.50"))
        self.assertEqual(C.SPECS["ES"].tick_value, D("12.50"))
        self.assertEqual(C.SPECS["NQ"].tick_value, D("5.00"))

    def test_micro_is_a_tenth_of_the_mini(self):
        for micro, mini in (("MES", "ES"), ("MNQ", "NQ")):
            self.assertEqual(C.SPECS[micro].point_value * 10, C.SPECS[mini].point_value)
            self.assertEqual(C.SPECS[micro].micro_of, mini)

    def test_priority_is_mnq_and_mes(self):
        self.assertEqual(C.PRIORITY, ("MNQ", "MES"))
        self.assertTrue(C.SPECS["MNQ"].priority and C.SPECS["MES"].priority)
        self.assertFalse(C.SPECS["ES"].priority or C.SPECS["NQ"].priority)

    def test_symbol_spellings(self):
        for s, root in (("MES", "MES"), ("/MNQ", "MNQ"), ("MES=F", "MES"), ("mesz26", "MES"),
                        ("MNQZ2026", "MNQ"), ("NQH7", "NQ"), ("ESM26", "ES")):
            self.assertEqual(C.get_spec(s).root, root, s)
        for bad in ("ZZZ", "", "AAPL", "MESZ"):
            with self.assertRaises(C.ContractError, msg=bad):
                C.get_spec(bad)


class Months(unittest.TestCase):
    today = datetime.date(2026, 12, 8)

    def test_parse_contract_years(self):
        c = C.parse_contract("MESZ6", self.today)
        self.assertEqual((c.year, c.month, c.code), (2026, 12, "MESZ26"))
        self.assertEqual(C.parse_contract("MNQH7", self.today).year, 2027)
        self.assertEqual(C.parse_contract("MESZ5", self.today).year, 2035)   # one digit looks forward
        self.assertEqual(C.parse_contract("MESZ2025", self.today).year, 2025)

    def test_only_quarterly_months(self):
        with self.assertRaises(C.ContractError):
            C.parse_contract("MESF27", self.today)

    def test_third_friday_and_roll(self):
        self.assertEqual(C.expiry(2026, 12), datetime.date(2026, 12, 18))
        self.assertEqual(C.expiry(2026, 3), datetime.date(2026, 3, 20))
        self.assertEqual(C.expiry(2027, 3), datetime.date(2027, 3, 19))
        self.assertEqual(C.expiry(2026, 9), datetime.date(2026, 9, 18))
        self.assertEqual(C.roll_date(2026, 12), datetime.date(2026, 12, 10))
        self.assertEqual(C.roll_date(2026, 12).weekday(), 3)  # Thursday

    def test_front_contract_rolls_on_the_roll_date(self):
        self.assertEqual(C.front_contract("MES", datetime.date(2026, 12, 9)).code, "MESZ26")
        self.assertEqual(C.front_contract("MES", datetime.date(2026, 12, 10)).code, "MESH27")
        self.assertEqual(C.front_contract("MNQ", datetime.date(2026, 3, 11)).code, "MNQH26")
        self.assertEqual(C.front_contract("MNQ", datetime.date(2026, 3, 12)).code, "MNQM26")
        self.assertEqual(C.front_contract("MNQ", datetime.date(2026, 12, 31)).code, "MNQH27")


class Ticks(unittest.TestCase):
    mes = C.SPECS["MES"]
    mnq = C.SPECS["MNQ"]

    def test_grid(self):
        self.assertTrue(C.is_on_tick("6000.25", self.mes))
        self.assertFalse(C.is_on_tick("6000.10", self.mes))
        with self.assertRaises(C.ContractError):
            C.require_on_tick("6000.10", self.mes)
        for bad in ("0", "-1.00"):
            with self.assertRaises(C.ContractError):
                C.require_on_tick(bad, self.mes)

    def test_floats_are_refused(self):
        with self.assertRaises(C.ContractError):
            C.dec(0.1)
        with self.assertRaises(C.ContractError):
            C.dec("nan")
        self.assertEqual(C.dec("0.1") + C.dec("0.2"), D("0.3"))

    def test_rounding_is_explicit(self):
        self.assertEqual(C.round_to_tick("6000.10", self.mes, "down"), D("6000.00"))
        self.assertEqual(C.round_to_tick("6000.10", self.mes, "up"), D("6000.25"))
        self.assertEqual(C.round_to_tick("6000.10", self.mes, "nearest"), D("6000.00"))
        self.assertEqual(C.round_to_tick("6000.125", self.mes, "nearest"), D("6000.25"))
        with self.assertRaises(C.ContractError):
            C.round_to_tick("6000.10", self.mes, "banker")

    def test_conservative_rounding_widens_risk(self):
        self.assertEqual(C.conservative_stop("5990.10", self.mes, "buy"), D("5990.00"))
        self.assertEqual(C.conservative_stop("6010.10", self.mes, "sell"), D("6010.25"))
        self.assertEqual(C.conservative_target("6020.10", self.mes, "buy"), D("6020.00"))
        self.assertEqual(C.conservative_target("5980.10", self.mes, "sell"), D("5980.25"))

    def test_pnl(self):
        self.assertEqual(C.pnl_usd(self.mes, "buy", "6000", "6010", 2), D("100"))
        self.assertEqual(C.pnl_usd(self.mnq, "short", "21000", "20990", 3), D("60"))
        self.assertEqual(C.pnl_usd(self.mnq, "buy", "21000", "20995", 1), D("-10"))
        self.assertEqual(C.pnl_usd(self.mes, "buy", "6000.25", "6000.50", 1), D("1.25"))
        with self.assertRaises(C.ContractError):
            C.pnl_usd(self.mes, "buy", "6000", "6010", 0)

    def test_stop_risk(self):
        self.assertEqual(C.stop_risk(self.mnq, "buy", "21000.25", "20980.25"), (80, D("40.00")))
        self.assertEqual(C.stop_risk(self.mes, "sell", "6000", "6006"), (24, D("30.00")))
        for side, stop in (("buy", "6000"), ("buy", "6001"), ("sell", "5999")):
            with self.assertRaises(C.ContractError):
                C.stop_risk(self.mes, side, "6000", stop)

    def test_the_stock_path_matches_the_readme_trade(self):
        # TSLA in the README: entry 364.18, stop 358.32, 5.86 a share
        self.assertEqual(C.stop_risk(C.STOCK, "buy", "364.18", "358.32"), (586, D("5.86")))

    def test_side_words(self):
        self.assertEqual(C.side_of("LONG"), "buy")
        self.assertEqual(C.side_of("short"), "sell")
        with self.assertRaises(C.ContractError):
            C.side_of("hold")


if __name__ == "__main__":
    unittest.main()
