"""Phase 0: tradercore.safety, errors, disconnections and duplicate orders."""

import json
import os
import shutil
import sys
import tempfile
import unittest

from _load import ROOT

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import safety as F  # noqa: E402

ORDER = {"account": "sim-1", "trade_date": "2026-12-08", "symbol": "MNQZ26", "side": "buy", "qty": 2,
         "type": "market", "entry": "21000.25", "stop": "20990.25", "target": "21020.25", "intent": "orb-1"}


class Tmp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def p(self, name):
        return os.path.join(self.dir, name)


class Files(Tmp):
    def test_atomic_write_and_read(self):
        F.atomic_write_json(self.p("a/s.json"), {"x": "1.25"})
        self.assertEqual(F.read_json(self.p("a/s.json")), {"x": "1.25"})
        self.assertEqual([f for f in os.listdir(self.p("a")) if ".tmp-" in f], [])

    def test_damaged_state_is_never_reset(self):
        with open(self.p("s.json"), "w") as fh:
            fh.write('{"balance": "500')
        with self.assertRaises(F.StateError):
            F.read_json(self.p("s.json"), default={})
        with open(self.p("s.json")) as fh:
            self.assertEqual(fh.read(), '{"balance": "500')

    def test_missing_file_without_default(self):
        with self.assertRaises(F.StateError):
            F.read_json(self.p("none.json"))


class Locks(Tmp):
    def test_one_writer_at_a_time(self):
        lock = self.p("x.lock")
        with F.FileLock(lock, 1000):
            with self.assertRaises(F.LockError):
                with F.FileLock(lock, 1001):
                    pass
        with F.FileLock(lock, 1002):
            pass
        self.assertFalse(os.path.exists(lock))

    def test_stale_lock_is_reported_not_broken(self):
        lock = self.p("x.lock")
        with open(lock, "w") as fh:
            json.dump({"pid": 1, "at": 1000}, fh)
        with self.assertRaises(F.LockError) as cm:
            with F.FileLock(lock, 5000, stale_after=300):
                pass
        self.assertIn("delete it by hand", str(cm.exception))
        self.assertTrue(os.path.exists(lock))


class Ids(unittest.TestCase):
    def test_same_order_same_id_whatever_the_spelling(self):
        a = F.order_id(ORDER)
        b = F.order_id(dict(ORDER, entry="21000.250", qty="2"))
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("tc-"))

    def test_different_account_day_or_intent_differs(self):
        a = F.order_id(ORDER)
        for change in ({"account": "sim-2"}, {"trade_date": "2026-12-09"}, {"intent": "orb-2"}, {"qty": 3}):
            self.assertNotEqual(a, F.order_id(dict(ORDER, **change)), change)

    def test_incomplete_order(self):
        with self.assertRaises(F.SafetyError):
            F.order_id(dict(ORDER, account=""))


class Ledger(Tmp):
    def setUp(self):
        Tmp.setUp(self)
        self.led = F.OrderLedger(self.p("orders.jsonl"))

    def test_duplicate_is_refused(self):
        self.led.propose(ORDER, 100)
        with self.assertRaises(F.DuplicateOrder):
            self.led.propose(dict(ORDER, entry="21000.2500"), 101)

    def test_submitted_order_freezes_only_its_account(self):
        oid = self.led.propose(ORDER, 100)["id"]
        self.led.transition(oid, "submitted", 101)
        with self.assertRaises(F.FrozenAccount):
            self.led.propose(dict(ORDER, intent="orb-2"), 102)
        self.led.propose(dict(ORDER, account="sim-2"), 102)   # other accounts are independent

    def test_disconnection_becomes_unknown_and_stays_frozen(self):
        oid = self.led.propose(ORDER, 100)["id"]
        self.led.transition(oid, "submitted", 101)
        self.assertEqual(self.led.expire_submitted(120, 30), [])     # 19 s, still waiting
        self.assertEqual(self.led.expire_submitted(140, 30), [oid])  # 39 s, no answer
        self.assertEqual(self.led.states()[oid]["state"], "unknown")
        self.assertEqual(self.led.frozen("sim-1"), [oid])
        self.led.transition(oid, "filled", 200, note="confirmed on the broker", broker_id="B-1")
        self.assertEqual(self.led.frozen("sim-1"), [])
        self.led.propose(dict(ORDER, intent="orb-2"), 201)

    def test_illegal_transitions(self):
        oid = self.led.propose(ORDER, 100)["id"]
        with self.assertRaises(F.SafetyError):
            self.led.transition(oid, "filled", 101)          # never submitted
        self.led.transition(oid, "declined", 101)
        with self.assertRaises(F.SafetyError):
            self.led.transition(oid, "submitted", 102)       # final state
        with self.assertRaises(F.SafetyError):
            self.led.transition("tc-nope", "submitted", 102)

    def test_edited_ledger_is_detected(self):
        oid = self.led.propose(ORDER, 100)["id"]
        self.led.transition(oid, "submitted", 101)
        self.led.transition(oid, "acknowledged", 102)
        with open(self.led.path) as fh:
            lines = fh.readlines()
        with open(self.led.path, "w") as fh:
            fh.writelines([lines[0], lines[2]])               # a line removed
        with self.assertRaises(F.StateError):
            self.led.states()

    def test_altered_line_is_detected(self):
        self.led.propose(ORDER, 100)
        with open(self.led.path) as fh:
            text = fh.read()
        with open(self.led.path, "w") as fh:
            fh.write(text.replace('"qty":2', '"qty":20'))
        with self.assertRaises(F.StateError):
            self.led.states()


class Breakers(Tmp):
    def test_circuit_breaker(self):
        cb = F.CircuitBreaker(self.p("cb.json"), max_errors=3)
        cb.record_error("timeout", 1)
        cb.record_error("timeout", 2)
        cb.record_success()                                   # resets before tripping
        self.assertEqual(cb.state()["errors"], 0)
        for t in (3, 4, 5):
            cb.record_error("timeout", t)
        self.assertTrue(cb.tripped())
        cb.record_success()                                   # one success does not undo a trip
        self.assertTrue(cb.tripped())
        with self.assertRaises(F.SafetyError):
            cb.reset("", 6)
        cb.reset("feed checked by hand", 6)
        self.assertFalse(cb.tripped())

    def test_kill_switch(self):
        ks = F.KillSwitch(self.p("ks.json"))
        self.assertFalse(ks.active())
        ks.engage("feed down", 1)
        self.assertTrue(ks.active())
        with self.assertRaises(F.SafetyError):
            ks.release("  ", 2)
        ks.release("feed back", 2)
        self.assertFalse(ks.active())


if __name__ == "__main__":
    unittest.main()
