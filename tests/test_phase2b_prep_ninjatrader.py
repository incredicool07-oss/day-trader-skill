"""Phase 2B preparation: the NinjaTrader 8 import formats from the official
help guide (importing.htm / exporting.htm). The lines below follow the
guide's layouts with MADE-UP prices: they test the reader, nothing else."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal

from _load import ROOT, load
from _phase1 import run

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import dataquality as Q   # noqa: E402
from tradercore import ninjatrader as NT  # noqa: E402

data = load("trader-contracts", "data")
NS = 10 ** 9

# 2027-01-04 15:00 UTC = 10:00 New York (winter)
BARS = "20270104 150100;21000.25;21001.00;20999.75;21000.50;120\n20270104 150200;21000.50;21001.25;21000.00;21001.00;95\n"
TICK_S = "20270104 150000;21000.25;2\n20270104 150000;21000.50;1\n20270104 150130;21000.75;3\n"
TICK_SUB = "20270104 150000 1000000;21000.25;2\n20270104 150000 2500000;21000.50;1\n"
REPLAY_S = "20270104 150000;21000.25;21000.00;21000.25;2\n"
BID = "20270104 150000 0000000;21000.00;5\n20270104 150010 0000000;21000.25;4\n"
ASK = "20270104 150005 0000000;21000.50;3\n20270104 150010 0000000;21000.75;2\n"


class Formats(unittest.TestCase):
    def test_every_layout_of_the_guide(self):
        k, b = NT.parse(BARS, "UTC", "end")
        self.assertEqual((k, b[0]["ts_event"] % (60 * NS)), ("bars", 0))
        k, t = NT.parse(TICK_S, "UTC")
        self.assertEqual((k, len(t), "bid_px_00" in t[0]), ("ticks", 3, False))
        k, t = NT.parse(TICK_SUB, "UTC")
        self.assertEqual(t[1]["ts_event"] % NS, 250000000)            # 2500000 x 100 ns = 0.25 s
        k, t = NT.parse(REPLAY_S, "UTC")
        self.assertEqual((k, t[0]["bid_px_00"]), ("ticks", Decimal("21000.00")))

    def test_the_file_name_says_the_data_type(self):
        self.assertEqual(NT.data_type_from_name("MNQ 03-27.Last.txt"), "Last")
        self.assertEqual(NT.data_type_from_name("MES 03-27.Bid.txt"), "Bid")
        self.assertIsNone(NT.data_type_from_name("export.txt"))
        with self.assertRaises(NT.NinjaError):
            NT.parse(BARS, "UTC", "end", data_type="Bid")              # bid-price bars are not trades
        with self.assertRaises(NT.NinjaError):
            NT.parse(REPLAY_S, "UTC", data_type="Ask")

    def test_mixed_layouts_are_refused(self):
        with self.assertRaises(NT.NinjaError):
            NT.parse(TICK_S + REPLAY_S, "UTC")

    def test_bid_and_ask_files_make_quotes_only_once_both_are_known(self):
        _, b = NT.parse(BID, "UTC", data_type="Bid")
        _, a = NT.parse(ASK, "UTC", data_type="Ask")
        q = NT.merge_bid_ask(b, a)
        self.assertEqual([(x["bid_px_00"], x["ask_px_00"]) for x in q],
                         [(Decimal("21000.00"), Decimal("21000.50")), (Decimal("21000.25"), Decimal("21000.50")),
                          (Decimal("21000.25"), Decimal("21000.75"))])  # nothing before 15:00:05
        rep = Q.check_quotes(q, "MNQ")
        self.assertEqual(rep["verdict"], "usable")
        self.assertEqual(NT.ticks_to_quotes(NT.parse(TICK_S, "UTC")[1]), [])   # plain ticks carry no quote

    def test_the_export_convention_is_warned_about_not_assumed(self):
        self.assertEqual(NT.convention_warnings("UTC", "end"), [])
        self.assertEqual(len(NT.convention_warnings("America/New_York", "start")), 2)
        prov = NT.provenance("x.txt", "test", "UTC", "end", "bars")
        self.assertFalse(prov["format_verified"])
        self.assertTrue(all(u.startswith("https://ninjatrader.com/") for u in prov["format_reference"]))


class Cli(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.trader = os.path.join(self.dir, "trader")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, name, text):
        p = os.path.join(self.dir, name)
        with open(p, "w") as fh:
            fh.write(text)
        return p

    def test_ticks_with_bid_and_ask_files(self):
        last = self.write("MNQ 03-27.Last.txt", TICK_SUB)
        bid = self.write("MNQ 03-27.Bid.txt", BID)
        ask = self.write("MNQ 03-27.Ask.txt", ASK)
        out = os.path.join(self.dir, "r.json")
        code, o, err = run(data, "--root", self.trader, "import-nt", "--file", last, "--tz", "UTC",
                           "--provider", "test", "--bid", bid, "--ask", ask, "--out", out)
        self.assertEqual(code, 0, o + err)
        with open(out) as fh:
            doc = json.load(fh)
        self.assertEqual(len(doc["bars"]), 1)
        self.assertEqual(list(doc["spread_by_minute"].values())[0]["max_ticks"], 2)
        self.assertEqual(doc["provenance"]["quotes_from"], ["MNQ 03-27.Bid.txt", "MNQ 03-27.Ask.txt"])

    def test_a_bid_file_alone_is_refused(self):
        bid = self.write("MNQ 03-27.Bid.txt", BID)
        code, _, err = run(data, "--root", self.trader, "import-nt", "--file", bid, "--tz", "UTC", "--provider", "t")
        self.assertEqual(code, 1)
        self.assertIn("--bid/--ask", err)

    def test_a_non_export_convention_warns(self):
        f = self.write("MNQ 03-27.Last.txt", BARS)
        code, o, _ = run(data, "--root", self.trader, "import-nt", "--file", f, "--tz", "America/New_York",
                         "--stamp", "end", "--provider", "t")
        self.assertIn("warning: NinjaTrader exports are in UTC", o)


class FrontContract(unittest.TestCase):
    def test_only_the_front_contract_each_day(self):
        from tradercore import backtest as BT
        ns = 1797951600 * NS                               # 2026-12-22 15:00 UTC (after the December roll)
        bars = [{"ts_event": ns, "symbol": "MNQH27", "open": 1, "high": 1, "low": 1, "close": 1},
                {"ts_event": ns, "symbol": "MNQZ26", "open": 2, "high": 2, "low": 2, "close": 2}]
        keep, info = BT.front_only(bars, "MNQ")
        self.assertEqual([b["symbol"] for b in keep], ["MNQH27"])
        self.assertEqual(info["dropped"], 1)
        keep, info = BT.front_only(bars[1:], "MNQ")
        self.assertEqual((keep, info["days_without_front"]), ([], ["2026-12-22"]))
        self.assertEqual(len(BT.front_only([dict(bars[0], symbol=None)], "MNQ")[0]), 1)


if __name__ == "__main__":
    unittest.main()
