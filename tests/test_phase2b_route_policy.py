"""Phase 2B: cost_model is for EXPLORATORY backtests only. On the simulated
route a new entry always needs the signal's bid/ask facts; closing orders
that reduce risk keep working, whatever the configured policy, and stay
reduce-only. Every chart is SYNTHETIC; nothing here is evidence."""

import json
import os
import unittest

import _phase1 as H
from _phase1 import run
import test_phase11_simflow as SF
import test_phase2a1_backtest as TB

prop = H.prop


class RoutePolicy(SF.SimFlow):
    ledger, state, write_exit = SF.Route.ledger, SF.Route.state, SF.Route.write_exit

    def set_policy(self, policy):
        cfg = self.r.read("config.json")
        cfg["futures"] = {"market_checks_without_quotes": policy}
        self.r.write("config.json", cfg)

    def results(self, now=H.NOW):
        code, out, err = self.check(now=now)
        return json.loads(out)["results"]

    def open_short(self):
        code, res = self.through_risk()
        self.assertEqual(code, 0, res)
        self.ticket("approve", "--index", "1", "--reply", "yes")
        code, out, err = self.ticket("simulate", "--index", "1", "--price", "20997.50", "--scenario", "normal")
        self.assertEqual(code, 0, out + err)
        self.assertIn("filled 10 at 20997.25", out)

    def test_an_entry_without_quotes_is_blocked(self):
        for step in (self.entry, lambda: self.exit(quotes=False), self.size):
            code, out, err = step()
            self.assertEqual(code, 0, out + err)
        for r in self.results():
            self.assertEqual(r["verdict"], "BLOCK")
            self.assertIn("spread: no bid/ask quotes with the signal: the spread is unknown", r["reasons"])

    def test_cost_model_in_the_config_blocks_entries_even_with_quotes(self):
        self.set_policy("cost_model")
        code, res = self.through_risk()
        self.assertEqual(code, 1)
        for r in res["results"]:
            self.assertEqual(r["verdict"], "BLOCK")
            self.assertTrue(any("allowed only in exploratory backtests" in x for x in r["reasons"]), r["reasons"])
            spread = [c for c in r["gate"]["signal_checks"] if c["id"] == "spread"][0]
            self.assertTrue(spread["ok"])              # the quotes were fine: the policy alone blocks

    def test_closing_orders_still_work_with_cost_model_set(self):
        self.open_short()
        self.set_policy("cost_model")
        self.write_exit(10)
        r = self.results(now="2026-12-08 10:08")[0]
        self.assertEqual(r["verdict"], "PASS", r)
        self.assertFalse(any("spread" in x for x in r["reasons"]))
        self.ticket("approve", "--index", "1", "--reply", "yes", now="2026-12-08 10:08")
        code, out, err = self.ticket("simulate", "--index", "1", "--price", "20990.00", now="2026-12-08 10:08")
        self.assertEqual(code, 0, out + err)
        self.assertIn("realized $140.00", out)
        code, out, _ = run(prop, "--root", self.r.trader, "--now", H.NOW, "positions", "--json")
        self.assertEqual(json.loads(out)["positions"]["sim-1"]["open"], [])

    def test_a_close_stays_reduce_only(self):
        self.open_short()
        self.set_policy("cost_model")
        self.write_exit(11)                                    # more than the 10 held
        r = self.results(now="2026-12-08 10:08")[0]
        self.assertEqual(r["verdict"], "BLOCK")
        self.assertIn("reduce-only", " ".join(r["reasons"]))
        self.write_exit(5, side="sell")                        # same side: it would add to the short
        r = self.results(now="2026-12-08 10:08")[0]
        self.assertEqual(r["verdict"], "BLOCK")
        self.write_exit(4)                                     # a partial close reduces risk: allowed
        self.assertEqual(self.results(now="2026-12-08 10:08")[0]["verdict"], "PASS")

    def test_a_close_needs_no_quotes(self):
        self.open_short()
        self.write_exit(10)
        r = self.results(now="2026-12-08 10:08")[0]
        self.assertEqual(r["verdict"], "PASS", r)
        self.assertNotIn("signal_checks", r.get("gate") or {})


class Estimates(unittest.TestCase):
    def test_exploratory_results_are_labelled_estimates_down_to_compare(self):
        r = H.Root()
        try:
            rows = [dict(b, **{k: str(b[k]) for k in ("open", "high", "low", "close")}) for b in TB.history(50)]
            bars = r.write("bars.json", {"schema": "tradercore.records/1", "provenance": {"kind": "synthetic",
                                         "source": "made up"}, "bars": rows})
            out = r.path("trades.json")
            code, o, err = run(prop, "--root", r.trader, "backtest", "--bars", bars, "--root-symbol", "MNQ",
                               "--allow-synthetic", "--policy", "cost_model", "--out", out)
            self.assertEqual(code, 0, o + err)
            self.assertIn("EXPLORATORY ESTIMATE", o)
            doc = r.read("trades.json")
            self.assertTrue(doc["estimate"])
            self.assertIn("estimates, not a final result", doc["exploratory"])
            # compare refuses synthetic trades, so the SAME made-up trades are relabelled for this check only:
            # it tests that the estimate label reaches compare, not any result
            doc["provenance"] = dict(doc["provenance"], kind="historical", source="test fixture (made up)")
            doc["evidence"] = True
            doc.pop("label", None)
            r.write("trades.json", doc)
            code, o, err = run(prop, "--root", r.trader, "compare", "--trades", out, "--profile", r.accounts,
                               "--profile", os.path.join(H.ROOT, "trader-prop", "accounts.example.json"),
                               "--paths", "200", "--json")
            self.assertTrue(json.loads(o)["estimate"], err)
            code, o, err = run(prop, "--root", r.trader, "backtest", "--bars", bars, "--root-symbol", "MNQ",
                               "--allow-synthetic", "--out", out)
            self.assertNotIn("estimate", r.read("trades.json"))
        finally:
            r.close()


if __name__ == "__main__":
    unittest.main()
