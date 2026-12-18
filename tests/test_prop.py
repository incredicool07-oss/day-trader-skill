"""Phase 0: trader-prop and trader-contracts, end to end in a temporary folder."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

from _load import ROOT, load
from _policy import base_config

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import safety as F  # noqa: E402

prop = load("trader-prop", "prop")
contracts = load("trader-contracts", "contracts")
NOW = "2026-12-08 10:00"


def run(mod, *argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = mod.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Prop(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        # Phase 1.1: these tests check the base sizing formula (tests/_policy.py)
        with open(os.path.join(ROOT, "trader-prop", "accounts.example.json")) as fh:
            acc = base_config(json.load(fh))
        with open(os.path.join(self.root, "accounts.json"), "w") as fh:
            json.dump(acc, fh)
        code, out, _ = self.p("init")
        self.assertEqual(code, 0, out)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def p(self, *argv, now=NOW):
        return run(prop, "--root", self.root, "--now", now, *argv)

    def state(self, rid):
        with open(os.path.join(self.root, "state", "prop", rid + ".json")) as fh:
            return json.load(fh)

    def test_three_independent_accounts(self):
        for rid in ("sim-1", "sim-2", "sim-3"):
            self.assertEqual(self.state(rid)["balance"], "50000")
        self.assertEqual(self.p("record", "--account", "sim-1", "--pnl", "-52.50")[0], 0)
        self.assertEqual(self.state("sim-1")["balance"], "49947.50")
        self.assertEqual(self.state("sim-2")["balance"], "50000")
        self.assertEqual(self.state("sim-3")["balance"], "50000")

    def test_init_keeps_existing_state(self):
        self.p("record", "--account", "sim-2", "--pnl", "100")
        code, out, _ = self.p("init")
        self.assertIn("state exists, kept", out)
        self.assertEqual(self.state("sim-2")["balance"], "50100")

    def test_size_every_account(self):
        code, out, _ = self.p("size", "MNQ", "--side", "buy", "--entry", "21000.25", "--stop", "20990.25", "--json")
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertEqual([d["account"] for d in doc["decisions"]], ["sim-1", "sim-2", "sim-3"])
        self.assertTrue(all(d["qty"] == 4 and d["verdict"] == "OK" for d in doc["decisions"]))
        self.assertEqual(doc["session"]["segment"], "rth")

    def test_kill_switch_blocks_every_account(self):
        self.p("kill", "on", "--reason", "feed down")
        _, out, _ = self.p("size", "MES", "--side", "buy", "--entry", "6000", "--stop", "5990", "--json")
        doc = json.loads(out)
        self.assertTrue(all(d["verdict"] == "BLOCK" for d in doc["decisions"]))
        self.assertEqual(self.p("kill", "off")[0], 1)            # a release needs a reason
        self.p("kill", "off", "--reason", "feed back")
        _, out, _ = self.p("size", "MES", "--side", "buy", "--entry", "6000", "--stop", "5990", "--json")
        self.assertTrue(all(d["verdict"] == "OK" for d in json.loads(out)["decisions"]))

    def test_closed_market_needs_plan_ahead(self):
        args = ("size", "MES", "--side", "buy", "--entry", "6000", "--stop", "5990", "--json")
        doc = json.loads(self.p(*args, now="2026-12-12 10:00")[1])     # Saturday
        self.assertTrue(all(d["verdict"] == "BLOCK" for d in doc["decisions"]))
        doc = json.loads(self.p(*(args + ("--plan-ahead",)), now="2026-12-12 10:00")[1])
        self.assertTrue(all(d["verdict"] == "OK" for d in doc["decisions"]))

    def test_unanswered_order_freezes_its_account_only(self):
        led = F.OrderLedger(os.path.join(self.root, "state", "orders.ledger.jsonl"))
        oid = led.propose({"account": "sim-2", "trade_date": "2026-12-08", "symbol": "MNQZ26", "side": "buy",
                           "qty": 1, "type": "market"}, 1)["id"]
        led.transition(oid, "submitted", 2)
        doc = json.loads(self.p("size", "MNQ", "--side", "buy", "--entry", "21000.25", "--stop", "20990.25",
                                "--json")[1])
        verdicts = {d["account"]: d["verdict"] for d in doc["decisions"]}
        self.assertEqual(verdicts, {"sim-1": "OK", "sim-2": "BLOCK", "sim-3": "OK"})

    def test_daily_limit_and_close_day(self):
        self.p("record", "--account", "sim-1", "--pnl", "-1000")
        doc = json.loads(self.p("size", "MES", "--side", "buy", "--entry", "6000", "--stop", "5990",
                                "--account", "sim-1", "--json")[1])
        self.assertEqual(doc["decisions"][0]["verdict"], "BLOCK")
        self.p("close-day", "--date", "2026-12-08")
        doc = json.loads(self.p("size", "MES", "--side", "buy", "--entry", "6000", "--stop", "5990",
                                "--account", "sim-1", "--json", now="2026-12-09 10:00")[1])
        self.assertEqual(doc["decisions"][0]["verdict"], "OK")

    def test_config_must_be_simulation(self):
        path = os.path.join(self.root, "accounts.json")
        with open(path) as fh:
            cfg = json.load(fh)
        cfg["mode"] = "live"
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        code, _, err = self.p("status")
        self.assertEqual(code, 1)
        self.assertIn("simulation only", err)

    def test_damaged_state_stops_everything(self):
        with open(os.path.join(self.root, "state", "prop", "sim-3.json"), "w") as fh:
            fh.write("{")
        code, _, err = self.p("status")
        self.assertEqual(code, 1)
        self.assertIn("damaged", err)

    def test_status_text(self):
        code, out, _ = self.p("status")
        self.assertEqual(code, 0)
        self.assertIn("drawdown left $2000", out)
        self.assertIn("per-trade budget $100.00 (10 % of the buffer)", out)


class Contracts(unittest.TestCase):
    def test_spec_lists_the_priority_first(self):
        code, out, _ = run(contracts, "spec")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual([line.split()[0] for line in lines[:4]], ["MNQ", "MES", "ES", "NQ"])
        # Phase 1.1: one more line says the specs are not yet checked against CME
        self.assertEqual(lines[4:], ["PENDING verification against CME's official pages (contracts.py verify)."])

    def test_front_and_session(self):
        doc = json.loads(run(contracts, "front", "MES", "--date", "2026-12-10", "--json")[1])
        self.assertEqual(doc["code"], "MESH27")
        doc = json.loads(run(contracts, "session", "--now", "2026-12-08 17:30", "--json")[1])
        self.assertEqual(doc["segment"], "halt")

    def test_risk_and_bad_price(self):
        doc = json.loads(run(contracts, "risk", "MNQ", "--side", "buy", "--entry", "21000.25",
                             "--stop", "20980.25", "--qty", "2", "--json")[1])
        self.assertEqual((doc["ticks"], doc["risk_total"]), (80, "80.00"))
        code, _, err = run(contracts, "risk", "MES", "--side", "buy", "--entry", "6000.10", "--stop", "5990")
        self.assertEqual(code, 1)
        self.assertIn("tick grid", err)


if __name__ == "__main__":
    unittest.main()
