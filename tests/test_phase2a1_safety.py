"""Phase 2A.1, block 1: the incident log feeds the circuit breaker; a tripped
breaker or the kill switch blocks new entries but never an exit that reduces
a position. Every chart is SYNTHETIC; nothing here is evidence."""

import json
import os
import shutil
import sys
import tempfile
import unittest

from _load import ROOT
import _phase1 as H
from _phase1 import run
import test_phase11_simflow as SF

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import incidents as INC  # noqa: E402
from tradercore import safety as F       # noqa: E402

prop = H.prop


class Log(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.log = INC.IncidentLog.for_state(self.dir)
        self.breaker = F.CircuitBreaker(os.path.join(self.dir, "breaker.json"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_three_errors_trip_the_breaker(self):
        for k in range(2):
            self.log.record("execution", "rejected", "error", "x", 100 + k)
            self.assertFalse(self.breaker.tripped())
        self.log.record("execution", "rejected", "error", "x", 103)
        self.assertTrue(self.breaker.tripped())

    def test_info_and_warning_only_log(self):
        self.log.record("data", "rejected_file", "warning", "x", 1)
        self.log.record("execution", "recheck_cancelled", "info", "x", 2)
        self.assertFalse(self.breaker.tripped())
        self.assertEqual(len(self.log.rows()), 2)
        self.assertEqual(self.log.open(), [])

    def test_a_critical_fault_trips_at_once(self):
        row = self.log.record("execution", "state_damaged", "critical", "ledger chain broken", 5)
        self.assertTrue(self.breaker.tripped())
        self.assertTrue(row["breaker"]["tripped"])
        self.assertEqual([r["seq"] for r in self.log.open()], [1])

    def test_resolve_needs_a_reason_and_happens_once(self):
        self.log.record("execution", "no_answer", "error", "x", 1)
        with self.assertRaises(F.SafetyError):
            self.log.resolve(1, " ", 2)
        self.log.resolve(1, "checked: nothing filled", 2)
        self.assertEqual(self.log.open(), [])
        with self.assertRaises(F.SafetyError):
            self.log.resolve(1, "again", 3)
        with self.assertRaises(F.SafetyError):
            self.log.record("x", "y", "fatal", "bad severity", 4)

    def test_an_edited_log_is_detected_and_trips(self):
        self.log.record("execution", "rejected", "warning", "x", 1)
        with open(self.log.path) as fh:
            text = fh.read()
        with open(self.log.path, "w") as fh:
            fh.write(text.replace('"warning"', '"info"'))
        with self.assertRaises(F.StateError):
            self.log.rows()
        with self.assertRaises(F.StateError):
            self.log.record("execution", "rejected", "info", "y", 2)
        self.assertTrue(self.breaker.tripped())


class Route(SF.Route):
    def breaker(self):
        return F.CircuitBreaker(self.r.path("state", "breaker.json"))

    def incidents(self):
        return INC.IncidentLog(self.r.path("state", "incidents.jsonl")).rows()

    def open_short(self):
        code, res = self.through_risk()
        self.assertEqual(code, 0, res)
        self.ticket("approve", "--index", "1", "--reply", "yes")
        code, out, err = self.ticket("simulate", "--index", "1", "--price", "20997.50")
        self.assertEqual(code, 0, out + err)

    def test_a_tripped_breaker_blocks_entries_but_lets_the_exit_out(self):
        self.open_short()
        self.breaker().trip("test: critical fault", 1)
        self.write_exit(10)
        code, out, _ = self.check(now="2026-12-08 10:08")
        self.assertEqual(json.loads(out)["results"][0]["verdict"], "PASS", out)
        code, out, err = self.ticket("approve", "--index", "1", "--reply", "yes", now="2026-12-08 10:08")
        self.assertEqual(code, 0, out + err)
        code, out, err = self.ticket("simulate", "--index", "1", "--price", "20990.00", now="2026-12-08 10:08")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.state("sim-1")["open_risk"], "0")
        # a new entry is blocked by the risk manager and by the broker's ledger
        self.r.write("orders.json", {"orders": [H.order("sim-2", qty="1", intent="new")]})
        code, out, _ = self.check(now="2026-12-08 10:09")
        res = json.loads(out)["results"][0]
        self.assertEqual(res["verdict"], "BLOCK")
        self.assertIn("circuit breaker", " ".join(res["reasons"]))

    def test_the_kill_switch_lets_the_exit_out_too(self):
        self.open_short()
        run(prop, "--root", self.r.trader, "--now", H.NOW, "kill", "on", "--reason", "test")
        self.write_exit(10)
        self.check(now="2026-12-08 10:08")
        code, out, err = self.ticket("approve", "--index", "1", "--reply", "yes", now="2026-12-08 10:08")
        self.assertEqual(code, 0, out + err)

    def test_a_lost_answer_is_an_error_incident(self):
        code, res = self.through_risk()
        self.ticket("approve", "--index", "1", "--reply", "yes")
        self.ticket("simulate", "--index", "1", "--price", "20997.50", "--scenario", "lost connection")
        rows = self.incidents()
        self.assertEqual([(r["code"], r["severity"]) for r in rows], [("no_answer", "error")])
        self.assertEqual(self.breaker().state()["errors"], 1)

    def test_a_rejection_is_an_error_and_the_third_error_trips(self):
        code, res = self.through_risk()
        self.ticket("approve", "--index", "1", "--reply", "yes")
        self.breaker().record_error("earlier", 1)        # two earlier errors, then one rejection
        self.breaker().record_error("earlier", 2)
        self.assertFalse(self.breaker().tripped())
        self.ticket("simulate", "--index", "1", "--price", "20997.50", "--scenario", "rejected")
        self.assertEqual(self.incidents()[-1]["code"], "rejected")
        self.assertTrue(self.breaker().tripped())

    def test_a_damaged_ledger_is_critical(self):
        code, res = self.through_risk()
        self.ticket("approve", "--index", "1", "--reply", "yes")
        path = self.r.path("state", "orders.ledger.jsonl")
        with open(path) as fh:
            text = fh.read()
        with open(path, "w") as fh:
            fh.write(text.replace('"proposed"', '"filled"'))
        code, _, err = self.ticket("simulate", "--index", "1", "--price", "20997.50")
        self.assertEqual(code, 1)
        self.assertTrue(self.breaker().tripped())
        self.assertEqual(self.incidents()[-1]["severity"], "critical")

    def test_an_order_lost_after_a_timeout_is_an_error(self):
        code, res = self.through_risk()
        self.ticket("approve", "--index", "1", "--reply", "yes")
        led = F.OrderLedger(self.r.path("state", "orders.ledger.jsonl"))
        oid = list(led.states())[0]
        led.transition(oid, "submitted", 1796740000)
        run(prop, "--root", self.r.trader, "--now", "2026-12-08 11:00", "ledger", "--expire", "60")
        self.assertEqual(self.incidents()[-1]["code"], "order_lost")

    def test_incidents_cli(self):
        INC.IncidentLog.for_state(self.r.path("state")).record("execution", "rejected", "error", "x", 1)
        code, out, _ = run(prop, "--root", self.r.trader, "--now", H.NOW, "incidents")
        self.assertEqual(code, 1)
        self.assertIn("1 open", out)
        code, _, err = run(prop, "--root", self.r.trader, "--now", H.NOW, "incidents", "--resolve", "1")
        self.assertEqual(code, 1)
        code, out, _ = run(prop, "--root", self.r.trader, "--now", H.NOW, "incidents", "--resolve", "1",
                           "--reason", "checked")
        self.assertEqual(code, 0, out)
        self.assertIn("0 open", out)


if __name__ == "__main__":
    unittest.main()
