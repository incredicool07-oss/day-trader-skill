"""Phase 1.1: the three accounts together. Open simulated positions count as
exposure, the joint daily loss stops new entries, and a closing order can
only reduce a position that exists. Simulation only; made-up prices."""

import os
import sys
import unittest

from _load import ROOT
import _phase1 as H

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import futcheck as FC  # noqa: E402
from tradercore import positions as POS  # noqa: E402

CFG = {"min_reward_risk": 1, "max_trades_per_day": 3, "no_entries_before": "09:45", "no_entries_after": "15:30"}


class Base(unittest.TestCase):
    limits = None

    def setUp(self):
        self.r = H.Root(limits=self.limits)
        self.book = POS.Book(self.r.path("state", "positions.journal.jsonl"))

    def tearDown(self):
        self.r.close()

    def hold(self, account, side, qty, price="21000.00", stop="20990.00", symbol="MNQZ26"):
        self.book.record(POS.fill_event(account, "tc-held-%s-%s" % (account, side), symbol, side, qty, price,
                                        "open", "2026-12-08", 1765202000, stop=stop))

    def check(self, orders):
        return FC.check_orders(list(enumerate(orders, 1)), self.r.ctx(), dict(CFG), H.NOW_UTC)

    def exit_(self, account="sim-1", side="sell", qty="2"):
        o = H.order(account, side=side, qty=qty, order_class="simple")
        o["kind"] = "exit"
        return o


class ReduceOnly(Base):
    def test_exit_without_a_position_is_blocked(self):
        res = self.check([self.exit_()])
        self.assertEqual(res[0]["verdict"], "BLOCK")
        self.assertIn("would OPEN a position", " ".join(res[0]["reasons"]))

    def test_exit_on_the_wrong_side_is_blocked(self):
        self.hold("sim-1", "buy", 2)
        res = self.check([self.exit_(side="buy")])
        self.assertEqual(res[0]["verdict"], "BLOCK")
        self.assertIn("would ADD", " ".join(res[0]["reasons"]))

    def test_exit_bigger_than_the_position_is_blocked(self):
        self.hold("sim-1", "buy", 2)
        res = self.check([self.exit_(qty="3")])
        self.assertEqual(res[0]["verdict"], "BLOCK")
        self.assertIn("would open 1 the other way", " ".join(res[0]["reasons"]))

    def test_two_exits_in_one_batch_cannot_exceed_the_position(self):
        self.hold("sim-1", "buy", 2)
        res = self.check([self.exit_(qty="2"), self.exit_(qty="1")])
        self.assertEqual([x["verdict"] for x in res], ["PASS", "BLOCK"], res[1]["reasons"])

    def test_a_valid_exit_passes(self):
        self.hold("sim-1", "buy", 2)
        res = self.check([self.exit_(qty="1")])
        self.assertEqual(res[0]["verdict"], "PASS", res[0]["reasons"])


class JointLoss(Base):
    limits = {"max_combined_risk_usd": "300", "max_correlated_risk_usd": "300", "max_group_gross_micros": 30,
              "max_open_positions": 6, "max_accounts_same_group": 3, "max_joint_day_loss_usd": "1500"}

    def test_joint_loss_blocks_every_account(self):
        for aid, pnl in (("sim-1", "-800"), ("sim-2", "-750")):
            H.run(H.prop, "--root", self.r.trader, "--now", H.NOW, "record", "--account", aid, "--pnl", pnl)
        # each account alone is inside its own $1,000 daily limit, together they lost $1,550
        res = self.check([H.order("sim-3")])
        self.assertEqual(res[0]["verdict"], "BLOCK")
        self.assertIn("joint limit", " ".join(res[0]["reasons"]))

    def test_under_the_joint_limit_passes(self):
        H.run(H.prop, "--root", self.r.trader, "--now", H.NOW, "record", "--account", "sim-1", "--pnl", "-500")
        res = self.check([H.order("sim-3")])
        self.assertEqual(res[0]["verdict"], "PASS", res[0]["reasons"])

    def test_exits_are_still_allowed_after_the_joint_limit(self):
        self.hold("sim-3", "buy", 2)
        for aid in ("sim-1", "sim-2"):
            H.run(H.prop, "--root", self.r.trader, "--now", H.NOW, "record", "--account", aid, "--pnl", "-800")
        res = self.check([self.exit_("sim-3", qty="2")])
        self.assertEqual(res[0]["verdict"], "PASS", res[0]["reasons"])


class OpenExposure(Base):
    limits = {"max_combined_risk_usd": "300", "max_correlated_risk_usd": "300", "max_group_gross_micros": 30,
              "max_open_positions": 1, "max_accounts_same_group": 3}

    def test_a_held_position_counts_against_the_limits(self):
        self.hold("sim-2", "buy", 2)
        res = self.check([H.order("sim-1")])
        self.assertEqual(res[0]["verdict"], "BLOCK")
        self.assertIn("portfolio", res[0]["gate"]["failed"])

    def test_filled_ledger_orders_are_not_counted_twice(self):
        self.assertEqual(FC.IN_BOOK, ("filled", "partially_filled", "closed"))


if __name__ == "__main__":
    unittest.main()
