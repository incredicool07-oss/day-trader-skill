"""Phase 2A.1, block 2: quarantine of rejected data, spread / bid-ask /
liquidity checks, and reading NinjaTrader Desktop export files (no
connection). Every record below is made up: it tests the software only."""

import datetime
import json
import os
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal

from _load import ROOT, load
from _phase1 import run
import test_phase2a_data as D

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import dataquality as Q   # noqa: E402
from tradercore import datastore as DS    # noqa: E402
from tradercore import incidents as INC   # noqa: E402
from tradercore import ninjatrader as NT  # noqa: E402

data = load("trader-contracts", "data")
NS = 10 ** 9


def jload(path):
    with open(path) as fh:
        return json.load(fh)


def quote(et, bid, ask, **kw):
    q = {"ts_event": D.ns(et), "bid_px_00": None if bid is None else Decimal(bid),
         "ask_px_00": None if ask is None else Decimal(ask)}
    q.update(kw)
    return q


class Tmp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, name, text):
        p = os.path.join(self.dir, name)
        with open(p, "w") as fh:
            fh.write(text)
        return p


class Quarantine(Tmp):
    def test_a_rejected_file_is_kept_byte_for_byte_and_never_read(self):
        src = self.write("bars.csv", "bad,data\n1,2\n")
        dest = DS.quarantine(self.dir, src, "conflicting duplicates", {"verdict": "rejected"},
                             now_iso="2026-12-23T10:00:00Z")
        with open(dest) as fh:
            self.assertEqual(fh.read(), "bad,data\n1,2\n")
        meta = jload(dest + ".quarantine.json")
        self.assertEqual((meta["reason"], meta["source_file"]), ("conflicting duplicates", "bars.csv"))
        self.assertEqual(DS.quarantined(self.dir), [dest + ".quarantine.json"])
        with self.assertRaises(DS.StoreError):
            DS.read(dest)
        with self.assertRaises(DS.StoreError):
            DS.quarantine(self.dir, src, " ")
        with self.assertRaises(DS.StoreError):
            DS.path_for(self.dir, "_quarantine", "ohlcv-1m", "MNQ", "2026-12-18")

    def test_cli_store_quarantines_rejected_data_and_logs_it(self):
        csv = ("ts_event,instrument_id,open,high,low,close,volume\n"
               "%d,1,21000000000000,21001000000000,20999000000000,21000500000000,5\n"
               "%d,1,21000000000000,21001000000000,20999000000000,21000750000000,5\n") % (
            D.ns("2026-12-08 10:00"), D.ns("2026-12-08 10:00"))
        src = self.write("dup.csv", csv)
        trader = os.path.join(self.dir, "trader")
        code, _, err = run(data, "--root", trader, "store", "--csv", src, "--schema", "ohlcv-1m",
                           "--symbol", "MNQ.v.0", "--day", "2026-12-08", "--source", "test", "--root-symbol", "MNQ")
        self.assertEqual(code, 1)
        self.assertIn("quarantined", err)
        self.assertEqual(len(DS.quarantined(os.path.join(trader, "data"))), 1)
        rows = INC.IncidentLog(os.path.join(trader, "state", "incidents.jsonl")).rows()
        self.assertEqual((rows[0]["component"], rows[0]["severity"]), ("data", "warning"))
        self.assertFalse(os.path.exists(os.path.join(trader, "state", "breaker.json")))   # data never trips it


class Quotes(unittest.TestCase):
    def test_spread_per_minute(self):
        qs = [quote("2026-12-08 10:00", "21000.00", "21000.25"), quote("2026-12-08 10:00", "21000.00", "21000.75"),
              quote("2026-12-08 10:01", "21000.25", "21000.50")]
        rep = Q.check_quotes(qs, "MNQ", max_spread_ticks=2)
        m = rep["spread_by_minute"][Q._min_key(D.ns("2026-12-08 10:00"))]
        self.assertEqual((m["max_ticks"], m["last_ticks"], m["quotes"]), (3, 3, 2))
        self.assertIn("wide_spread", rep["counts"])
        self.assertEqual(Q.spread_check(rep["spread_by_minute"], D.ns("2026-12-08 10:00"))[0], False)
        self.assertEqual(Q.spread_check(rep["spread_by_minute"], D.ns("2026-12-08 10:01"))[0], True)
        ok, why = Q.spread_check(rep["spread_by_minute"], D.ns("2026-12-08 10:05"))
        self.assertFalse(ok)
        self.assertIn("unknown", why)

    def test_bad_books(self):
        rep = Q.check_quotes([quote("2026-12-08 10:00", "21000.50", "21000.25")], "MNQ")
        self.assertIn("crossed_book", rep["counts"])
        self.assertEqual(rep["verdict"], "rejected")
        rep = Q.check_quotes([quote("2026-12-08 10:00", "21000.10", "21000.25")], "MNQ")
        self.assertIn("off_tick", rep["counts"])
        rep = Q.check_quotes([quote("2026-12-08 10:00", None, "21000.25")], "MNQ")
        self.assertIn("one_sided", rep["counts"])
        m = list(rep["spread_by_minute"].values())[0]
        self.assertIsNone(m["max_ticks"])                  # never filled in
        rep = Q.check_quotes([quote("2026-12-08 10:00", "21000.25", "21000.25", bid_sz_00=0)], "MNQ")
        self.assertIn("locked_book", rep["counts"])
        self.assertIn("zero_size", rep["counts"])

    def test_liquidity(self):
        bars = D.minutes("2026-12-08 10:00", 5, v=60)
        ok, _ = Q.liquidity_check(bars, D.ns("2026-12-08 10:05"), 5, 50)
        self.assertTrue(ok)
        thin = bars[:2] + [dict(bars[2], volume=10)] + bars[3:]
        self.assertFalse(Q.liquidity_check(thin, D.ns("2026-12-08 10:05"), 5, 50)[0])
        missing = bars[:2] + bars[3:]                     # a minute without a bar is not assumed liquid
        ok, why = Q.liquidity_check(missing, D.ns("2026-12-08 10:05"), 5, 50)
        self.assertFalse(ok)
        self.assertIn("with 0", why)


BARS = "20261208 100100;21000.25;21001.00;20999.75;21000.50;120\n20261208 100200;21000.50;21001.25;21000.00;21001.00;95\n"
TICKS = ("20261208 100000 1000000;21000.25;21000.00;21000.25;2\n"
         "20261208 100030 0000000;21000.50;21000.25;21000.50;3\n"
         "20261208 100205 0000000;21001.00;21000.75;21001.00;1\n")


class NinjaTrader(Tmp):
    def test_minute_bars_with_end_stamps_in_new_york_time(self):
        kind, recs = NT.parse(BARS, "America/New_York", "end")
        self.assertEqual(kind, "bars")
        self.assertEqual(recs[0]["ts_event"], D.ns("2026-12-08 10:00"))      # 10:01 end -> 10:00 start
        self.assertEqual((recs[0]["open"], recs[0]["volume"]), (Decimal("21000.25"), 120))
        _, utc = NT.parse(BARS.replace("100100", "150100").replace("100200", "150200"), "UTC", "end")
        self.assertEqual(utc[0]["ts_event"], recs[0]["ts_event"])           # 15:00 UTC = 10:00 ET in December
        _, ct = NT.parse(BARS.replace("100100", "090100").replace("100200", "090200"), "America/Chicago", "end")
        self.assertEqual(ct[0]["ts_event"], recs[0]["ts_event"])

    def test_nothing_is_assumed(self):
        with self.assertRaises(NT.NinjaError):
            NT.parse(BARS, None, "end")                      # time zone not said
        with self.assertRaises(NT.NinjaError):
            NT.parse(BARS, "UTC")                            # bar stamp not said
        with self.assertRaises(NT.NinjaError):
            NT.parse(BARS + "garbage line\n", "UTC", "end")  # a bad line rejects the file
        with self.assertRaises(NT.NinjaError):
            NT.parse(BARS + TICKS, "UTC", "end")             # mixed
        with self.assertRaises(NT.NinjaError):
            NT.parse("20261208 100100;0;1;1;1;1\n", "UTC", "end")
        with self.assertRaises(NT.NinjaError):
            NT.provenance("x.txt", "", "UTC", "end", "bars")

    def test_ticks_to_bars_and_quotes_never_fill_minutes(self):
        kind, ticks = NT.parse(TICKS, "America/New_York")
        self.assertEqual(kind, "ticks")
        self.assertEqual(ticks[0]["ts_event"] % NS, 100000000)               # 7-digit fraction = 0.1 s
        bars = NT.ticks_to_bars(ticks)
        self.assertEqual(len(bars), 2)                                       # 10:00 and 10:02; 10:01 has no trade
        self.assertEqual((bars[0]["open"], bars[0]["close"], bars[0]["volume"]),
                         (Decimal("21000.25"), Decimal("21000.50"), 5))
        rep = Q.check_quotes(NT.ticks_to_quotes(ticks), "MNQ")
        self.assertEqual(rep["verdict"], "usable")

    def test_contract_from_the_file_name(self):
        self.assertEqual(NT.contract_from_name("MNQ 03-27.Last.txt"), "MNQH27")
        self.assertEqual(NT.contract_from_name("ES 12-26.Last.txt"), "ESZ26")
        self.assertIsNone(NT.contract_from_name("export.txt"))

    def test_cli_import(self):
        src = self.write("MNQ 03-27.Last.txt", BARS.replace("20261208", "20270104"))
        out = os.path.join(self.dir, "bars.json")
        trader = os.path.join(self.dir, "trader")
        code, o, err = run(data, "--root", trader, "import-nt", "--file", src, "--tz", "America/New_York",
                           "--stamp", "end", "--provider", "test connection", "--out", out)
        self.assertEqual(code, 0, o + err)
        doc = jload(out)
        self.assertEqual((doc["symbol"], doc["provenance"]["vendor"]), ("MNQH27", "ninjatrader-export"))
        self.assertFalse(doc["provenance"]["format_verified"])
        bad = self.write("MNQ 03-27.bad.txt", "not a line\n")
        code, _, err = run(data, "--root", trader, "import-nt", "--file", bad, "--tz", "UTC", "--stamp", "end",
                           "--provider", "x")
        self.assertEqual(code, 1)
        self.assertIn("quarantined", err)


if __name__ == "__main__":
    unittest.main()
