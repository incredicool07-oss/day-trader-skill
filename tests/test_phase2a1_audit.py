"""Phase 2A.1, block 6: the daily audit (OK / FAIL, automatic at close-day,
incidents on FAIL) and the safe reset of the circuit breaker. Simulation
only; the accounts, orders and fills are made up."""

import datetime
import json
import os
import sys
import unittest

from _load import ROOT
import _phase1 as H
from _phase1 import run
import test_phase11_conservative as TC

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import audit as AU       # noqa: E402
from tradercore import futcheck as FC    # noqa: E402
from tradercore import incidents as INC  # noqa: E402
from tradercore import positions as POS  # noqa: E402
from tradercore import safety as F       # noqa: E402

with open(os.path.join(ROOT, "trader-prop", "profiles", "risk-0.3pct-sim.accounts.json")) as fh:
    B = json.load(fh)
TD = datetime.date(2026, 12, 8)
T = int((H.NOW_UTC - datetime.datetime(1970, 1, 1)).total_seconds())


class Base(TC.RouteBase):
    doc = B

    def audit(self, **kw):
        return AU.run(self.r.accounts, TD, T, **kw)

    def failed(self, **kw):
        return self.audit(**kw)["failed"]

    def p(self, *args):
        return run(H.prop, "--root", self.r.trader, "--now", H.NOW, *args)

    def incidents(self):
        return INC.IncidentLog.for_state(self.r.path("state")).rows()


class Audit(Base):
    def test_a_clean_day_on_profile_b_is_ok_and_written(self):
        rep = self.audit()
        self.assertEqual(rep["result"], "OK", [c for c in rep["checks"] if not c["ok"]])
        with open(rep["path"]) as fh:
            saved = json.load(fh)
        self.assertEqual(saved["sha256"], F.sha256_of({k: v for k, v in saved.items() if k != "sha256"}))
        self.assertTrue(rep["path"].endswith(os.path.join("audits", "2026-12-08.json")))
        ids = [c["id"] for c in rep["checks"]]
        for cid in ("live_mode_off", "profile_b", "ledger_chain", "journal_chain", "incident_chain",
                    "frozen_orders", "reconciliation", "open_positions", "account_limits", "guards",
                    "open_incidents", "calendar", "quarantine"):
            self.assertIn(cid, ids)
        self.assertEqual(self.incidents(), [])

    def test_any_other_limits_fail(self):
        doc = json.loads(json.dumps(B))
        doc["accounts"][0]["daily_loss_limit"] = "300"
        self.r.write("accounts.json", doc)
        self.assertEqual(self.failed(), ["profile_b"])
        doc = json.loads(json.dumps(B))
        doc["accounts"][1]["risk_policy"]["max_risk_usd_per_trade"] = "100"
        doc["portfolio_limits"]["max_joint_day_loss_usd"] = "900"
        self.r.write("accounts.json", doc)
        rep = self.audit()
        self.assertEqual(rep["failed"], ["profile_b"])
        detail = [c for c in rep["checks"] if c["id"] == "profile_b"][0]["detail"]
        self.assertIn("max_risk_usd_per_trade is 100", detail)
        self.assertIn("joint day loss 900", detail)
        self.assertEqual(self.incidents()[-1]["code"], "audit_fail")
        self.assertEqual(self.incidents()[-1]["severity"], "warning")

    def test_a_frozen_order_fails(self):
        led = F.OrderLedger(self.r.path("state", "orders.ledger.jsonl"))
        row = led.propose(FC.ledger_order(H.order(), "2026-12-08"), T, kind="entry")
        led.transition(row["id"], "submitted", T)
        self.assertIn("frozen_orders", self.failed())

    def test_an_edited_ledger_is_critical(self):
        led = F.OrderLedger(self.r.path("state", "orders.ledger.jsonl"))
        led.propose(FC.ledger_order(H.order(), "2026-12-08"), T, kind="entry")
        path = self.r.path("state", "orders.ledger.jsonl")
        with open(path) as fh:
            text = fh.read()
        with open(path, "w") as fh:
            fh.write(text.replace('"qty":2', '"qty":3', 1))
        self.assertIn("ledger_chain", self.failed())
        self.assertEqual(self.incidents()[-1]["severity"], "critical")
        self.assertTrue(F.CircuitBreaker(self.r.path("state", "breaker.json")).tripped())

    def test_a_position_left_open_fails(self):
        self.book.record(POS.fill_event("sim-1", "tc-1", "MNQZ26", "buy", 1, "21000.00", "open", "2026-12-08", T,
                                        stop="20990.00"))
        failed = self.failed()
        self.assertIn("open_positions", failed)
        self.assertIn("reconciliation", failed)          # the state did not apply that fill

    def test_limits_broken_fail(self):
        path = self.r.path("state", "prop", "sim-2.json")
        with open(path) as fh:
            st = json.load(fh)
        st.update(trade_date="2026-12-08", day_pnl="-160.00", week="2026-W50", week_pnl="-160.00")
        with open(path, "w") as fh:
            json.dump(st, fh)
        rep = self.audit()
        self.assertEqual(rep["failed"], ["account_limits"])
        detail = [c for c in rep["checks"] if c["id"] == "account_limits"][0]["detail"]
        self.assertIn("over the daily limit 150", detail)
        self.assertIn("over the weekly limit 150", detail)

    def test_guards_incidents_and_calendar(self):
        F.KillSwitch(self.r.path("state", "killswitch.json")).engage("test", T)
        self.assertEqual(self.failed(record=False), ["guards"])
        F.KillSwitch(self.r.path("state", "killswitch.json")).release("test over", T)
        log = INC.IncidentLog.for_state(self.r.path("state"))
        log.record("execution", "no_answer", "error", "made up", T)
        self.assertEqual(self.failed(record=False), ["open_incidents"])
        log.resolve(1, "checked: nothing filled", T)
        self.assertEqual(self.failed(record=False), [])
        self.r.write("calendar.json", H.test_calendar(end="2026-12-08"))
        self.assertEqual(self.failed(record=False), ["calendar"])

    def test_dry_run_writes_nothing(self):
        F.KillSwitch(self.r.path("state", "killswitch.json")).engage("test", T)
        code, out, _ = self.p("audit", "--date", "2026-12-08", "--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("FAIL guards", out.replace("  ", " ").replace("  ", " "))
        self.assertFalse(os.path.exists(self.r.path("state", "audits")))
        self.assertEqual(self.incidents(), [])

    def test_close_day_runs_the_audit(self):
        code, out, err = self.p("close-day", "--date", "2026-12-08")
        self.assertEqual(code, 0, err)
        self.assertIn("daily audit 2026-12-08: OK", out)
        self.assertTrue(os.path.exists(self.r.path("state", "audits", "2026-12-08.json")))
        code, out, _ = self.p("audit", "--date", "2026-12-08", "--json")
        self.assertEqual((code, json.loads(out)["result"]), (0, "OK"))


class BreakerReset(Base):
    def trip(self):
        log = INC.IncidentLog.for_state(self.r.path("state"))
        for i in range(3):
            log.record("execution", "rejected", "error", "made up %d" % i, T)
        self.assertTrue(F.CircuitBreaker(self.r.path("state", "breaker.json")).tripped())
        return log

    def test_refused_while_incidents_are_open(self):
        self.trip()
        code, _, err = self.p("breaker", "reset", "--reason", "looked at it")
        self.assertEqual(code, 1)
        self.assertIn("NOT reset", err)
        self.assertIn("open_incidents", err)
        self.assertTrue(F.CircuitBreaker(self.r.path("state", "breaker.json")).tripped())

    def test_allowed_once_everything_is_resolved(self):
        log = self.trip()
        for seq in (1, 2, 3):
            log.resolve(seq, "checked the simulated venue", T)
        code, _, err = self.p("breaker", "reset", "--reason", "")
        self.assertEqual(code, 1)
        code, out, err = self.p("breaker", "reset", "--reason", "three rejections checked and resolved")
        self.assertEqual(code, 0, err)
        self.assertIn("not tripped", out)
        self.assertEqual(self.incidents()[-1]["code"], "breaker_reset")
        self.assertEqual(self.p("breaker", "reset", "--reason", "again")[0], 1)      # not tripped

    def test_refused_when_a_chain_is_broken(self):
        log = self.trip()
        for seq in (1, 2, 3):
            log.resolve(seq, "checked", T)
        F.OrderLedger(self.r.path("state", "orders.ledger.jsonl")).propose(FC.ledger_order(H.order(), "2026-12-08"), T, kind="entry")
        path = self.r.path("state", "orders.ledger.jsonl")
        with open(path, "a") as fh:
            fh.write('{"id": "forged"}\n')
        with self.assertRaises(F.SafetyError):
            AU.breaker_reset(self.r.accounts, "trust me", T)


class Mandatory(unittest.TestCase):
    """Block 7: the conditions that must hold at the end of Phase 2A.1."""

    def test_live_trading_is_off(self):
        self.assertIs(F.LIVE_TRADING_ENABLED, False)

    def test_profile_b_is_active_with_its_limits(self):
        with open(os.path.join(ROOT, "trader", "accounts.json")) as fh:
            active = json.load(fh)
        self.assertEqual(active, B)
        self.assertEqual(AU._profile_b(active, B), [])
        for a in active["accounts"]:
            self.assertEqual((a["risk_policy"]["max_risk_usd_per_trade"], a["daily_loss_limit"],
                              a["weekly_loss_limit"], a["max_trades_per_day"]), ("75", "150", "150", 2))
        self.assertEqual(len(active["accounts"]), 3)

    def test_the_calendar_template_lists_no_date(self):
        with open(os.path.join(ROOT, "trader-prop", "calendar", "economic-calendar.template.json")) as fh:
            t = json.load(fh)
        self.assertEqual((t["events"], t["coverage"]), ([], []))


if __name__ == "__main__":
    unittest.main()
