"""Phase 1: extreme situations and technical failures. Each test breaks one
thing (data, files, the connection, the clock, the accounts, the market) and
checks that the system refuses, freezes or warns instead of guessing.
All prices are synthetic, built for the test."""

import datetime
import json
import os
import sys
import unittest

from _load import ROOT, load
import _phase1 as H
from _phase1 import run

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import futcheck as FC  # noqa: E402
from tradercore import propctx as PC  # noqa: E402
from tradercore import safety as F  # noqa: E402
from tradercore import instrument as TI  # noqa: E402
from tradercore import session as S  # noqa: E402
from tradercore import positions as POS  # noqa: E402

risk = load("trader-risk", "check")
broker = load("trader-broker", "ticket")
entry = load("trader-entry", "entry")

CFG = {"min_reward_risk": 1, "max_trades_per_day": 3, "no_entries_before": "09:45", "no_entries_after": "15:30"}


def epoch(utc):
    return int((utc - datetime.datetime(1970, 1, 1)).total_seconds())


class Base(unittest.TestCase):
    limits = None

    def setUp(self):
        self.r = H.Root(limits=self.limits)

    def tearDown(self):
        self.r.close()

    def check(self, orders, now=H.NOW_UTC, cfg=None):
        c = dict(CFG)
        c.update(cfg or {})
        return FC.check_orders(list(enumerate(orders, 1)), self.r.ctx(), c, now)

    def verdicts(self, res):
        return [x["verdict"] for x in res]

    def failed(self, res, i=0):
        return (res[i]["gate"] or {}).get("failed", [])


class Market(Base):
    def test_daily_halt_weekend_and_unverified_holiday(self):
        for when in (datetime.datetime(2026, 12, 8, 22, 30),     # 17:30 ET halt
                     datetime.datetime(2026, 12, 12, 15, 0),     # Saturday
                     datetime.datetime(2026, 12, 25, 15, 0)):    # Christmas, CME hours not verified
            td = S.session_info(when)["trade_date"]
            front = TI.resolve("MNQ", "future", datetime.date.fromisoformat(td)).symbol
            res = self.check([H.order(date=td, symbol=front)], now=when)
            self.assertEqual(self.verdicts(res), ["BLOCK"], when)
            self.assertIn("session", self.failed(res), when)

    def test_before_and_after_the_entry_window(self):
        early = self.check([H.order()], now=datetime.datetime(2026, 12, 8, 14, 40))       # 9:40 ET
        self.assertIn("entry_window", self.failed(early))
        late = self.check([H.order()], now=datetime.datetime(2026, 12, 8, 20, 45))        # 15:45 ET
        self.assertIn("entry_window", self.failed(late))

    def test_the_expiring_contract_after_the_roll(self):
        when = datetime.datetime(2026, 12, 10, 15, 6)
        res = self.check([H.order(date="2026-12-10", data=H.data_block(as_of="2026-12-10T15:05:00Z"))], now=when)
        self.assertEqual(self.verdicts(res), ["BLOCK"])
        self.assertIn("not the front contract", " ".join(res[0]["reasons"]))

    def test_an_exit_is_never_blocked_by_the_halt(self):
        # Phase 1.1: exits are reduce-only, so the account must hold the short this buy closes.
        POS.Book(self.r.path("state", "positions.journal.jsonl")).record(POS.fill_event(
            "sim-1", "tc-earlier", "MNQZ26", "sell", 2, "21000.00", "open", "2026-12-08", epoch(H.NOW_UTC) - 900,
            stop="21010.00"))
        out = H.order(order_class="simple")
        out["kind"] = "exit"
        res = self.check([out],
                         now=datetime.datetime(2026, 12, 8, 22, 30))
        self.assertEqual(self.verdicts(res), ["PASS"], res[0]["reasons"])
        self.assertIn("never blocked", res[0]["warnings"][0])


class Data(Base):
    def test_synthetic_data_is_always_refused(self):
        res = self.check([H.order(kind="synthetic")])
        self.assertEqual(self.verdicts(res), ["BLOCK"])
        self.assertIn("data_provenance", self.failed(res))
        self.assertIn("synthetic data only tests the software", " ".join(res[0]["reasons"]))

    def test_unchecked_or_failed_data(self):
        res = self.check([H.order(data=H.data_block(ok=False, errors=["future: bar 7 is after now"]))])
        self.assertIn("data_valid", self.failed(res))
        nodata = H.order()
        nodata["plan"]["data"] = None
        self.assertIn("data_valid", self.failed(self.check([nodata])))

    def test_stale_live_signal(self):
        stale = H.data_block(kind="delayed", as_of="2026-12-08T14:55:00Z")      # 11 minutes old
        res = self.check([H.order(data=stale)])
        self.assertEqual(res[0]["gate"]["mode"], "paper-live")
        self.assertIn("data_fresh", self.failed(res))
        fresh = H.data_block(kind="delayed", as_of="2026-12-08T15:04:00Z")
        self.assertEqual(self.verdicts(self.check([H.order(data=fresh)])), ["PASS"])

    def test_entry_refuses_a_spike_and_a_bar_from_the_future(self):
        d = os.path.join(self.r.dir, "data")
        os.makedirs(d)

        def put(b):
            ch = H.yahoo_chart("MNQ=F", b)
            ch["chart"]["result"][0]["meta"]["dataGranularity"] = "5m"
            with open(os.path.join(d, "MNQ=F.json"), "w") as fh:
                json.dump(ch, fh)
        b = H.bars([1, -1, 0.5, -1, 1, -0.5, 0.25, -0.25, 0.5, -0.5])
        b[8]["l"] = "20500.00"                                      # a 500-point wick
        put(b)
        code, out, _ = run(entry, "check", "MNQ", "--asset", "future", "--side", "sell", "--offline", d,
                           "--now", "2026-12-08 10:21", "--config", self.r.path("config.json"))
        self.assertIn("INVALID DATA", out)
        self.assertIn("spike", out)


class Orders(Base):
    def test_off_tick_and_wrong_side_brackets(self):
        res = self.check([H.order(stop="20996.10"), H.order("sim-2", side="sell", stop="20990.00"),
                          H.order("sim-3", qty="1.5")])
        self.assertEqual(self.verdicts(res), ["BLOCK"] * 3)
        self.assertIn("tick", " ".join(res[0]["reasons"]))
        self.assertIn("a short needs target < entry < stop", " ".join(res[1]["reasons"]))
        self.assertIn("whole number of contracts", " ".join(res[2]["reasons"]))

    def test_not_simulation_unknown_account_and_bare_root(self):
        res = self.check([H.order(simulation=False), H.order("sim-9"), H.order(symbol="MNQ")])
        self.assertEqual(self.verdicts(res), ["BLOCK"] * 3)
        self.assertIn("simulation", res[0]["reasons"][0])
        self.assertIn("unknown account", res[1]["reasons"][0])
        self.assertIn("full contract code", res[2]["reasons"][0])

    def test_more_contracts_than_the_drawdown_allows(self):
        res = self.check([H.order(qty="11")])            # $10 a contract, budget $100
        self.assertEqual(self.verdicts(res), ["BLOCK"])
        self.assertIn("size: 11 contracts", " ".join(res[0]["reasons"]))

    def test_reward_risk_after_costs(self):
        res = self.check([H.order(rr="0.60")])
        self.assertIn("reward_risk", self.failed(res))

    def test_duplicate_in_the_same_batch(self):
        res = self.check([H.order(), H.order()])
        self.assertEqual(self.verdicts(res), ["PASS", "BLOCK"])
        self.assertIn("duplicate", self.failed(res, 1))

    def test_trades_per_day_count_the_ledger(self):
        led = self.r.ctx()["ledger"]
        for k in range(3):
            led.propose(FC.ledger_order(H.order(intent="t%d" % k), "2026-12-08"), epoch(H.NOW_UTC))
        res = self.check([H.order(), H.order("sim-2")])
        self.assertIn("trades_today", self.failed(res, 0))
        self.assertEqual(res[1]["verdict"], "PASS")


class Portfolio(Base):
    limits = {"max_combined_risk_usd": "250", "max_correlated_risk_usd": "250", "max_group_gross_micros": 30,
              "max_open_positions": 6, "max_accounts_same_group": 3}

    def test_the_third_account_breaks_the_combined_limit(self):
        res = self.check([H.order("sim-1", qty="10"), H.order("sim-2", qty="10"), H.order("sim-3", qty="10")])
        self.assertEqual(self.verdicts(res), ["PASS", "PASS", "BLOCK"])
        self.assertIn("portfolio", self.failed(res, 2))

    def test_mes_and_mnq_count_together_through_the_correlation(self):
        mes = H.order("sim-3", symbol="MESZ26", entry="6000.00", stop="5998.00", target="6004.00", qty="9")
        res = self.check([H.order("sim-1", qty="10"), H.order("sim-2", qty="5"), mes])
        self.assertEqual(self.verdicts(res)[:2], ["PASS", "PASS"])
        self.assertEqual(res[2]["verdict"], "BLOCK")       # $150 + $108 MES > $250 even across indexes


class Accounts(Base):
    def test_breached_and_day_locked_accounts(self):
        run(H.prop, "--root", self.r.trader, "--now", H.NOW, "record", "--account", "sim-1", "--pnl", "-2100")
        run(H.prop, "--root", self.r.trader, "--now", H.NOW, "record", "--account", "sim-2", "--pnl", "-1000")
        res = self.check([H.order("sim-1"), H.order("sim-2"), H.order("sim-3")])
        self.assertEqual(self.verdicts(res), ["BLOCK", "BLOCK", "PASS"])
        self.assertIn("breached", " ".join(res[0]["reasons"]))
        self.assertIn("daily loss limit", " ".join(res[1]["reasons"]))

    def test_kill_switch_and_breaker_stop_every_account(self):
        run(H.prop, "--root", self.r.trader, "--now", H.NOW, "kill", "on", "--reason", "flash crash")
        res = self.check([H.order("sim-1"), H.order("sim-2")])
        self.assertEqual(self.verdicts(res), ["BLOCK", "BLOCK"])
        self.assertIn("account_guards", self.failed(res))
        run(H.prop, "--root", self.r.trader, "--now", H.NOW, "kill", "off", "--reason", "checked")
        br = F.CircuitBreaker(self.r.path("state", "breaker.json"))
        for k in range(3):
            br.record_error("broker timeout %d" % k, epoch(H.NOW_UTC))
        res = self.check([H.order("sim-3")])
        self.assertIn("circuit breaker", " ".join(res[0]["reasons"]))


class Failures(Base):
    def test_a_lost_connection_freezes_only_that_account(self):
        led = self.r.ctx()["ledger"]
        row = led.propose(FC.ledger_order(H.order("sim-2", intent="earlier"), "2026-12-08"), epoch(H.NOW_UTC) - 600)
        led.transition(row["id"], "submitted", epoch(H.NOW_UTC) - 600)
        code, out, _ = run(H.prop, "--root", self.r.trader, "--now", H.NOW, "ledger", "--expire", "60")
        self.assertEqual(code, 1)
        self.assertIn("-> unknown", out)
        self.assertIn("FROZEN: sim-2", out)
        res = self.check([H.order("sim-1"), H.order("sim-2")])
        self.assertEqual(self.verdicts(res), ["PASS", "BLOCK"])
        self.assertIn("without a final answer", " ".join(res[1]["reasons"]))
        with self.assertRaises(F.FrozenAccount):
            led.propose(FC.ledger_order(H.order("sim-2"), "2026-12-08"), epoch(H.NOW_UTC))

    def test_a_damaged_state_file_blocks_futures_but_not_stocks(self):
        with open(self.r.path("state", "prop", "sim-2.json"), "w") as fh:
            fh.write("{ half a file")
        with self.assertRaises(Exception):
            PC.load(self.r.accounts)
        self.r.write("orders.json", {"orders": [H.order("sim-1")]})
        code, out, _ = run(risk, "--orders", self.r.path("orders.json"), "--config", self.r.path("config.json"),
                           "--accounts", self.r.accounts, "--now", H.NOW, "--no-write", "--json",
                           "--state", self.r.path("none.json"), "--portfolio", self.r.path("none.json"),
                           "--prices", self.r.path("none.json"))
        res = json.loads(out)
        self.assertEqual(code, 1)
        self.assertIn("accounts:", res["results"][0]["reasons"][0])

    def test_a_tampered_ledger_is_detected(self):
        led = self.r.ctx()["ledger"]
        led.propose(FC.ledger_order(H.order(intent="a"), "2026-12-08"), epoch(H.NOW_UTC))
        led.propose(FC.ledger_order(H.order(intent="b"), "2026-12-08"), epoch(H.NOW_UTC))
        p = self.r.path("state", "orders.ledger.jsonl")
        with open(p) as fh:
            lines = fh.readlines()
        with open(p, "w") as fh:
            fh.writelines(lines[1:])                     # someone removed the first order
        with self.assertRaises(F.StateError):
            PC.load(self.r.accounts)

    def test_a_held_lock_refuses_a_second_writer(self):
        with F.FileLock(self.r.path("state", "prop.lock"), epoch(H.NOW_UTC)):
            code, _, err = run(H.prop, "--root", self.r.trader, "--now", H.NOW, "record", "--account", "sim-1",
                               "--pnl", "-10")
        self.assertEqual(code, 1)
        self.assertIn("lock", err.lower())
        self.assertEqual(self.r.read(os.path.join("state", "prop", "sim-1.json"))["balance"], "50000")

    def test_no_accounts_file(self):
        out = risk.check([H.order()], {}, now=H.NOW_UTC, prop_ctx=None, prop_error="no trader/accounts.json")
        self.assertEqual(out["results"][0]["verdict"], "BLOCK")
        self.assertIn("no trader/accounts.json", out["results"][0]["reasons"][0])

    def test_mixed_batch_keeps_the_stock_path(self):
        stock = {"symbol": "TSLA", "side": "buy", "qty": "2", "type": "market", "time_in_force": "day",
                 "order_class": "bracket", "stop_loss_stop_price": "358.32", "take_profit_limit_price": "370.04",
                 "plan": {"entry": 364.18, "stop": 358.32, "target": 370.04, "risk_per_share": 5.86}}
        out = risk.check([stock, H.order()], {"budget": 5000, "max_loss_per_trade_usd": 50, "min_reward_risk": 1},
                         prices={"TSLA": 364.18}, now=H.NOW_UTC, prop_ctx=self.r.ctx())
        self.assertEqual([x.get("asset", "stock") for x in out["results"]], ["stock", "future"])
        self.assertEqual([x["verdict"] for x in out["results"]], ["PASS", "PASS"],
                         [x["reasons"] for x in out["results"]])
        self.assertNotEqual(risk.fingerprint(H.order("sim-1")), risk.fingerprint(H.order("sim-2")))
        self.assertEqual(risk.fingerprint(stock), broker.fingerprint(stock))
        self.assertEqual(risk.fingerprint(H.order()), broker.fingerprint(H.order()))


class Stress(Base):
    def test_gaps_through_the_stops_breach_all_three(self):
        orders = [H.order(a, side="sell", qty="10") for a in ("sim-1", "sim-2", "sim-3")]
        for o in orders:
            o["plan"]["risk_per_unit"] = {"stop": "8.00", "total": "10.00"}
        self.r.write("orders.json", {"orders": orders})
        code, out, err = run(H.prop, "--root", self.r.trader, "--now", H.NOW, "stress", "--orders",
                             self.r.path("orders.json"), "--json")
        self.assertEqual(code, 1, err)
        doc = json.loads(out)
        runs = {x["scenario"]: x for x in doc["scenarios"]}
        self.assertEqual(runs["1% against every position, stops hold"]["breached"], [])
        self.assertEqual(runs["1% against every position, stops hold"]["accounts"]["sim-1"]["pnl"], "-100.00")
        self.assertEqual(runs["squeeze: S&P +5%, Nasdaq +7%, stops not honoured"]["breached"],
                         ["sim-1", "sim-2", "sim-3"])
        self.assertEqual(runs["flash crash: S&P -5%, Nasdaq -7%, stops not honoured"]["breached"], [])
        self.assertEqual(doc["exposure"]["combined_risk"], "300.00")
        self.assertTrue(doc["simulation"])


if __name__ == "__main__":
    unittest.main()
