"""Phase 2A: the Databento integration (requests, cost query, money guard,
key safety, decoding), the rule-based holiday calendar and the data quality
checks. Nothing here reaches the network: every call goes to a fake
transport, and every record is made up to test the software."""

import datetime
import json
import os
import sys
import unittest
from decimal import Decimal

from _load import ROOT, load
from _phase1 import run

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import databento as DB   # noqa: E402
from tradercore import dataquality as Q  # noqa: E402
from tradercore import holidays as HO    # noqa: E402
from tradercore import session as S      # noqa: E402

data = load("trader-contracts", "data")
TODAY = datetime.date(2026, 12, 22)
FAKE_KEY = "db-TESTKEY-not-a-real-key-000"


class Transport(object):
    def __init__(self, status=200, body=b"12.5"):
        self.calls = []
        self.status, self.body = status, body

    def __call__(self, method, url, fields, headers, timeout):
        self.calls.append((method, url, dict(fields), dict(headers)))
        return self.status, self.body


def ns(et_text):
    """UTC epoch nanoseconds of a New York time."""
    utc = S.eastern_to_utc(datetime.datetime.strptime(et_text, "%Y-%m-%d %H:%M"))
    return int((utc - datetime.datetime(1970, 1, 1)).total_seconds()) * 10 ** 9


def bar(et_text, o="21000.00", h="21001.00", l="20999.00", c="21000.50", v=10, **kw):
    b = {"ts_event": ns(et_text), "instrument_id": 1, "open": Decimal(o), "high": Decimal(h), "low": Decimal(l),
         "close": Decimal(c), "volume": v}
    b.update(kw)
    return b


def minutes(start_et, n, **kw):
    t0 = datetime.datetime.strptime(start_et, "%Y-%m-%d %H:%M")
    return [bar((t0 + datetime.timedelta(minutes=k)).strftime("%Y-%m-%d %H:%M"), **kw) for k in range(n)]


class Requests(unittest.TestCase):
    def test_fields_match_the_official_client(self):
        r = DB.request("ohlcv-1m", "2026-06-22", "2026-12-22")
        self.assertEqual(r, {"dataset": "GLBX.MDP3", "start": "2026-06-22", "end": "2026-12-22",
                             "symbols": "MNQ.FUT,MES.FUT,NQ.FUT,ES.FUT", "schema": "ohlcv-1m",
                             "stype_in": "parent", "stype_out": "instrument_id"})
        self.assertEqual(DB.request("mbo", "2026-01-01", "2026-01-02", ["MNQ"], "continuous")["symbols"], "MNQ.v.0")

    def test_every_requested_kind_of_data_has_a_schema(self):
        for want in ("bars_1m", "trades", "bid_ask", "depth_10", "mbo"):
            self.assertIn(DB.SCHEMA_OF[want], DB.KNOWN_SCHEMAS)
        self.assertEqual((DB.SCHEMA_OF["bars_1m"], DB.SCHEMA_OF["bid_ask"], DB.SCHEMA_OF["depth_10"]),
                         ("ohlcv-1m", "mbp-1", "mbp-10"))

    def test_bad_requests_are_refused(self):
        for args in (("ohlcv-5m", "2026-01-01", "2026-02-01"), ("ohlcv-1m", "2026-02-01", "2026-01-01")):
            with self.assertRaises(DB.DatabentoError):
                DB.request(*args)
        with self.assertRaises(DB.DatabentoError):
            DB.request("ohlcv-1m", "2026-01-01", "2026-02-01", ["CL"])
        with self.assertRaises(DB.DatabentoError):
            DB.request("ohlcv-1m", "2026-01-01", "2026-02-01", dataset="XNAS.ITCH")

    def test_budget_plan_for_6_12_24_60_months(self):
        plan = DB.budget_plan(TODAY)
        starts = dict((p["months"], p["request"]["start"]) for p in plan)
        self.assertEqual(starts, {6: "2026-06-22", 12: "2025-12-22", 24: "2024-12-22", 60: "2021-12-22"})
        self.assertTrue(all(p["cost_usd"] is None and p["status"].startswith("pending") for p in plan))
        self.assertTrue(all(p["request"]["end"] == "2026-12-22" for p in plan))
        table = DB.budget_table(plan)
        self.assertEqual(sorted(table), [6, 12, 24, 60])
        self.assertIsNone(table[60]["total"])

    def test_months_back_clamps(self):
        self.assertEqual(DB.months_back(datetime.date(2026, 8, 31), 6), datetime.date(2026, 2, 28))


class CostQuery(unittest.TestCase):
    def test_get_cost_is_a_basic_auth_post(self):
        t = Transport(body=b"12.345")
        c = DB.Client(key=FAKE_KEY, transport=t)
        cost = c.get_cost(DB.request("ohlcv-1m", "2026-06-22", "2026-12-22"))
        self.assertEqual(cost, Decimal("12.345"))
        method, url, fields, headers = t.calls[0]
        self.assertEqual((method, url), ("POST", "https://hist.databento.com/v0/metadata.get_cost"))
        self.assertEqual(fields["schema"], "ohlcv-1m")
        import base64
        self.assertEqual(headers["Authorization"], "Basic " + base64.b64encode((FAKE_KEY + ":").encode()).decode())

    def test_quote_plan_fills_every_cost(self):
        c = DB.Client(key=FAKE_KEY, transport=Transport(body=b"1.5"))
        plan = c.quote_plan(DB.budget_plan(TODAY, months=(6,), schemas=("ohlcv-1m", "trades")))
        self.assertEqual(DB.budget_table(plan)[6]["total"], "3.0")

    def test_no_key_is_refused_and_the_proxy_can_add_it(self):
        with self.assertRaises(DB.Refused):
            DB.Client(environ={})
        t = Transport()
        DB.Client(environ={}, transport=t, auth_via_proxy=True).get_cost(DB.request("ohlcv-1m", "2026-01-01",
                                                                                       "2026-01-02"))
        self.assertNotIn("Authorization", t.calls[0][3])

    def test_the_key_never_shows(self):
        t = Transport(status=401, body=("bad key %s" % FAKE_KEY).encode())
        c = DB.Client(key=FAKE_KEY, transport=t)
        self.assertNotIn(FAKE_KEY, repr(c))
        with self.assertRaises(DB.DatabentoError) as e:
            c.get_cost(DB.request("ohlcv-1m", "2026-01-01", "2026-01-02"))
        self.assertNotIn(FAKE_KEY, str(e.exception))
        self.assertIn("***", str(e.exception))

    def test_dataset_condition_is_a_get(self):
        t = Transport(body=json.dumps([{"date": "2026-12-18", "condition": "available"}]).encode())
        rows = DB.Client(key=FAKE_KEY, transport=t).get_dataset_condition("2026-12-18", "2026-12-18")
        self.assertEqual(rows[0]["condition"], "available")
        self.assertEqual(t.calls[0][0], "GET")
        self.assertTrue(t.calls[0][1].endswith("/v0/metadata.get_dataset_condition"))


class MoneyGuard(unittest.TestCase):
    def test_the_shipped_budget_refuses_every_download(self):
        g = DB.DownloadGuard()
        self.assertEqual(g.cfg["authorized_budget_usd"], "0")
        for cost in (None, "0", "0.01", "100"):
            with self.assertRaises(DB.Refused):
                g.check(cost)

    def test_get_range_never_reaches_the_transport_on_budget_0(self):
        t = Transport()
        with self.assertRaises(DB.Refused):
            DB.Client(key=FAKE_KEY, transport=t).get_range(DB.request("ohlcv-1m", "2026-01-01", "2026-01-02"),
                                                           DB.DownloadGuard(), "0.10")
        self.assertEqual(t.calls, [])

    def test_every_condition_is_needed(self):
        on = {"authorized_budget_usd": "10", "downloads_enabled": True, "spent_usd": "4"}
        self.assertEqual(DB.DownloadGuard(on).check("6"), Decimal("6"))
        for cfg, cost in ((dict(on, downloads_enabled=False), "1"), (on, None), (on, "6.01"), (on, "-1"),
                          (dict(on, downloads_enabled="true"), "1")):
            with self.assertRaises(DB.Refused):
                DB.DownloadGuard(cfg).check(cost)

    def test_a_key_in_the_config_is_refused(self):
        with self.assertRaises(DB.Refused):
            DB.DownloadGuard({"api_key": "x"})

    def test_cli(self):
        code, out, _ = run(data, "plan", "--today", "2026-12-22")
        self.assertEqual(code, 0)
        self.assertIn("Nothing was sent", out)
        self.assertIn("pending", out)
        code, _, err = run(data, "--root", "/nonexistent-root", "download", "--quoted-cost", "1")
        self.assertEqual(code, 1)
        self.assertIn("refused before anything was sent", err)
        old = os.environ.pop(DB.KEY_ENV, None)
        try:
            code, _, err = run(data, "estimate", "--months", "6")
        finally:
            if old is not None:
                os.environ[DB.KEY_ENV] = old
        self.assertEqual(code, 1)
        self.assertIn("no Databento key", err)


class Decoding(unittest.TestCase):
    def test_fixed_point_prices_are_exact(self):
        text = ("ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume,symbol\n"
                "1765890000000000000,33,1,42,21000250000000,21001000000000,20999750000000,21000500000000,7,MNQH7\n")
        r = DB.parse_csv(text)[0]
        self.assertEqual((r["open"], r["low"], r["volume"], r["symbol"]),
                         (Decimal("21000.25"), Decimal("20999.75"), 7, "MNQH7"))
        self.assertIsNone(DB.price(str(DB.UNDEF_PRICE)))
        self.assertEqual(DB.price("21000.25"), Decimal("21000.25"))

    def test_provenance_is_historical_with_a_source(self):
        p = DB.provenance(DB.request("ohlcv-1m", "2026-01-01", "2026-01-02"), "1.20", "2026-12-22T10:00:00Z")
        self.assertEqual((p["kind"], p["vendor"], p["cost_usd"]), ("historical", "databento", "1.20"))
        self.assertIn("GLBX.MDP3 ohlcv-1m", p["source"])


class Holidays(unittest.TestCase):
    def test_rules_match_the_hand_table(self):
        for y in (2026, 2027):
            self.assertEqual(sorted(HO.nyse_holidays(y)), sorted(k for k in S.NYSE_HOLIDAYS if k.startswith(str(y))))
            self.assertEqual(sorted(HO.nyse_early_closes(y)),
                             sorted(k for k in S.NYSE_EARLY_CLOSE if k.startswith(str(y))))

    def test_older_years(self):
        h22 = HO.nyse_holidays(2022)
        self.assertNotIn("2021-12-31", h22)              # New Year on a Saturday is not observed
        self.assertIn("2022-06-20", h22)                 # Juneteenth observed
        self.assertNotIn("Juneteenth National Independence Day", HO.nyse_holidays(2021).values())
        self.assertIn("2025-01-09", HO.nyse_holidays(2025))
        self.assertEqual(HO.easter(2024), datetime.date(2024, 3, 31))
        self.assertIn("2025-07-03", HO.nyse_early_closes(2025))


class Quality(unittest.TestCase):
    def test_a_clean_hour_is_usable(self):
        rep = Q.check_bars(minutes("2026-12-08 10:00", 60), root="MNQ")
        self.assertEqual(rep["verdict"], "usable")
        self.assertEqual(rep["gaps"], [])

    def test_duplicates(self):
        b = minutes("2026-12-08 10:00", 3)
        rep = Q.check_bars(b + [dict(b[1])], root="MNQ")
        self.assertEqual(rep["counts"].get("duplicate"), 1)
        self.assertEqual(rep["verdict"], "usable_with_warnings")
        rep = Q.check_bars(b + [dict(b[1], close=Decimal("21000.75"))], root="MNQ")
        self.assertEqual(rep["verdict"], "rejected")
        self.assertIn("conflicting_duplicate", rep["counts"])

    def test_order_minute_and_impossible_bars(self):
        b = minutes("2026-12-08 10:00", 3)
        self.assertIn("out_of_order", Q.check_bars([b[2], b[0], b[1]])["counts"])
        odd = dict(b[0], ts_event=b[0]["ts_event"] + 10 ** 9)
        self.assertIn("not_on_minute", Q.check_bars([odd])["counts"])
        bad = dict(b[0], high=Decimal("20999.50"))
        self.assertIn("impossible_bar", Q.check_bars([bad])["counts"])
        off = dict(b[0], close=Decimal("21000.10"))
        self.assertIn("off_tick", Q.check_bars([off], root="MNQ")["counts"])

    def test_hours(self):
        rep = Q.check_bars([bar("2026-12-08 17:30")])
        self.assertIn("outside_hours", rep["counts"])            # daily halt
        rep = Q.check_bars([bar("2026-12-12 12:00")])
        self.assertIn("outside_hours", rep["counts"])            # Saturday
        rep = Q.check_bars(minutes("2026-12-24 10:00", 5))
        self.assertIn("early_close", rep["counts"])              # flagged, not an error
        self.assertEqual(rep["verdict"], "usable")

    def test_delayed_and_stale(self):
        b = bar("2026-12-08 10:00")
        b["ts_recv"] = b["ts_event"] + 60 * 10 ** 9 + 30 * 10 ** 9
        rep = Q.check_bars([b])
        self.assertIn("delayed", rep["counts"])
        rep = Q.check_bars([bar("2026-12-08 10:00")], now_ns=ns("2026-12-08 10:10"), stale_after_ns=120 * 10 ** 9)
        self.assertIn("stale", rep["counts"])

    def _gap(self, evidence, start="2026-12-08 10:00"):
        b = minutes(start, 10)
        del b[3:7]                                               # 4 missing minutes
        rep = Q.check_bars(b, evidence=evidence)
        self.assertEqual(len(rep["gaps"]), 1)
        self.assertEqual(rep["gaps"][0]["minutes"], 4)
        return rep

    def test_quiet_market_is_proven_by_quotes(self):
        quoted = set([Q._min_key(ns("2026-12-08 10:04"))])
        rep = self._gap({"quote_minutes": quoted})
        self.assertEqual(rep["gaps"][0]["class"], "no_trades")
        self.assertEqual(rep["verdict"], "usable")

    def test_vendor_condition_is_a_feed_failure(self):
        rep = self._gap({"condition": {"2026-12-08": "degraded"}})
        self.assertEqual(rep["gaps"][0]["class"], "feed_failure")
        self.assertEqual(rep["verdict"], "rejected")

    def test_everyone_silent_in_rth_is_suspected(self):
        rep = self._gap({"peer_minutes": set()})
        self.assertEqual(rep["gaps"][0]["class"], "feed_failure_suspected")
        self.assertFalse(rep["evidence"])

    def test_others_trading_without_quotes_is_unexplained(self):
        peers = set([Q._min_key(ns("2026-12-08 10:05"))])
        rep = self._gap({"peer_minutes": peers})
        self.assertEqual(rep["gaps"][0]["class"], "unexplained")
        self.assertEqual(rep["verdict"], "usable_with_warnings")
        self.assertEqual(self._gap(None)["gaps"][0]["class"], "unexplained")

    def test_halt_and_holiday(self):
        h = [(ns("2026-12-08 10:03"), ns("2026-12-08 10:07"))]
        self.assertEqual(self._gap({"halts": h})["gaps"][0]["class"], "trading_halt")
        self.assertEqual(self._gap(None, "2026-12-24 10:00")["gaps"][0]["class"], "holiday_unverified")

    def test_closed_hours_are_not_gaps(self):
        b = [bar("2026-12-08 16:59"), bar("2026-12-08 18:00")]
        self.assertEqual(Q.check_bars(b)["gaps"], [])
        fri, sun = bar("2026-12-11 16:59"), bar("2026-12-13 18:00")
        self.assertEqual(Q.check_bars([fri, sun])["gaps"], [])

    def test_sequence(self):
        recs = [{"sequence": 1, "channel_id": 1, "ts_recv": 1}, {"sequence": 5, "channel_id": 1, "ts_recv": 2},
                {"sequence": 4, "channel_id": 1, "ts_recv": 3}]
        rep, gaps = Q.check_sequence(recs)
        self.assertIn("sequence_backwards", rep["counts"])
        self.assertEqual(gaps, [])                               # holes need the complete channel
        rep, gaps = Q.check_sequence(recs[:2], complete_channel=True)
        self.assertEqual(gaps, [(1, 2)])
        self.assertEqual(Q.classify_gap(0, 3, "rth", datetime.date(2026, 12, 8), {"sequence_gaps": gaps})[0],
                         "feed_failure")

    def test_expiry_and_roll(self):
        self.assertEqual(Q.contract_year("7", datetime.date(2026, 12, 8)), 2027)
        self.assertEqual(Q.contract_year("2", datetime.date(2023, 1, 3)), 2022)
        late = bar("2026-12-21 10:00", symbol="MNQZ6")           # MNQZ26 expired on Friday 2026-12-18
        self.assertIn("after_expiry", Q.check_bars([late])["counts"])
        series = [bar("2026-12-09 10:00", raw_symbol="MNQZ6", c="21000.00"),
                  bar("2026-12-10 10:00", raw_symbol="MNQH7", o="21150.00", h="21151.00", l="21149.00",
                      c="21150.00")]
        rep = Q.check_bars(series, continuous=True, window=(series[0]["ts_event"], series[0]["ts_event"]))
        roll = [w for w in rep["warnings"] if w["code"] == "roll"][0]["message"]
        self.assertIn("MNQZ6 -> MNQH7", roll)
        self.assertIn("price jump 150.00", roll)


if __name__ == "__main__":
    unittest.main()
