"""Phase 1.1: data adapters (parse only, no network), volume vs order flow,
correlations from verifiable history only, and funding-firm profiles with
nothing invented. Every answer below is a SMALL HAND-WRITTEN SAMPLE in the
providers' documented shape, not market data."""

import copy
import json
import os
import sys
import unittest
from decimal import Decimal

from _load import ROOT

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import feeds as FD  # noqa: E402
from tradercore import portfolio as P  # noqa: E402
from tradercore import profiles as PF  # noqa: E402
from tradercore import risk as R  # noqa: E402

T0 = 1796740200          # 2026-12-08 14:30 UTC


class Databento(unittest.TestCase):
    def line(self, k, o, h, l, c, v=10, pretty=False):
        px = (lambda x: x) if pretty else (lambda x: str(int(Decimal(x) * 1000000000)))
        return json.dumps({"hd": {"ts_event": str((T0 + 60 * k) * 1000000000), "rtype": 33},
                           "open": px(o), "high": px(h), "low": px(l), "close": px(c), "volume": str(v)})

    def test_fixed_point_prices(self):
        text = "\n".join([self.line(0, "21000.25", "21001.00", "20999.75", "21000.50"),
                          self.line(1, "21000.50", "21002.00", "21000.25", "21001.75")])
        ds = FD.databento_parse(text, "MNQZ6")
        self.assertEqual(ds["bars"][0], {"t": T0, "o": "21000.250000000", "h": "21001.000000000",
                                         "l": "20999.750000000", "c": "21000.500000000", "v": 10})
        self.assertEqual(ds["provenance"]["kind"], "historical")
        self.assertEqual(FD.volume_kind(ds), FD.VOLUME_EXCHANGE)
        self.assertFalse(ds["provenance"]["notes"]["adapter_verified"])

    def test_pretty_prices(self):
        ds = FD.databento_parse(self.line(0, "6000.25", "6001", "6000", "6000.5", pretty=True), "MESZ6", pretty_px=True)
        self.assertEqual(ds["bars"][0]["c"], "6000.5")

    def test_damaged_answer_is_refused(self):
        with self.assertRaises(FD.FeedError):
            FD.databento_parse("{not json", "MNQZ6")
        with self.assertRaises(FD.FeedError):
            FD.databento_parse(json.dumps({"open": "1"}), "MNQZ6")

    def test_request_carries_no_key(self):
        req = FD.databento_request("MNQ.c.0", T0, T0 + 3600, stype_in="continuous")
        self.assertEqual(req["query"]["dataset"], "GLBX.MDP3")
        self.assertIn("<from env DATABENTO_API_KEY>", req["auth"])
        self.assertFalse(req["verified"])


class Alpaca(unittest.TestCase):
    ANSWER = {"bars": [{"t": "2026-12-08T14:30:00Z", "o": 250.1, "h": 250.5, "l": 249.9, "c": 250.3, "v": 1200,
                        "n": 30, "vw": 250.2}], "symbol": "AAPL", "next_page_token": None}

    def test_iex_volume_is_partial(self):
        ds = FD.alpaca_parse(self.ANSWER, "aapl", "iex")
        self.assertEqual(ds["bars"][0]["t"], T0)
        self.assertEqual(FD.volume_kind(ds), FD.VOLUME_PARTIAL)
        self.assertFalse(FD.volume_is_comparable(ds))

    def test_sip_volume_is_consolidated(self):
        ds = FD.alpaca_parse(json.dumps(self.ANSWER), "AAPL", "sip")
        self.assertTrue(FD.volume_is_comparable(ds))

    def test_feed_must_be_named(self):
        with self.assertRaises(FD.FeedError):
            FD.alpaca_parse(self.ANSWER, "AAPL", None)

    def test_headers_are_placeholders(self):
        req = FD.alpaca_request("aapl", T0, T0 + 60)
        self.assertEqual(req["url"], "https://data.alpaca.markets/v2/stocks/AAPL/bars")
        self.assertTrue(all(v.startswith("<from env") for v in req["headers"].values()))

    def test_no_network_in_the_adapter(self):
        self.assertFalse(hasattr(FD, "fetch"))


class Yahoo(unittest.TestCase):
    def test_delay_is_unknown_not_zero(self):
        lab = FD.yahoo_label("MNQ=F", "future")
        self.assertEqual((lab["kind"], lab["delay_seconds"], lab["volume"]), ("delayed", None, FD.VOLUME_ESTIMATE))
        self.assertTrue(lab["complementary"])


class OrderFlow(unittest.TestCase):
    def test_bars_are_not_order_flow(self):
        with self.assertRaises(FD.FeedError):
            FD.order_flow([{"o": "1", "h": "2", "l": "1", "c": "2", "v": 10}])
        est = FD.bar_pressure_estimate([{"o": "1", "c": "2", "v": 10}, {"o": "2", "c": "1", "v": 4}])
        self.assertEqual((est["kind"], est["not_order_flow"], est["difference"]), ("estimate_from_bars", True, 6))

    def test_aggressor_side_trades(self):
        of = FD.order_flow([{"t": 1, "price": "1", "size": 5, "side": "B"},
                            {"t": 2, "price": "1", "size": 2, "side": "A"}])
        self.assertEqual((of["kind"], of["delta"]), ("order_flow", 3))
        with self.assertRaises(FD.FeedError):
            FD.order_flow([{"t": 1, "price": "1", "size": 5, "side": "N"}])


class Correlation(unittest.TestCase):
    def series(self, group, kind="historical", n=70, step="1", source="saved test series"):
        closes, x = [], Decimal("100")
        for k in range(n):
            x += Decimal(step) if k % 3 else -Decimal(step) / 2
            closes.append([T0 + 86400 * k, str(x)])
        return {"group": group, "kind": kind, "source": source, "closes": closes}

    def test_no_invented_values_left(self):
        self.assertEqual(P.CORRELATION, {})
        self.assertIsNone(P.rho("NDX", "SPX"))

    def test_estimate_with_provenance(self):
        m = P.correlation_from_history(self.series("NDX"), self.series("SPX", step="2"))
        e = m[("NDX", "SPX")]
        self.assertEqual(e["kind"], "estimated")
        self.assertEqual(e["n"], 69)
        self.assertIn("saved test series", e["source"])
        self.assertGreater(Decimal(e["rho"]), Decimal("0.9"))

    def test_synthetic_or_unsourced_is_refused(self):
        with self.assertRaises(P.PortfolioError):
            P.correlation_from_history(self.series("NDX", kind="synthetic"), self.series("SPX"))
        with self.assertRaises(P.PortfolioError):
            P.correlation_from_history(self.series("NDX", source=None), self.series("SPX"))

    def test_too_few_points_is_refused(self):
        with self.assertRaises(P.PortfolioError):
            P.correlation_from_history(self.series("NDX", n=20), self.series("SPX", n=20))

    def test_unknown_pair_gets_no_offset(self):
        long_nq = {"account": "sim-1", "group": "NDX", "side": "buy", "qty": 1, "entry": "100", "stop": "90",
                   "point_value": "1", "micros": 1}
        short_es = dict(long_nq, account="sim-2", group="SPX", side="sell", entry="100", stop="110")
        rep = P.exposure([long_nq, short_es])
        self.assertEqual(rep["correlated_risk"], rep["combined_risk"])


class Profiles(unittest.TestCase):
    def setUp(self):
        self.t = PF.template()

    def test_template_invents_nothing(self):
        self.assertIsNone(self.t["firm"])
        self.assertFalse(self.t["verified"])
        self.assertEqual(self.t["sources"], [])
        unknown = PF.validate(self.t)["unknown"]
        for name in ("account_size_usd", "drawdown.type", "drawdown.amount_usd", "consistency.max_day_share_pct",
                     "news.restricted", "automation.allowed", "payouts.min_trading_days"):
            self.assertIn(name, unknown)

    def test_unknown_profile_cannot_size(self):
        with self.assertRaises(PF.ProfileError) as cm:
            PF.to_rules(self.t, "sim-x")
        self.assertIn("drawdown.type", str(cm.exception))

    def filled(self):
        p = copy.deepcopy(self.t)
        p.update(firm="Example firm (test only)", account_size_usd="50000")
        p["drawdown"].update(type="trailing_intraday", amount_usd="2000")
        p["max_contracts"].update(MNQ=5)
        return p

    def test_filled_profile_sizes_but_says_unverified(self):
        r = PF.to_rules(self.filled(), "sim-x")
        self.assertFalse(r["profile_verified"])
        self.assertIn("UNVERIFIED", r["label"])
        d = R.size(r, R.new_state(r), "MNQZ26", "buy", "21000.00", "20990.00")
        self.assertLessEqual(d["qty"], 5)
        self.assertEqual(r["max_contracts"]["NQ"], 0)                 # unknown -> not tradable

    def test_verified_needs_sources(self):
        p = self.filled()
        p["verified"] = True
        with self.assertRaises(PF.ProfileError):
            PF.validate(p)

    def test_consistency_rule(self):
        p = self.filled()
        self.assertIsNone(PF.consistency(p, ["100", "50"])["met"])      # unknown: not assumed met
        p["consistency"].update(max_day_share_pct="40", applies_to="payout")
        c = PF.consistency(p, ["300", "100", "100"])                     # 300 / 500 = 60 %
        self.assertEqual((c["share_pct"], c["met"]), ("60.00", False))

    def test_news_unknown_is_restricted(self):
        ev = [{"at": T0, "name": "CPI (listed by the user)"}]
        self.assertIn("conservative", PF.news_block(self.t, T0 - 600, ev))
        p = copy.deepcopy(self.t)
        p["news"].update(restricted=False)
        self.assertIsNone(PF.news_block(p, T0, ev))

    def test_automation_unknown_is_not_allowed(self):
        ok, why = PF.automation_allowed(self.t)
        self.assertFalse(ok)
        self.assertIn("unknown", why)

    def test_payout_eligibility(self):
        p = self.filled()
        e = PF.payout_eligibility(p, {"balance": "51000"}, ["500", "500"])
        self.assertFalse(e["eligible"])
        self.assertIn("payouts.min_trading_days".split(".")[1], e["unknown"])
        p["payouts"].update(min_trading_days=5, min_balance_above_start_usd="500")
        p["consistency"].update(max_day_share_pct="50", applies_to="payout")
        e = PF.payout_eligibility(p, {"balance": "51000"}, ["200"] * 5)
        self.assertTrue(e["eligible"], e)


if __name__ == "__main__":
    unittest.main()
