"""Phase 1.1: the whole simulated route, end to end on the command line.

risk PASS -> your yes -> ledger -> simulated fill -> positions journal ->
account state -> a closing order (reduce-only) -> realized P&L -> a lost
answer that freezes the account -> recovery. And the routes that must NOT
work: simulating an order nobody approved, a closing order without a
position, real-money mode. Every chart is SYNTHETIC; nothing here is evidence."""

import json
import os
import unittest

import _phase1 as H
from _phase1 import run
import test_phase1_tools as T

prop = H.prop


class SimFlow(unittest.TestCase):
    pass


for _n in ("setUp", "tearDown", "chart", "entry", "exit", "size", "check", "ticket", "through_risk"):
    setattr(SimFlow, _n, getattr(T.Flow, _n))


class Route(SimFlow):
    def ledger(self):
        with open(self.r.path("state", "orders.ledger.jsonl")) as fh:
            rows = [json.loads(x) for x in fh if x.strip()]
        out = {}
        for r in rows:
            out[r["id"]] = r["state"]
        return out

    def state(self, aid):
        return self.r.read(os.path.join("state", "prop", "%s.json" % aid))

    def write_exit(self, qty, side="buy", account="sim-1", intent="close-the-short"):
        o = H.order(account, side=side, qty=str(qty), order_class="simple", intent=intent)
        o["kind"] = "exit"
        self.r.write("orders.json", {"orders": [o]})

    def test_open_then_close_with_real_bookkeeping(self):
        code, res = self.through_risk()
        self.assertEqual(code, 0, res)
        code, out, err = self.ticket("approve", "--index", "1", "--reply", "yes")
        self.assertEqual(code, 0, out + err)
        code, out, err = self.ticket("simulate", "--index", "1", "--price", "20997.50", "--scenario", "normal")
        self.assertEqual(code, 0, out + err)
        # a short sells 1 tick worse: 20997.25
        self.assertIn("filled 10 at 20997.25", out)
        self.assertIn("Costs NOT verified", out)
        self.assertEqual(sorted(self.ledger().values()), ["filled"])
        code, out, _ = run(prop, "--root", self.r.trader, "--now", H.NOW, "positions", "--json")
        pos = json.loads(out)["positions"]["sim-1"]["open"][0]
        self.assertEqual((pos["side"], pos["qty"], pos["avg_price"]), ("sell", 10, "20997.25"))
        # opening costs are booked at once: the base cost form ($1.00 round turn, split in half)
        # is 0.50 per contract x 10 = 5.00
        self.assertEqual(self.state("sim-1")["balance"], "49995.00")

        code, out, _ = run(prop, "--root", self.r.trader, "--now", H.NOW, "mark", "MNQZ26", "--price", "20990.00")
        self.assertEqual(code, 0, out)
        st = self.state("sim-1")
        # 10 x 7.25 points x $2 = 145.00 open
        self.assertEqual((st["open_pnl"], st["equity"]), ("145.00", "50140.00"))
        self.assertEqual(st["peak_equity"], "50140.00")

        self.write_exit(10)
        code, out, err = self.check(now="2026-12-08 10:08")
        self.assertEqual(json.loads(out)["results"][0]["verdict"], "PASS", out)
        code, out, err = self.ticket("approve", "--index", "1", "--reply", "yes", now="2026-12-08 10:08")
        self.assertEqual(code, 0, out + err)
        code, out, err = self.ticket("simulate", "--index", "1", "--price", "20990.00", now="2026-12-08 10:08")
        self.assertEqual(code, 0, out + err)
        # bought back at 20990.25: 10 x 7.00 x $2 = 140.00 realized; closing costs 5.00
        self.assertIn("realized $140.00", out)
        self.assertEqual(self.state("sim-1")["balance"], "50130.00")
        self.assertEqual((self.state("sim-1")["open_pnl"], self.state("sim-1")["open_risk"]), ("0", "0"))
        code, out, _ = run(prop, "--root", self.r.trader, "--now", H.NOW, "positions", "--json")
        self.assertEqual(json.loads(out)["positions"]["sim-1"]["open"], [])

    def test_an_unapproved_order_cannot_be_simulated(self):
        self.through_risk()
        code, _, err = self.ticket("simulate", "--index", "2", "--price", "20997.50")
        self.assertEqual(code, 1)
        self.assertIn("no yes recorded", err)
        self.assertFalse(os.path.exists(self.r.path("state", "positions.journal.jsonl")))

    def test_a_close_without_a_position_never_reaches_the_executor(self):
        self.write_exit(2)
        code, out, _ = self.check()
        res = json.loads(out)["results"][0]
        self.assertEqual(res["verdict"], "BLOCK")
        self.assertIn("reduce-only", " ".join(res["reasons"]))
        code, _, err = self.ticket("approve", "--index", "1", "--reply", "yes")
        self.assertEqual(code, 1)

    def test_lost_answer_freezes_then_recovery(self):
        self.through_risk()
        self.ticket("approve", "--index", "1", "--reply", "yes")
        code, out, err = self.ticket("simulate", "--index", "1", "--price", "20997.50", "--scenario", "lost connection")
        self.assertEqual(code, 0, out + err)
        self.assertIn("FROZEN", out)
        self.assertEqual(sorted(self.ledger().values()), ["submitted"])
        code, out, _ = run(prop, "--root", self.r.trader, "--now", H.NOW, "recover")
        self.assertEqual(code, 1)
        self.assertIn("still FROZEN", out)
        oid = list(self.ledger())[0]
        code, out, err = run(prop, "--root", self.r.trader, "--now", H.NOW, "cancel-lost", oid,
                             "--reason", "simulated: nothing filled")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(sorted(self.ledger().values()), ["cancelled"])
        code, out, _ = run(prop, "--root", self.r.trader, "--now", H.NOW, "recover")
        self.assertEqual(code, 0, out)

    def test_recovery_after_a_crash_between_journal_and_state(self):
        self.through_risk()
        self.ticket("approve", "--index", "1", "--reply", "yes")
        self.ticket("simulate", "--index", "1", "--price", "20997.50")
        after = self.state("sim-1")
        # the crash: the state file is rolled back to before the fill
        before = dict(after, balance="50000", day_pnl="0", journal_seq=0)
        self.r.write(os.path.join("state", "prop", "sim-1.json"), before)
        code, out, _ = run(prop, "--root", self.r.trader, "--now", H.NOW, "recover")
        self.assertEqual(code, 0, out)
        self.assertIn("1 fill(s) re-applied", out)
        self.assertEqual(self.state("sim-1")["balance"], after["balance"])
        run(prop, "--root", self.r.trader, "--now", H.NOW, "recover")                 # twice: no change
        self.assertEqual(self.state("sim-1")["balance"], after["balance"])

    def test_simulating_twice_is_refused(self):
        self.through_risk()
        self.ticket("approve", "--index", "1", "--reply", "yes")
        self.ticket("simulate", "--index", "1", "--price", "20997.50")
        code, _, err = self.ticket("simulate", "--index", "1", "--price", "20997.50")
        self.assertEqual(code, 1)
        self.assertIn("already sent once", err)

    def test_partial_fill_books_only_what_filled(self):
        self.through_risk()
        self.ticket("approve", "--index", "1", "--reply", "yes")
        code, out, err = self.ticket("simulate", "--index", "1", "--price", "20997.50", "--scenario", "partial")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(sorted(self.ledger().values()), ["cancelled"])
        code, out, _ = run(prop, "--root", self.r.trader, "--now", H.NOW, "positions", "--json")
        self.assertEqual(json.loads(out)["positions"]["sim-1"]["open"][0]["qty"], 1)


class LiveIsOff(SimFlow):
    def test_risk_blocks_everything_when_paper_is_false(self):
        self.through_risk()
        cfg = self.r.read("config.json")
        cfg["paper"] = False
        self.r.write("config.json", cfg)
        code, out, _ = self.check()
        res = json.loads(out)
        self.assertEqual(res["pass"], 0)
        self.assertIn("live trading is disabled", res["results"][0]["reasons"][0])
        code, _, err = self.ticket("approve", "--index", "1", "--reply", "yes")
        self.assertEqual(code, 1)
        self.assertIn("live trading is disabled", err)

    def test_the_code_flag_is_off(self):
        from tradercore import safety as SF
        self.assertIs(SF.LIVE_TRADING_ENABLED, False)
        self.assertIsNone(SF.live_refusal({"paper": True}))
        for cfg in ({"paper": False}, {"paper": "true"}, {"paper": 1}):
            self.assertIsNotNone(SF.live_refusal(cfg), cfg)


if __name__ == "__main__":
    unittest.main()
