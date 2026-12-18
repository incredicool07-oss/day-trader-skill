"""Phase 1: the shared modules that join the 11 tools to futures and the three
simulated accounts (instrument, validate, exits, portfolio, gate, propctx,
futcheck). Every price series here is synthetic, built for the test."""

import datetime
import os
import sys
import unittest
from decimal import Decimal

from _load import ROOT
import _phase1 as H

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import contracts as C  # noqa: E402
from tradercore import exits as X  # noqa: E402
from tradercore import futcheck as FC  # noqa: E402
from tradercore import gate as G  # noqa: E402
from tradercore import instrument as TI  # noqa: E402
from tradercore import portfolio as P  # noqa: E402
from tradercore import propctx as PC  # noqa: E402
from tradercore import validate as V  # noqa: E402


class Instrument(unittest.TestCase):
    def test_front_contract_data_symbol_and_group(self):
        i = TI.resolve("MNQ", "future", H.DAY)
        self.assertEqual((i.symbol, i.root, i.data_symbol, i.group, i.unit), ("MNQZ26", "MNQ", "MNQ=F", "NDX", "contracts"))
        self.assertEqual(TI.resolve("mes", "future", H.DAY).group, "SPX")

    def test_roll_moves_the_front_contract(self):
        self.assertEqual(TI.resolve("MNQ", "future", datetime.date(2026, 12, 9)).symbol, "MNQZ26")
        self.assertEqual(TI.resolve("MNQ", "future", datetime.date(2026, 12, 10)).symbol, "MNQH27")

    def test_micro_equivalents(self):
        self.assertEqual(TI.resolve("MES", "future", H.DAY).micro_equivalent(3), 3)
        self.assertEqual(TI.resolve("ES", "future", H.DAY).micro_equivalent(2), 20)

    def test_asset_is_explicit_es_is_also_a_stock(self):
        self.assertEqual(TI.resolve("ES", "stock").group, "STOCK:ES")
        self.assertEqual(TI.resolve("ES", "future", H.DAY).group, "SPX")
        with self.assertRaises(TI.InstrumentError):
            TI.resolve("MNQ", "crypto", H.DAY)
        with self.assertRaises(TI.InstrumentError):
            TI.resolve("MNQ", "future")          # a root needs a date


class Validate(unittest.TestCase):
    def check(self, b, now=None, tick="0.25"):
        return V.check_bars(b, 300, now, tick)

    def test_clean_bars_pass(self):
        r = self.check(H.bars([1, -1, 0.5, 2, -0.25, 1, 1, 0.5]))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["stats"]["bars"], 8)

    def test_empty_is_an_error(self):
        self.assertFalse(self.check([])["ok"])

    def test_high_below_low_is_an_error(self):
        b = H.bars([1, 1, 1])
        b[1]["h"], b[1]["l"] = b[1]["l"], b[1]["h"]
        r = self.check(b)
        self.assertFalse(r["ok"])
        self.assertTrue(any(e.startswith("ohlc") for e in r["errors"]), r["errors"])

    def test_out_of_order_and_duplicate_times(self):
        b = H.bars([1, 1, 1])
        b[2]["t"] = b[1]["t"]
        self.assertTrue(any(e.startswith("order") for e in self.check(b)["errors"]))

    def test_timestamp_in_the_future(self):
        b = H.bars([1, 1, 1])
        r = self.check(b, now=b[0]["t"] + 300)
        self.assertTrue(any(e.startswith("future") for e in r["errors"]), r["errors"])

    def test_off_tick_price(self):
        b = H.bars([1, 1, 1])
        b[1]["c"] = "21001.10"
        self.assertTrue(any(e.startswith("tick") for e in self.check(b)["errors"]))

    def test_spike_is_refused_and_gap_is_a_warning(self):
        b = H.bars([1, -1, 1, -1, 1, -1, 1, -1, 1, -1])
        b[9]["h"] = str(Decimal(b[9]["h"]) + 400)
        r = self.check(b)
        self.assertTrue(any(e.startswith("spike") for e in r["errors"]), r)
        g = H.bars([1, 1, 1, 1])
        del g[2]
        r = self.check(g)
        self.assertTrue(r["ok"])
        self.assertTrue(any(w.startswith("gap") for w in r["warnings"]))

    def test_negative_volume_and_bad_price(self):
        b = H.bars([1, 1])
        b[0]["v"] = -5
        self.assertTrue(any(e.startswith("volume") for e in self.check(b)["errors"]))
        b = H.bars([1, 1])
        b[0]["c"] = "abc"
        self.assertFalse(self.check(b)["ok"])


class Exits(unittest.TestCase):
    def setUp(self):
        self.mnq = TI.resolve("MNQ", "future", H.DAY)

    def test_long_or_mid_two_r_with_costs(self):
        p = X.plan(self.mnq, "buy", "21000.00", "or-mid", "2R", or_high="21002.00", or_low="20990.00",
                   costs={"commission_round_turn": "1.00", "slippage_ticks": 2})
        self.assertEqual((p["stop"], p["target"]), ("20996.00", "21008.00"))
        self.assertEqual((p["risk_ticks"], p["reward_ticks"]), (16, 32))
        self.assertEqual(p["per_unit"], {"gross_risk": "8.00", "gross_reward": "16.00", "costs": "2.00",
                                         "net_risk": "10.00", "net_reward": "14.00"})
        self.assertEqual((p["reward_risk_gross"], p["reward_risk_net"]), ("2.00", "1.40"))

    def test_short_or_opposite_puts_the_stop_above(self):
        p = X.plan(self.mnq, "sell", "20988.00", "or-opposite", "1R", or_high="21002.00", or_low="20990.00")
        self.assertEqual(p["stop"], "21002.00")
        self.assertEqual(p["target"], "20974.00")

    def test_stop_rounding_never_understates_risk(self):
        # the midpoint 20996.125 is off the grid: a long's stop goes down, a short's up
        long_ = X.plan(self.mnq, "buy", "21000.00", "or-mid", or_high="21002.25", or_low="20990.00")
        self.assertEqual(long_["stop"], "20996.00")
        short = X.plan(self.mnq, "sell", "20980.00", "or-mid", or_high="21002.25", or_low="20990.00")
        self.assertEqual(short["stop"], "20996.25")

    def test_refusals(self):
        with self.assertRaises(X.ExitError):
            X.plan(self.mnq, "buy", "21000.00", "price:21001.00")       # stop above a long entry
        with self.assertRaises(X.ExitError):
            X.plan(self.mnq, "sell", "21000.00", "price:20999.00")      # stop below a short entry
        with self.assertRaises((X.ExitError, C.ContractError)):
            X.plan(self.mnq, "buy", "21000.10", "ticks:8")               # entry off the tick grid
        with self.assertRaises(X.ExitError):
            X.plan(self.mnq, "buy", "21000.00", "pct:1")


def pos(account="sim-1", group="NDX", side="buy", qty=2, entry="21000", stop="20996", pv="2", micros=None):
    return {"account": account, "group": group, "side": side, "qty": qty, "entry": entry, "stop": stop,
            "point_value": pv, "micros": qty if micros is None else micros, "costs_per_unit": "0"}


class Portfolio(unittest.TestCase):
    def test_risk_and_combined(self):
        ps = [pos(), pos("sim-2", qty=3)]
        self.assertEqual(P.position_risk(ps[0]), Decimal("16"))
        rep = P.exposure(ps)
        self.assertEqual(rep["combined_risk"], "40.00")
        self.assertEqual(rep["correlated_risk"], "40.00")       # same group, same side: one bet
        self.assertEqual(rep["groups"]["NDX"]["net_micros"], 5)

    def test_opposite_sides_offset_only_in_the_correlated_measure(self):
        ps = [pos(), pos("sim-2", group="SPX", side="sell", entry="6000", stop="6001.6", pv="5")]
        rep = P.exposure(ps)
        self.assertEqual(rep["combined_risk"], "32.00")
        # Phase 1.1: the assumed NDX/SPX 0.90 was an invented number and is gone. Without an
        # estimate from historical data the pair is one bet: no offset, correlated = combined.
        self.assertEqual(rep["correlated_risk"], "32.00")
        self.assertEqual(rep["correlations_used"], {"NDX|SPX": "unknown: no offset"})
        self.assertIn("none estimated", rep["correlation_source"])
        est = {("NDX", "SPX"): {"rho": "0.90", "source": "test series"}}
        rep = P.exposure(ps, est)
        self.assertLess(Decimal(rep["correlated_risk"]), Decimal("32"))       # an estimate may offset

    def test_limits(self):
        ps = [pos(qty=13), pos("sim-2", qty=13), pos("sim-3", qty=13)]      # 39 x $8 = $312
        _, v = P.check_limits(ps, {"max_combined_risk_usd": "300", "max_group_gross_micros": 30,
                                   "max_open_positions": 2, "max_accounts_same_group": 2})
        self.assertEqual(len(v), 4, v)

    def test_stress_gap_through_the_stop_breaches_stops_hold_do_not(self):
        r = H.Root()
        try:
            ctx = r.ctx()
            accounts = {a: {"rules": ctx["rules"][a], "state": ctx["states"][a]} for a in ctx["rules"]}
            ps = [pos("sim-1", qty=10), pos("sim-2", qty=10)]
            hold = P.stress(ps, accounts, {"name": "hold", "adverse": "0.03", "stops_hold": True})
            self.assertEqual(hold["breached"], [])
            self.assertEqual(hold["accounts"]["sim-1"]["pnl"], "-80.00")
            gap = P.stress(ps, accounts, {"name": "gap", "adverse": "0.03", "stops_hold": False})
            self.assertEqual(gap["breached"], ["sim-1", "sim-2"])
            self.assertEqual(gap["accounts"]["sim-3"]["pnl"], "0")
        finally:
            r.close()

    def test_estimate_correlation(self):
        self.assertEqual(P.estimate_correlation(["1", "2", "3", "4"], ["2", "4", "6", "8"]), Decimal("1.00"))
        self.assertEqual(P.estimate_correlation(["1", "2", "3", "4"], ["8", "6", "4", "2"]), Decimal("-1.00"))
        self.assertIsNone(P.estimate_correlation(["1", "1", "1"], ["1", "2", "3"]))
        with self.assertRaises(P.PortfolioError):
            P.estimate_correlation(["1", "2"], ["1", "2"])


GOOD = dict(session={"tradable": True, "segment": "rth", "reason": "regular trading hours"},
            entry_window=(True, None), data_report={"ok": True, "errors": [], "stats": {"bars": 8}},
            data_kind="delayed", data_age_seconds=30,
            plan={"side": "buy", "entry": "21000", "stop": "20996", "target": "21008", "reward_risk_net": "1.40"},
            sizing={"verdict": "OK", "qty": 2, "reasons": [], "bound_by": "budget"}, guards=[], trades_today=0,
            max_trades_per_day=3, portfolio_violations=[], duplicate=False)


class Gate(unittest.TestCase):
    def ev(self, mode="paper-live", **kw):
        args = dict(GOOD)
        args.update(kw)
        return G.evaluate(mode, **args)

    def test_go_when_every_criterion_passes(self):
        r = self.ev()
        self.assertEqual(r["decision"], "GO", r["failed"])
        self.assertEqual(len(r["criteria"]), len(G.CRITERIA))

    def test_synthetic_is_no_go_in_every_mode(self):
        for mode in G.MODES:
            r = self.ev(mode, data_kind="synthetic")
            self.assertEqual(r["decision"], "NO-GO")
            self.assertIn("data_provenance", r["failed"])

    def test_historical_only_in_replay_and_freshness_in_paper_live(self):
        self.assertEqual(self.ev("replay", data_kind="historical", data_age_seconds=None)["decision"], "GO")
        self.assertIn("data_provenance", self.ev("paper-live", data_kind="historical")["failed"])
        self.assertIn("data_fresh", self.ev(data_age_seconds=121)["failed"])
        self.assertIn("data_fresh", self.ev(data_age_seconds=None)["failed"])

    def test_every_missing_input_is_a_failure(self):
        r = G.evaluate("replay")
        self.assertEqual(r["decision"], "NO-GO")
        self.assertEqual(set(r["failed"]), set(G.CRITERIA) - {"data_fresh", "account_guards"})

    def test_each_criterion_can_stop_it(self):
        cases = {"session": dict(session={"tradable": False, "segment": "halt", "reason": "halt"}),
                 "entry_window": dict(entry_window=(False, "too late")),
                 "data_valid": dict(data_report={"ok": False, "errors": ["spike"], "stats": {}}),
                 "reward_risk": dict(plan=dict(GOOD["plan"], reward_risk_net="0.90")),
                 "size": dict(sizing={"verdict": "BLOCK", "qty": 0, "reasons": ["too far"]}),
                 "account_guards": dict(guards=["kill switch on"]),
                 "trades_today": dict(trades_today=3),
                 "portfolio": dict(portfolio_violations=["combined risk over"]),
                 "duplicate": dict(duplicate=True)}
        for cid, kw in cases.items():
            self.assertEqual(self.ev(**kw)["failed"], [cid], cid)

    def test_same_inputs_same_hash(self):
        self.assertEqual(self.ev()["inputs_sha256"], self.ev()["inputs_sha256"])
        self.assertNotEqual(self.ev()["inputs_sha256"], self.ev(trades_today=1)["inputs_sha256"])
        with self.assertRaises(ValueError):
            G.evaluate("live")
        self.assertIn("GO (paper-live mode)", G.render(self.ev()))


class PropContext(unittest.TestCase):
    def setUp(self):
        self.r = H.Root()

    def tearDown(self):
        self.r.close()

    def test_load_has_three_accounts_and_limits(self):
        ctx = self.r.ctx()
        self.assertEqual(sorted(ctx["rules"]), ["sim-1", "sim-2", "sim-3"])
        self.assertEqual(ctx["limits"]["max_combined_risk_usd"], "300")
        self.assertEqual(ctx["guards"], [])

    def test_refuses_anything_but_simulation(self):
        acc = self.r.read("accounts.json")
        acc["mode"] = "live"
        self.r.write("accounts.json", acc)
        with self.assertRaises(PC.PropContextError):
            self.r.ctx()

    def test_allocate_fits_the_portfolio_limits(self):
        acc = self.r.read("accounts.json")
        acc["portfolio_limits"]["max_combined_risk_usd"] = "250"
        self.r.write("accounts.json", acc)
        inst = TI.resolve("MNQ", "future", H.DAY)
        al = PC.allocate(self.r.ctx(), inst, "buy", "21000.00", "20996.00", "2026-12-08")
        q = {a: d["qty"] for a, d in al["decisions"].items()}
        # 10 each = $300; one contract at a time off the largest (ties: last id) until $250
        self.assertEqual(q, {"sim-1": 9, "sim-2": 8, "sim-3": 8})
        self.assertEqual(al["violations"], [])
        self.assertEqual(al["reductions"][0]["account"], "sim-3")
        self.assertEqual(al["decisions"]["sim-1"]["qty_before_portfolio"], 10)
        self.assertEqual(al["decisions"]["sim-1"]["max_loss_usd"], "90.00")   # 9 x $10 with costs

    def test_allocate_is_deterministic(self):
        inst = TI.resolve("MES", "future", H.DAY)
        a = PC.allocate(self.r.ctx(), inst, "sell", "6000.00", "6002.00", "2026-12-08")
        b = PC.allocate(self.r.ctx(), inst, "sell", "6000.00", "6002.00", "2026-12-08")
        self.assertEqual(a, b)


class FutCheck(unittest.TestCase):
    def setUp(self):
        self.r = H.Root()

    def tearDown(self):
        self.r.close()

    def check(self, orders, cfg=None, now=H.NOW_UTC):
        c = {"min_reward_risk": 1, "max_trades_per_day": 3, "no_entries_before": "09:45", "no_entries_after": "15:30"}
        c.update(cfg or {})
        return FC.check_orders(list(enumerate(orders, 1)), self.r.ctx(), c, now)

    def test_long_and_short_pass(self):
        res = self.check([H.order(), H.order("sim-2", side="sell")])
        self.assertEqual([r["verdict"] for r in res], ["PASS", "PASS"], [r["reasons"] for r in res])
        self.assertEqual(res[0]["max_loss"], "20.00")      # 2 x (16 ticks x $0.50 + $1 slip + $1 commission)
        self.assertEqual(res[0]["gate"]["decision"], "GO")
        self.assertEqual(res[0]["gate"]["mode"], "replay")
        self.assertTrue(res[0]["order_id"].startswith("tc-"))

    def test_settings_come_from_the_futures_section_first(self):
        st = FC.settings({"min_reward_risk": 2, "futures": {"min_reward_risk_net": "1.2", "_note": "x"}})
        self.assertEqual(st["min_reward_risk_net"], "1.2")
        self.assertNotIn("_note", st)

    def test_ledger_order_is_the_id_basis(self):
        lo = FC.ledger_order(H.order(), "2026-12-08")
        self.assertEqual(lo["account"], "sim-1")
        self.assertEqual(lo["stop"], "20996.00")
        self.assertEqual(lo["intent"], "2026-12-08-orb-10:05-buy")


if __name__ == "__main__":
    unittest.main()
