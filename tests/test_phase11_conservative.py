"""Phase 1.1: the conservative simulation profile, limit by limit, on every
simulated route: sizing (tradercore.risk / prop.py size), the risk check
(trader-risk), the approval (trader-broker re-checks) and the execution
(trader-broker simulate re-checks). Prices are made up; costs are the
profile's PLACEHOLDERS (MNQ $5.04 a round turn with 2 slippage ticks a side,
MES $9.54)."""

import json
import os
import sys
import unittest

from _load import ROOT, load
import _phase1 as H
from _phase1 import run

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import futcheck as FC  # noqa: E402
from tradercore import positions as POS  # noqa: E402
from tradercore import propctx as PC  # noqa: E402
from tradercore import risk as R  # noqa: E402

PROFILE = os.path.join(ROOT, "trader-prop", "profiles", "conservative-sim.accounts.json")
with open(PROFILE, encoding="utf-8") as fh:
    DOC = json.load(fh)
RULES = DOC["accounts"][0]
TD = "2026-12-08"                       # a Tuesday, ISO week 2026-W50
risk_tool = load("trader-risk", "check")
broker_tool = load("trader-broker", "ticket")


def size(state, stop="20996.00", symbol="MNQZ26", entry="21000.00", td=TD):
    return R.size(RULES, state, symbol, "buy", entry, stop, trade_date=td)


def lose(state, pnl, td=TD):
    return R.record_pnl(RULES, state, pnl, td)


class Profile(unittest.TestCase):
    def test_the_file_says_what_it_is(self):
        self.assertEqual(DOC["mode"], "simulation")
        self.assertEqual([a["id"] for a in DOC["accounts"]], ["sim-1", "sim-2", "sim-3"])
        for a in DOC["accounts"]:
            R.validate_rules(a)
            self.assertEqual((a["starting_balance"], a["daily_loss_limit"], a["weekly_loss_limit"],
                              a["review_stop_usd"], a["max_trades_per_day"]), ("50000", "50", "150", "400", 2))
            self.assertEqual(a["risk_policy"]["max_risk_usd_per_trade"], "25")
            self.assertFalse(any(c.get("verified") for k, c in a["costs"].items() if not k.startswith("_")))
        self.assertEqual(DOC["portfolio_limits"]["max_joint_day_loss_usd"], "150")

    def test_the_profile_is_kept_for_comparison(self):
        # the active config is now the 0.3 % profile (test_phase11_risk03); this one stays as the baseline
        with open(os.path.join(ROOT, "trader", "accounts.json"), encoding="utf-8") as fh:
            self.assertNotEqual(json.load(fh), DOC)
        self.assertEqual(DOC["accounts"][0]["risk_policy"]["max_risk_usd_per_trade"], "25")


class PerTrade(unittest.TestCase):
    def test_25_dollars_with_costs_inside(self):
        d = size(R.new_state(RULES), stop="20996.00")
        # 16 ticks x $0.50 = $8.00 at the stop + $5.04 costs = $13.04 a contract; $25 -> 1
        self.assertEqual((d["verdict"], d["qty"]), ("OK", 1))
        self.assertEqual(d["risk_per_unit"]["total"], "13.04")
        self.assertEqual(d["budget"]["budget"], "25.00")
        self.assertLessEqual(R._d(d["max_loss_usd"], "x"), R._d("25", "x"))

    def test_the_smallest_contract_over_the_risk_is_refused(self):
        d = size(R.new_state(RULES), stop="20990.00")        # $20.00 + $5.04 = $25.04 > $25
        self.assertEqual((d["verdict"], d["qty"]), ("BLOCK", 0))
        self.assertIn("too far for the budget", " ".join(d["reasons"]))
        m = size(R.new_state(RULES), symbol="MESZ26", entry="6000.00", stop="5995.00")   # 20 ticks: $34.54
        self.assertEqual(m["verdict"], "BLOCK")

    def test_minis_never_fit(self):
        for sym, e, s in (("NQZ26", "21000.00", "20998.00"), ("ESZ26", "6000.00", "5999.00")):
            self.assertEqual(size(R.new_state(RULES), symbol=sym, entry=e, stop=s)["verdict"], "BLOCK", sym)


class Daily(unittest.TestCase):
    def test_the_budget_shrinks_with_the_day(self):
        s = lose(R.new_state(RULES), "-30")
        d = size(s, stop="20998.00")                          # $50 - $30 = $20 left, half of it: $10
        self.assertEqual(d["budget"]["budget"], "10.00")
        self.assertEqual(d["qty"], 1)                         # 8 ticks: $4.00 + $5.04 = $9.04

    def test_50_dollars_locks_the_day(self):
        s = lose(R.new_state(RULES), "-50")
        self.assertTrue(s["day_locked"])
        self.assertEqual(size(s)["verdict"], "BLOCK")
        self.assertEqual(size(s, td="2026-12-09")["verdict"], "OK")     # the next trade date starts again


class NoRecoverySizing(unittest.TestCase):
    def test_losses_never_raise_the_risk(self):
        s = R.new_state(RULES)
        last = R._d("25", "x")
        for pnl in ("-5", "-10", "-7", "-8"):
            s = lose(s, pnl)
            b = R._d(size(s, stop="20998.00")["budget"]["budget"], "b")
            self.assertLessEqual(b, last, pnl)
            last = b

    def test_a_win_never_lifts_it_over_25(self):
        s = lose(R.new_state(RULES), "300")
        self.assertEqual(size(s)["budget"]["budget"], "25")


class Weekly(unittest.TestCase):
    def test_150_in_the_week_locks_until_monday(self):
        s = R.new_state(RULES)
        for day in ("2026-12-07", "2026-12-08", "2026-12-09"):             # Mon, Tue, Wed
            s = lose(s, "-50", td=day)
        self.assertTrue(s["week_locked"])
        self.assertEqual(size(s, td="2026-12-10")["verdict"], "BLOCK")       # Thursday, fresh day, same week
        self.assertIn("weekly loss limit", " ".join(size(s, td="2026-12-10")["reasons"]))
        self.assertEqual(size(s, td="2026-12-14")["verdict"], "OK")          # next Monday

    def test_the_week_bounds_a_fresh_day(self):
        s = R.new_state(RULES)
        s = lose(s, "-50", td="2026-12-07")
        s = lose(s, "-40", td="2026-12-08")
        s = lose(s, "-30", td="2026-12-09")
        b = size(s, td="2026-12-10", stop="20998.00")["budget"]
        self.assertEqual((b["weekly_left"], b["bound_by"], b["budget"]), ("30", "weekly loss limit", "15.00"))


class Review(unittest.TestCase):
    def test_400_down_stops_for_review(self):
        s = R.new_state(RULES)
        days = ("2026-12-07", "2026-12-08", "2026-12-09", "2026-12-14", "2026-12-15", "2026-12-16",
                "2026-12-21", "2026-12-22")
        for day in days:                                    # 8 x -50 over three weeks
            s = lose(s, "-50", td=day)
            s = R.close_day(RULES, s, day)
        self.assertTrue(s["review_required"])
        d = size(s, td="2027-01-04")                        # a new week, a new day: still stopped
        self.assertEqual(d["verdict"], "BLOCK")
        self.assertIn("review stop", " ".join(d["reasons"]))
        s = R.review_done(RULES, s, "reviewed the eight losing days")
        self.assertEqual(size(s, td="2027-01-04")["verdict"], "OK")

    def test_open_loss_counts_for_the_review(self):
        s = R.new_state(RULES)
        s = POS.mark_account(RULES, s, "-400", "0")
        self.assertTrue(s["review_required"])


class RouteBase(unittest.TestCase):
    """Helpers: a temporary trader/ folder on a profile (no tests here)."""
    doc = DOC

    def setUp(self):
        self.r = H.Root(template_policy=True)
        self.r.write("accounts.json", self.doc)
        code, out, err = run(H.prop, "--root", self.r.trader, "--now", H.NOW, "init", "--force")
        assert code == 0, out + err
        self.book = POS.Book(self.r.path("state", "positions.journal.jsonl"))

    def tearDown(self):
        self.r.close()

    def order(self, account="sim-1", qty="1", stop="20996.00", intent=None):
        return H.order(account, qty=qty, stop=stop, intent=intent)

    def check(self, orders):
        return FC.check_orders(list(enumerate(orders, 1)), self.r.ctx(), {"min_reward_risk": 1}, H.NOW_UTC)

    def cli_check(self, orders, now=H.NOW):
        self.r.write("orders.json", {"orders": orders})
        code, out, err = run(risk_tool, "--orders", self.r.path("orders.json"),
                             "--config", self.r.path("config.json"), "--accounts", self.r.accounts, "--now", now,
                             "--state", self.r.path("state", "broker.json"), "--out", self.r.path("state", "risk.json"),
                             "--portfolio", self.r.path("none.json"), "--prices", self.r.path("none.json"), "--json")
        return json.loads(out)

    def ticket(self, *args, now="2026-12-08 10:07"):
        return run(broker_tool, args[0], "--orders", self.r.path("orders.json"),
                   "--config", self.r.path("config.json"), "--risk", self.r.path("state", "risk.json"),
                   "--state", self.r.path("state", "broker.json"), "--accounts", self.r.accounts,
                   "--now", now, *args[1:])

    def record(self, account, pnl):
        run(H.prop, "--root", self.r.trader, "--now", H.NOW, "record", "--account", account, "--pnl", pnl)



class Routes(RouteBase):
    """The risk check, the approval and the simulated execution on the profile."""

    def test_risk_check_sizes_with_costs(self):
        res = self.check([self.order(qty="2")])
        self.assertEqual(res[0]["verdict"], "BLOCK")
        self.assertIn("allows 1 today", " ".join(res[0]["reasons"]))
        self.assertEqual(self.check([self.order()])[0]["verdict"], "PASS")

    def test_two_entries_a_day_per_account(self):
        res = self.check([self.order(intent="a"), self.order(intent="b"), self.order(intent="c")])
        self.assertEqual([x["verdict"] for x in res], ["PASS", "PASS", "BLOCK"])
        self.assertIn("trades_today", res[2]["gate"]["failed"])

    def test_an_exit_is_not_a_trade(self):
        led = self.r.ctx()["ledger"]
        e = FC.ledger_order(dict(self.order(intent="x"), kind="exit"), TD)
        led.propose(e, 1796740000, kind="exit")
        res = self.check([self.order(intent="a"), self.order(intent="b")])
        self.assertEqual([x["verdict"] for x in res], ["PASS", "PASS"])

    def test_joint_150_counts_the_risk_at_the_stops(self):
        self.record("sim-1", "-50")
        self.record("sim-2", "-50")
        # sim-3 holds 1 MES with its stop 36 ticks away: $45 at risk (unmarked, so its own buffer is still $50)
        self.book.record(POS.fill_event("sim-3", "tc-held", "MESZ26", "buy", 1, "6000.00", "open", TD, 1796740000,
                                        stop="5991.00"))
        res = self.check([self.order("sim-3")])            # + $13.04 -> $58.04 > $150 - $100
        self.assertEqual(res[0]["verdict"], "BLOCK")
        self.assertIn("joint daily limit", " ".join(res[0]["reasons"]))

    def test_joint_150_realized_blocks_everyone(self):
        for aid in ("sim-1", "sim-2", "sim-3"):
            self.record(aid, "-50")
        r = PC.account_guards(self.r.ctx(), "sim-1", TD)
        self.assertTrue(any("joint limit" in x for x in r))

    def test_approval_re_checks_the_limits(self):
        res = self.cli_check([self.order()])
        self.assertEqual(res["pass"], 1, res)
        self.record("sim-1", "-50")                        # the day is lost after the PASS
        code, _, err = self.ticket("approve", "--index", "1", "--reply", "yes")
        self.assertEqual(code, 1)
        self.assertIn("re-checked", err)

    def test_execution_re_checks_the_limits(self):
        res = self.cli_check([self.order()])
        self.assertEqual(res["pass"], 1, res)
        code, out, err = self.ticket("approve", "--index", "1", "--reply", "yes")
        self.assertEqual(code, 0, out + err)
        self.record("sim-1", "-50")                        # the day is lost after the yes
        code, _, err = self.ticket("simulate", "--index", "1", "--price", "21000.00")
        self.assertEqual(code, 1)
        self.assertIn("limits changed since the approval", err)
        with open(self.r.path("state", "orders.ledger.jsonl")) as fh:
            last = [json.loads(x) for x in fh if x.strip()][-1]
        self.assertEqual(last["state"], "cancelled")
        self.assertFalse(os.path.exists(self.r.path("state", "positions.journal.jsonl")))

    def test_execution_respects_the_weekly_and_review_stops(self):
        res = self.cli_check([self.order()])
        self.ticket("approve", "--index", "1", "--reply", "yes")
        st = self.r.read(os.path.join("state", "prop", "sim-1.json"))
        st.update(week="2026-W50", week_pnl="-150", week_locked=True)
        self.r.write(os.path.join("state", "prop", "sim-1.json"), st)
        code, _, err = self.ticket("simulate", "--index", "1", "--price", "21000.00")
        self.assertEqual(code, 1)
        self.assertIn("weekly loss limit", err)

    def test_prop_size_uses_the_profile(self):
        code, out, _ = run(H.prop, "--root", self.r.trader, "--now", H.NOW, "size", "MNQ", "--side", "buy",
                           "--entry", "21000.00", "--stop", "20996.00", "--json")
        doc = json.loads(out)
        text = json.dumps(doc)
        self.assertIn('"qty": 1', text)
        self.assertNotIn('"qty": 2', text)


if __name__ == "__main__":
    unittest.main()
