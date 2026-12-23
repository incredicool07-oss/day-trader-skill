"""Phase 1: the 11 original tools working with futures, shorts and the three
simulated accounts, end to end in a temporary folder. Every chart here is
SYNTHETIC (built by the test), so nothing below is evidence of any edge."""

import datetime
import json
import os
import unittest

from _load import load
import _phase1 as H
from _phase1 import run

entry = load("trader-entry", "entry")
exit_ = load("trader-exit", "exit")
budget = load("trader-budget", "size")
risk = load("trader-risk", "check")
broker = load("trader-broker", "ticket")
alerts = load("trader-alerts", "alerts")
scanner = load("trader-scanner", "scan")
news = load("trader-news", "news")
tm = load("trader-timemachine", "timemachine")

SHORT_PATH = [1, -1, 0.5, -3, -1, 0.5, 0.25]      # range 20999.50 to 21001.50, the 9:45 bar closes below
LONG_PATH = [1, -1, 0.5, 3, 1, -0.5, 0.25]        # the 9:45 bar closes above the range high


class Flow(unittest.TestCase):
    """entry -> exit -> budget -> risk -> broker on a short MNQ trade."""

    def setUp(self):
        self.r = H.Root()
        self.data = os.path.join(self.r.dir, "data")
        os.makedirs(self.data)
        self.chart(SHORT_PATH)

    def tearDown(self):
        self.r.close()

    def chart(self, path, mutate=None, symbol="MNQ=F"):
        b = H.bars(path)
        if mutate:
            mutate(b)
        ch = H.yahoo_chart(symbol, b)
        ch["chart"]["result"][0]["meta"]["dataGranularity"] = "5m"
        with open(os.path.join(self.data, symbol + ".json"), "w") as fh:
            json.dump(ch, fh)

    def entry(self, *extra, side="sell"):
        return run(entry, "check", "MNQ", "--asset", "future", "--side", side, "--offline", self.data,
                   "--now", H.NOW, "--config", self.r.path("config.json"), "--write", self.r.path("entry.json"), *extra)

    def exit(self, *extra, quotes=True):
        res = run(exit_, "plan", "--from", self.r.path("entry.json"), "--stop", "or-opposite", "--target", "2R",
                  "--accounts", self.r.accounts, "--config", self.r.path("config.json"), "--now", H.NOW,
                  "--write", self.r.path("plan.json"), *extra)
        if quotes and res[0] == 0:
            H.attach_quotes(self.r.path("plan.json"))     # the signal's bid/ask facts (Phase 2B route policy)
        return res

    def size(self):
        return run(budget, "--plan", self.r.path("plan.json"), "--config", self.r.path("config.json"),
                   "--accounts", self.r.accounts, "--now", H.NOW, "--write", self.r.path("orders.json"))

    def check(self, now=H.NOW):
        return run(risk, "--orders", self.r.path("orders.json"), "--config", self.r.path("config.json"),
                   "--accounts", self.r.accounts, "--now", now, "--state", self.r.path("state", "broker.json"),
                   "--out", self.r.path("state", "risk.json"), "--portfolio", self.r.path("none.json"),
                   "--prices", self.r.path("none.json"), "--json")

    def ticket(self, cmd, *extra, now="2026-12-08 10:07"):
        return run(broker, cmd, "--orders", self.r.path("orders.json"), "--config", self.r.path("config.json"),
                   "--risk", self.r.path("state", "risk.json"), "--state", self.r.path("state", "broker.json"),
                   "--accounts", self.r.accounts, "--now", now, *extra)

    def through_risk(self):
        for step in (self.entry, self.exit, self.size):
            code, out, err = step()
            self.assertEqual(code, 0, out + err)
        code, out, err = self.check()
        return code, json.loads(out)

    # ------------------------------------------------------------ entry
    def test_entry_short_names_the_contract_and_the_data(self):
        code, out, err = self.entry()
        self.assertEqual(code, 0, out + err)
        self.assertIn("closed below the range low $20999.50", out)
        doc = self.r.read("entry.json")
        self.assertEqual((doc["asset"], doc["symbol"], doc["side"], doc["status"]), ("future", "MNQZ26", "sell", "triggered"))
        self.assertEqual(doc["contract"]["code"], "MNQZ26")
        self.assertEqual(doc["data"]["kind"], "historical")
        self.assertEqual(doc["data"]["symbol"], "MNQ=F")
        self.assertTrue(doc["data"]["check"]["ok"])
        self.assertEqual(doc["price"], 20997.5)

    def test_entry_long_on_the_same_tool(self):
        self.chart(LONG_PATH)
        code, out, _ = self.entry(side="buy")
        self.assertEqual(code, 0, out)
        self.assertIn("closed above the range high $21001.50", out)

    def test_entry_refuses_bad_data(self):
        def broken(b):
            b[4]["h"], b[4]["l"] = b[4]["l"], b[4]["h"]
        self.chart(SHORT_PATH, broken)
        code, out, _ = self.entry()
        self.assertNotEqual(code, 0)
        self.assertIn("INVALID DATA", out)
        self.assertNotEqual(self.r.read("entry.json")["status"], "triggered")

    def test_stock_shorts_need_the_setting(self):
        code, _, err = run(entry, "check", "TSLA", "--side", "sell", "--offline", self.data, "--now", H.NOW,
                           "--config", self.r.path("config.json"))
        self.assertNotEqual(code, 0)
        self.assertIn("v2 plans longs only", err)

    # ------------------------------------------------------------ exit
    def test_exit_plans_the_short_in_ticks_and_dollars(self):
        self.entry()
        code, out, err = self.exit()
        self.assertEqual(code, 0, out + err)
        p = self.r.read("plan.json")
        self.assertEqual((p["asset"], p["side"], p["symbol"]), ("future", "sell", "MNQZ26"))
        self.assertEqual((p["stop"], p["target"]), (21001.5, 20989.5))
        self.assertEqual((p["risk_ticks"], p["reward_ticks"]), (16, 32))
        self.assertEqual(p["per_unit"]["net_risk"], "10.00")
        self.assertEqual(p["reward_risk_net"], "1.40")
        self.assertEqual(p["data"]["kind"], "historical")
        self.assertIn("1.40 after costs", out)

    def test_exit_refuses_percent_stops_on_futures(self):
        self.entry()
        code, out, err = run(exit_, "plan", "--from", self.r.path("entry.json"), "--stop", "pct:1",
                             "--accounts", self.r.accounts, "--config", self.r.path("config.json"), "--now", H.NOW)
        self.assertNotEqual(code, 0)

    # ------------------------------------------------------------ budget + risk + broker
    def test_budget_sizes_three_accounts_inside_the_portfolio_limits(self):
        self.entry()
        self.exit()
        code, out, err = self.size()
        self.assertEqual(code, 0, out + err)
        orders = self.r.read("orders.json")["orders"]
        self.assertEqual([o["account"] for o in orders], ["sim-1", "sim-2", "sim-3"])
        for o in orders:
            self.assertEqual((o["asset"], o["side"], o["qty"], o["simulation"]), ("future", "sell", "10", True))
            self.assertEqual(o["plan"]["max_loss"], "100.00")
        self.assertIn("together: risk $300.00", out)

    def test_risk_passes_the_clean_short_in_replay_mode(self):
        code, res = self.through_risk()
        self.assertEqual(code, 0, res)
        self.assertEqual(res["pass"], 3)
        r1 = res["results"][0]
        self.assertEqual((r1["asset"], r1["account"], r1["gate"]["decision"], r1["gate"]["mode"]),
                         ("future", "sim-1", "GO", "replay"))
        fps = {r["fingerprint"] for r in res["results"]}
        self.assertEqual(len(fps), 3)          # same order on three accounts: three fingerprints

    def test_risk_blocks_outside_the_window_and_in_the_halt(self):
        self.through_risk()
        code, out, _ = self.check(now="2026-12-08 17:30")
        res = json.loads(out)
        self.assertEqual(res["block"], 3)
        self.assertTrue(any(x.startswith("session:") for x in res["results"][0]["reasons"]))
        self.assertTrue(any(x.startswith("entry_window:") for x in res["results"][0]["reasons"]))

    def test_broker_simulated_ticket_ledger_and_duplicate(self):
        self.through_risk()
        code, out, _ = self.ticket("show", "--index", "1")
        self.assertEqual(code, 0, out)
        self.assertIn("SIMULATED funded account sim-1, no broker", out)
        self.assertNotIn("place_stock_order with exactly", out)
        code, out, _ = self.ticket("approve", "--index", "1", "--reply", "yes sim-2")
        self.assertEqual(code, 1)
        self.assertIn("names account sim-2", out)
        code, out, err = self.ticket("approve", "--index", "1", "--reply", "yes")
        self.assertEqual(code, 0, out + err)
        self.assertIn("Nothing was sent to any broker", out)
        with open(self.r.path("state", "orders.ledger.jsonl")) as fh:
            rows = [json.loads(x) for x in fh if x.strip()]
        self.assertEqual((rows[0]["state"], rows[0]["account"]), ("proposed", "sim-1"))
        code, _, err = self.ticket("result", "--index", "1", "--status", "placed")
        self.assertEqual(code, 1)
        self.assertIn("no broker is connected", err)
        code, out, _ = self.check(now="2026-12-08 10:08")
        res = json.loads(out)
        self.assertIn("duplicate: the same order already exists", res["results"][0]["reasons"])
        self.assertEqual([r["verdict"] for r in res["results"][1:]], ["PASS", "PASS"])

    def test_broker_refuses_when_the_kill_switch_is_on(self):
        self.through_risk()
        run(H.prop, "--root", self.r.trader, "--now", H.NOW, "kill", "on", "--reason", "test")
        code, _, err = self.ticket("approve", "--index", "2", "--reply", "yes")
        self.assertEqual(code, 1)
        self.assertIn("kill switch on", err)

    def test_time_machine_reads_the_futures_plan(self):
        self.entry()
        self.exit()
        p = tm.normalize_plan(self.r.read("plan.json"), "file")
        self.assertEqual((p["asset"], p["data_symbol"], p["side"]), ("future", "MNQ=F", "sell"))
        self.assertEqual(p["per_unit"]["net_risk"], "10.00")

    def test_alerts_from_the_short_plan(self):
        self.entry()
        self.exit()
        rules = alerts.rules_from_plan(self.r.read("plan.json"))
        stop = [x for x in rules if x["type"] == "stop"][0]
        self.assertEqual((stop["symbol"], stop["side"], stop["price"]), ("MNQ=F", "sell", 21001.5))
        st = {"date": "2026-12-08", "open": True, "opens": "09:30", "closes": "16:00", "now_new_york": "x",
              "early_close": None}
        rings, _ = alerts.evaluate(rules, {"MNQ=F": {"price": 21002.0}}, st, {}, H.NOW_UTC)
        self.assertEqual([x["id"] for x in rings], ["mnq=f-plan-stop"])
        rings, _ = alerts.evaluate(rules, {"MNQ=F": {"price": 20989.25}}, st, {}, H.NOW_UTC)
        self.assertEqual([x["id"] for x in rings], ["mnq=f-plan-target"])


class MesShortScannerToTicket(unittest.TestCase):
    """The Phase 1 criterion in docs/PLAN-FUTUROS.md: one complete MES short,
    from the scanner to the ticket, in simulation."""

    PATH = [0.25, -0.25, 0.25, -1, -0.5, 0.25, 0.25]    # range 5999.50 to 6000.75; the 9:45 bar closes 5999.25
    exit, size, check, ticket = Flow.exit, Flow.size, Flow.check, Flow.ticket
    tearDown = Flow.tearDown

    def setUp(self):
        self.r = H.Root()
        self.data = os.path.join(self.r.dir, "data")
        os.makedirs(self.data)
        b = H.bars(self.PATH, base="6000.00")
        ch = H.yahoo_chart("MES=F", b)
        ch["chart"]["result"][0]["meta"]["dataGranularity"] = "5m"
        with open(os.path.join(self.data, "MES=F.json"), "w") as fh:
            json.dump(ch, fh)

    def test_scanner_entry_exit_budget_risk_ticket(self):
        code, out, err = run(scanner, "futures", "--roots", "MES", "--offline", self.data, "--now", H.NOW,
                             "--config", self.r.path("config.json"), "--out", self.r.path("watchlist.json"))
        self.assertEqual(code, 0, out + err)
        hit = self.r.read("watchlist.json")["hits"][0]
        self.assertEqual((hit["symbol"], hit["side"], hit["price"]), ("MESZ26", "sell", "5999.25"))
        code, out, err = run(entry, "check", hit["root"], "--asset", "future", "--side", hit["side"], "--offline",
                             self.data, "--now", H.NOW, "--config", self.r.path("config.json"),
                             "--write", self.r.path("entry.json"))
        self.assertEqual(code, 0, out + err)
        code, out, err = self.exit()
        self.assertEqual(code, 0, out + err)
        p = self.r.read("plan.json")
        self.assertEqual((p["stop"], p["target"], p["risk_ticks"]), (6000.75, 5996.25, 6))
        self.assertEqual(p["per_unit"]["net_risk"], "11.00")          # 6 x $1.25 + 2 x $1.25 + $1.00
        self.assertEqual(p["reward_risk_net"], "1.04")                # (15.00 - 3.50) / 11.00
        code, out, err = self.size()
        self.assertEqual(code, 0, out + err)
        orders = self.r.read("orders.json")["orders"]
        self.assertEqual([(o["account"], o["qty"]) for o in orders], [("sim-1", "9"), ("sim-2", "9"), ("sim-3", "9")])
        code, out, err = self.check()
        res = json.loads(out)
        self.assertEqual((code, res["pass"]), (0, 3), out)
        code, out, err = self.ticket("approve", "--index", "3", "--reply", "yes")
        self.assertEqual(code, 0, out + err)
        self.assertIn("SELL 9 MESZ26 contracts (SIMULATED future, account sim-3)", out)
        self.assertIn("max loss about $99", out)


class Clocks(unittest.TestCase):
    def test_cme_clock(self):
        code, out, _ = run(alerts, "clock", "--asset", "future", "--now", "2026-12-08 17:30")
        self.assertEqual(code, 1)
        self.assertIn("daily maintenance halt", out)
        code, out, _ = run(alerts, "clock", "--asset", "future", "--now", "2026-12-06 19:00")
        self.assertEqual(code, 0)
        self.assertIn("Trade date 2026-12-07", out)
        code, out, _ = run(alerts, "clock", "--asset", "future", "--now", "2026-12-25 10:00")
        self.assertEqual(code, 1)
        self.assertIn("not verified", out)

    def test_quote_symbols(self):
        self.assertEqual(alerts.quote_symbol("MNQZ26", "future"), "MNQ=F")
        self.assertEqual(alerts.quote_symbol("/mes", "future"), "MES=F")
        self.assertEqual(alerts.quote_symbol("tsla", "stock"), "TSLA")
        with self.assertRaises(alerts.AlertError):
            alerts.quote_symbol("XYZ", "future")


class Scanner(unittest.TestCase):
    def setUp(self):
        self.r = H.Root()
        self.data = os.path.join(self.r.dir, "data")
        os.makedirs(self.data)

    def tearDown(self):
        self.r.close()

    def put(self, symbol, path, base, mutate=None):
        b = H.bars(path, base=base)
        if mutate:
            mutate(b)
        with open(os.path.join(self.data, symbol + ".json"), "w") as fh:
            json.dump(H.yahoo_chart(symbol, b), fh)

    def scan(self, *extra):
        return run(scanner, "futures", "--offline", self.data, "--at", "10:05", "--config",
                   self.r.path("config.json"), "--out", self.r.path("watchlist.json"), *extra)

    def test_both_directions_with_contracts(self):
        self.put("MNQ=F", SHORT_PATH, "21000.00")
        self.put("MES=F", [0.25, 0.25, -0.25, 0.5, 0.25, 2, 1], "6000.00")
        code, out, err = self.scan()
        self.assertEqual(code, 0, out + err)
        doc = self.r.read("watchlist.json")
        self.assertEqual((doc["mode"], doc["asset"], doc["data_kind"], doc["simulation"]),
                         ("futures-orb", "future", "historical", True))
        hits = {h["root"]: h for h in doc["hits"]}
        self.assertEqual((hits["MNQ"]["side"], hits["MNQ"]["symbol"], hits["MNQ"]["price"]), ("sell", "MNQZ26", "20997.50"))
        self.assertEqual((hits["MES"]["side"], hits["MES"]["symbol"]), ("buy", "MESZ26"))
        self.assertEqual(hits["MNQ"]["setups"], ["orb-short"])

    def test_bad_series_gives_no_signal(self):
        def off_tick(b):
            b[4]["c"] = "20996.10"
        self.put("MNQ=F", SHORT_PATH, "21000.00", off_tick)
        code, out, _ = self.scan("--roots", "MNQ")
        self.assertEqual(code, 1)
        self.assertIn("REFUSED", out)
        doc = self.r.read("watchlist.json")
        self.assertEqual(doc["hits"], [])
        self.assertFalse(doc["checks"]["MNQ"]["ok"])

    def test_missing_series_and_unknown_root(self):
        self.put("MES=F", LONG_PATH, "6000.00")          # MES only: MNQ has no series
        code, out, _ = self.scan("--roots", "MNQ")
        self.assertEqual(code, 1)
        self.assertIn("no data for MNQ=F", out)
        code, _, err = self.scan("--roots", "XYZ")
        self.assertIn("not a supported futures root", err)


class News(unittest.TestCase):
    def test_futures_skip_the_sec_and_read_the_continuous_symbol(self):
        r = H.Root()
        try:
            d = os.path.join(r.dir, "news")
            os.makedirs(d)
            rss = ("<?xml version='1.0'?><rss><channel><item><title>Nasdaq futures slide before CPI</title>"
                   "<link>https://example.com/a</link><pubDate>Tue, 08 Dec 2026 14:00:00 GMT</pubDate>"
                   "<guid>a1</guid></item></channel></rss>")
            with open(os.path.join(d, "yahoo-MNQ=F.xml"), "w") as fh:
                fh.write(rss)
            code, out, err = run(news, "--asset", "future", "--tickers", "MNQ", "--offline", d, "--no-moves",
                                 "--now", "2026-12-08T15:00:00Z", "--state", r.path("state", "news.json"),
                                 "--config", r.path("config.json"), "--json")
            doc = json.loads(out)
            self.assertEqual(code, 0, out + err)
            self.assertEqual(doc["items"][0]["ticker"], "MNQ=F")
            self.assertFalse(any("SEC" in n or "CIK" in n for n in doc["notes"]), doc["notes"])
        finally:
            r.close()

    def test_watch_list_picks_up_futures_hits_and_plans(self):
        r = H.Root()
        try:
            r.write("watchlist.json", {"asset": "future", "hits": [{"symbol": "MESZ26", "data_symbol": "MES=F"}]})
            r.write("plan.json", H.plan())
            w = news.watch_from_files(r.path("none.json"), r.path("watchlist.json"), r.path("plan.json"))
            self.assertEqual(sorted(w), ["MES=F", "MNQ=F"])
        finally:
            r.close()


if __name__ == "__main__":
    unittest.main()
