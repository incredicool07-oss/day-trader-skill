"""Phase 1.1 audit: no route around the risk manager, real money stays off,
and the data checks cannot be switched off. Static checks read the source;
the others run the tools in a temporary folder."""

import json
import os
import re
import sys
import unittest

from _load import ROOT, load
import _phase1 as H
import test_phase1_tools as T

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import safety as SF  # noqa: E402

entry = load("trader-entry", "entry")


def sources():
    for top in sorted(os.listdir(ROOT)):
        d = os.path.join(ROOT, top)
        if not (top.startswith("trader") and os.path.isdir(d)):
            continue
        for base, dirs, files in os.walk(d):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            for f in files:
                if f.endswith(".py"):
                    p = os.path.join(base, f)
                    with open(p, encoding="utf-8") as fh:
                        yield os.path.relpath(p, ROOT), fh.read()


class Static(unittest.TestCase):
    def where(self, pattern):
        return sorted(rel for rel, src in sources() if re.search(pattern, src))

    def test_only_the_broker_writes_new_orders_to_the_ledger(self):
        # propose() is called in one place: trader-broker approve, after the yes AND a fresh risk PASS
        self.assertEqual(self.where(r"\.propose\("), [os.path.join("trader-broker", "ticket.py")])

    def test_only_the_simulator_moves_orders_and_writes_fills(self):
        allowed = {os.path.join("trader-core", "tradercore", "simrun.py"),
                   os.path.join("trader-core", "tradercore", "safety.py")}
        self.assertTrue(set(self.where(r"\.transition\(")) <= allowed)
        writers = set(self.where(r"\.record\(\s*ev|positions\"\]\.record\("))
        self.assertTrue(writers <= {os.path.join("trader-core", "tradercore", "simrun.py")}, writers)

    def test_live_flag_is_never_turned_on(self):
        hits = self.where(r"LIVE_TRADING_ENABLED\s*=\s*True")
        self.assertEqual(hits, [])
        self.assertIs(SF.LIVE_TRADING_ENABLED, False)

    def test_no_key_values_in_the_code(self):
        for rel, src in sources():
            for bad in (r"APCA_API_SECRET_KEY\s*=\s*['\"]\w", r"DATABENTO_API_KEY\s*=\s*['\"]\w",
                        r"\bdb-[A-Za-z0-9]{20,}", r"\bPK[A-Z0-9]{16,}"):
                self.assertNotRegex(src, bad, rel)

    def test_no_route_reads_a_key_from_the_environment(self):
        self.assertEqual(self.where(r"os\.environ\[|os\.getenv\(|environ\.get\(\s*['\"](APCA|DATABENTO)"), [])


class Approval(unittest.TestCase):
    def setUp(self):
        T.Flow.setUp(self)

    def tearDown(self):
        T.Flow.tearDown(self)

    chart = T.Flow.chart
    entry = T.Flow.entry
    exit = T.Flow.exit
    size = T.Flow.size
    check = T.Flow.check
    ticket = T.Flow.ticket
    through_risk = T.Flow.through_risk

    def test_a_hand_edited_pass_is_not_enough(self):
        for step in (self.entry, self.exit, self.size):
            step()
        orders = self.r.read("orders.json")
        orders["orders"][0]["qty"] = "500"                       # far over every limit
        self.r.write("orders.json", orders)
        fp = T.broker.fingerprint(orders["orders"][0])
        forged = {"date": "2026-12-08", "results": [{"index": 1, "fingerprint": fp, "verdict": "PASS", "asset": "future",
                               "trade_date": "2026-12-08", "reasons": []}]}
        self.r.write(os.path.join("state", "risk.json"), forged)
        code, out, err = self.ticket("approve", "--index", "1", "--reply", "yes")
        self.assertEqual(code, 1, out)
        self.assertIn("re-checked", err)
        self.assertFalse(os.path.exists(self.r.path("state", "orders.ledger.jsonl")))

    def test_no_risk_file_no_approval(self):
        for step in (self.entry, self.exit, self.size):
            step()
        code, _, err = self.ticket("approve", "--index", "1", "--reply", "yes")
        self.assertEqual(code, 1)
        self.assertIn("not ready", err)


class DataChecksStayOn(unittest.TestCase):
    def test_evaluate_refuses_to_skip_validation(self):
        import datetime
        with self.assertRaises(entry.EntryError):
            entry.evaluate({"chart": {"result": []}}, datetime.datetime(2026, 12, 8, 15, 0), check_data=False)

    def test_a_series_that_stops_early_blocks_the_signal(self):
        import test_entry as TE
        d = TE.doc()
        r = d["chart"]["result"][0]
        keep = [i for i, t in enumerate(r["timestamp"]) if t < TE.OPEN_TS + 1800]      # bars to 9:55 only
        r["timestamp"] = [r["timestamp"][i] for i in keep]
        q = r["indicators"]["quote"][0]
        for k in q:
            q[k] = [q[k][i] for i in keep]
        for mode in ("replay", "live"):
            res = entry.evaluate(TE.chart(d), TE.ny("2026-10-19 10:30"), data_mode=mode)
            self.assertEqual(res["status"], "incomplete-data", mode)
            self.assertIn("first at 10:00", res["reason"])

    def test_stale_live_data_blocks_the_signal(self):
        import test_entry as TE
        d = TE.full_day(TE.doc())
        d["chart"]["result"][0]["meta"]["regularMarketTime"] = TE.OPEN_TS + 1800       # last trade 10:00
        res = entry.evaluate(TE.chart(d), TE.ny("2026-10-19 10:30"), data_mode="live")
        self.assertEqual(res["status"], "stale-data")
        self.assertIn("1800 s old", res["reason"])
        ok = entry.evaluate(TE.chart(d), TE.ny("2026-10-19 10:30"), data_mode="replay")
        self.assertNotEqual(ok["status"], "stale-data")                                # a replay has no "now" feed

    def test_accounts_file_must_say_simulation(self):
        r = H.Root()
        try:
            doc = r.read("accounts.json")
            doc["mode"] = "live"
            r.write("accounts.json", doc)
            with self.assertRaises(Exception):
                r.ctx()
        finally:
            r.close()


class Verification(unittest.TestCase):
    def test_nothing_claims_to_be_verified(self):
        from tradercore import verification as V
        self.assertEqual([k for k, f in V.FACTS.items() if f["status"] == "verified"], [])
        for k in ("spec.MNQ", "spec.MES", "hours.globex", "hours.holidays", "expiry", "fees.exchange"):
            self.assertEqual(V.status(k), "pending", k)
            self.assertIn("cmegroup.com", V.FACTS[k]["check"])
        self.assertEqual(V.status("roll"), "convention")

    def test_contracts_verify_command(self):
        contracts = load("trader-contracts", "contracts")
        code, out, _ = H.run(contracts, "verify")
        self.assertEqual(code, 1)                      # pending facts: not a clean bill
        self.assertIn("PENDING", out)
        self.assertIn("Nothing here was verified from memory", out)

    def test_specs_match_the_user_reference_but_stay_pending(self):
        from tradercore import contracts as C
        from tradercore import verification as V
        rows = V.compare_reference(C.SPECS)
        self.assertEqual(len(rows), 16)
        self.assertTrue(all(r["match"] for r in rows), [r for r in rows if not r["match"]])
        for root in ("MNQ", "MES", "NQ", "ES"):
            self.assertEqual(V.status("spec." + root), "pending")

    def test_a_different_reference_is_reported(self):
        from tradercore import contracts as C
        from tradercore import verification as V
        saved = V.USER_REFERENCE["specs"]["MES"]["tick_value"]
        try:
            V.USER_REFERENCE["specs"]["MES"]["tick_value"] = "1.50"
            bad = [r for r in V.compare_reference(C.SPECS) if not r["match"]]
            self.assertEqual({(r["root"], r["field"]) for r in bad}, {("MES", "tick_value"), ("MES", "tick x multiplier")})
        finally:
            V.USER_REFERENCE["specs"]["MES"]["tick_value"] = saved

    def test_holidays_stay_refused(self):
        from tradercore import session as S
        import datetime
        info = S.session_info(datetime.datetime(2026, 12, 25, 15, 0))
        self.assertFalse(info["tradable"])


if __name__ == "__main__":
    unittest.main()
