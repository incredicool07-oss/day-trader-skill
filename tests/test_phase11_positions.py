"""Phase 1.1: the persistent book of simulated positions and the simulated
executor (extreme slippage, gaps, rejections, partial fills, lost answers).
All prices are made up for the test; none of this is evidence of anything."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal

from _load import ROOT

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import contracts as C  # noqa: E402
from tradercore import costs as CO  # noqa: E402
from tradercore import execsim as X  # noqa: E402
from tradercore import positions as POS  # noqa: E402
from tradercore import risk as R  # noqa: E402
from tradercore.safety import StateError  # noqa: E402

with open(os.path.join(ROOT, "trader-prop", "accounts.example.json"), encoding="utf-8") as fh:
    RULES = json.load(fh)["accounts"][0]
MNQ = C.get_spec("MNQ")
DAY = "2026-12-08"


def fill(side, qty, price, effect, account="sim-1", symbol="MNQZ26", oid=None, **kw):
    return POS.fill_event(account, oid or "tc-%s-%s-%s" % (side, qty, price), symbol, side, qty, price, effect,
                          DAY, 1765200000, **kw)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "positions.journal.jsonl")
        self.book = POS.Book(self.path)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class Book(Base):
    def test_open_add_partial_close_and_realized(self):
        self.book.record(fill("buy", 2, "21000.00", "open", stop="20990.00", commission_usd="1.00"))
        self.book.record(fill("buy", 2, "21010.00", "open", commission_usd="1.00"))
        b, _ = self.book.state()
        p = b["sim-1"]["MNQZ26"]
        self.assertEqual((p["qty"], p["avg_price"]), (4, Decimal("21005.00")))
        self.book.record(fill("sell", 1, "21015.00", "close", commission_usd="0.50"))
        b, _ = self.book.state()
        p = b["sim-1"]["MNQZ26"]
        # 1 contract x 10 points x $2 = $20 realized; costs 2.50 so far
        self.assertEqual((p["qty"], p["realized_usd"], p["costs_usd"]), (3, Decimal("20.00"), Decimal("2.50")))
        self.book.record(fill("sell", 3, "21000.00", "close"))
        b, _ = self.book.state()
        self.assertEqual(POS.open_positions(b), [])
        closed = b["sim-1"]["_closed"][0]
        # + 20 then 3 x (-5 points) x $2 = -30 -> -10 in all
        self.assertEqual(closed["realized_usd"], Decimal("-10.00"))

    def test_unrealized_and_open_risk_from_a_mark(self):
        self.book.record(fill("sell", 2, "21000.00", "open", stop="21010.00"))
        self.book.mark("MNQZ26", "20990.00", 1765200300)
        b, marks = self.book.state()
        s = POS.summary(b, marks)["sim-1"]
        self.assertEqual(s["unrealized_usd"], "40.00")             # short 2 x 10 points x $2
        self.assertEqual(s["open_risk_usd"], "40.00")              # 2 x 10 points to the stop x $2
        self.assertEqual(s["unpriced"], [])

    def test_a_position_without_mark_or_stop_is_reported(self):
        self.book.record(fill("buy", 1, "21000.00", "open"))
        s = POS.summary(*self.book.state())["sim-1"]
        self.assertEqual(sorted(s["unpriced"]), ["MNQZ26", "MNQZ26 stop"])

    def test_the_journal_survives_a_restart(self):
        self.book.record(fill("buy", 1, "21000.00", "open"))
        again = POS.Book(self.path)                                  # a new process after a disconnection
        b, _ = again.state()
        self.assertEqual(b["sim-1"]["MNQZ26"]["qty"], 1)


class ReduceOnly(Base):
    def test_close_without_position_is_refused(self):
        with self.assertRaises(POS.ReduceOnlyError):
            self.book.record(fill("sell", 1, "21000.00", "close"))
        self.assertFalse(os.path.exists(self.path) and os.path.getsize(self.path))

    def test_close_on_the_same_side_is_refused(self):
        self.book.record(fill("buy", 1, "21000.00", "open"))
        with self.assertRaises(POS.ReduceOnlyError):
            self.book.record(fill("buy", 1, "21000.00", "close"))

    def test_close_bigger_than_the_position_never_flips(self):
        self.book.record(fill("buy", 2, "21000.00", "open"))
        with self.assertRaises(POS.ReduceOnlyError):
            self.book.record(fill("sell", 3, "21000.00", "close"))
        b, _ = self.book.state()
        self.assertEqual((b["sim-1"]["MNQZ26"]["side"], b["sim-1"]["MNQZ26"]["qty"]), ("buy", 2))

    def test_an_open_against_a_position_is_refused(self):
        self.book.record(fill("buy", 2, "21000.00", "open"))
        with self.assertRaises(POS.ReduceOnlyError):
            self.book.record(fill("sell", 1, "21000.00", "open"))

    def test_off_tick_fill_is_refused(self):
        with self.assertRaises(Exception):
            self.book.record(fill("buy", 1, "21000.10", "open"))


class Tamper(Base):
    def test_an_edited_journal_is_refused(self):
        self.book.record(fill("buy", 1, "21000.00", "open"))
        self.book.record(fill("sell", 1, "21010.00", "close"))
        with open(self.path) as fh:
            lines = fh.readlines()
        lines[1] = lines[1].replace("21010.00", "21100.00")
        with open(self.path, "w") as fh:
            fh.writelines(lines)
        with self.assertRaises(StateError):
            POS.Book(self.path).state()

    def test_a_deleted_line_is_refused(self):
        for k in range(3):
            self.book.record(fill("buy", 1, "2100%d.00" % k, "open"))
        with open(self.path) as fh:
            lines = fh.readlines()
        with open(self.path, "w") as fh:
            fh.writelines([lines[0], lines[2]])
        with self.assertRaises(StateError):
            POS.Book(self.path).state()


class Equity(unittest.TestCase):
    def test_peak_equity_and_intraday_trailing(self):
        r = dict(RULES)
        r["drawdown"] = {"type": "trailing_intraday", "amount": "2000"}
        s = R.new_state(r)
        s = POS.mark_account(r, s, "600", "0")
        self.assertEqual((s["equity"], s["peak_equity"]), ("50600", "50600"))
        self.assertEqual(str(R.liquidation_level(r, s)), "48600")  # the peak moved the level up
        s = POS.mark_account(r, s, "-1400", "0")                   # equity 48,600: at the level
        self.assertTrue(s["breached"])
        self.assertEqual(s["peak_equity"], "50600")                # a loss never lowers the peak

    def test_end_of_day_trailing_ignores_the_open_peak(self):
        r = dict(RULES)
        s = POS.mark_account(r, R.new_state(r), "600", "0")
        self.assertEqual(str(R.liquidation_level(r, s)), "48000")  # trails the closing balance only

    def test_recovery_is_idempotent(self):
        d = tempfile.mkdtemp()
        try:
            bk = POS.Book(os.path.join(d, "j.jsonl"))
            bk.record(fill("buy", 2, "21000.00", "open", commission_usd="1.00"))
            bk.record(fill("sell", 2, "21010.00", "close", commission_usd="1.00"))
            events = bk.journal.events()
            states = {"sim-1": R.new_state(RULES)}
            once, done = POS.recover({"sim-1": RULES}, states, events)
            # 2 x 10 points x $2 = 40 - 2.00 commission = 38
            self.assertEqual(once["sim-1"]["balance"], "50038.00")
            self.assertEqual(len(done), 2)
            twice, done2 = POS.recover({"sim-1": RULES}, once, events)
            self.assertEqual(done2, [])
            self.assertEqual(twice["sim-1"]["balance"], once["sim-1"]["balance"])
        finally:
            shutil.rmtree(d, ignore_errors=True)


class Executor(unittest.TestCase):
    def test_slippage_is_always_against_the_order(self):
        buy = X.execute("buy", 2, "21000.00", MNQ, X.EXTREME["fast market"])
        sell = X.execute("sell", 2, "21000.00", MNQ, X.EXTREME["fast market"])
        self.assertEqual(buy["fills"][0]["price"], "21002.00")     # 8 ticks x 0.25
        self.assertEqual(sell["fills"][0]["price"], "20998.00")

    def test_news_gap_and_limit_move(self):
        gap = X.execute("buy", 1, "21000.00", MNQ, X.EXTREME["news gap"])
        self.assertEqual(gap["fills"][0]["price"], "21011.00")      # (40 + 4) ticks
        lim = X.execute("sell", 1, "21000.00", MNQ, X.EXTREME["limit move"])
        self.assertEqual(lim["fills"][0]["price"], "20947.50")      # (200 + 10) ticks

    def test_reject_partial_and_lost_connection(self):
        self.assertEqual(X.execute("buy", 2, "21000.00", MNQ, X.EXTREME["rejected"])["status"], "rejected")
        p = X.execute("buy", 3, "21000.00", MNQ, X.EXTREME["partial"])
        self.assertEqual((p["status"], p["fills"][0]["qty"], p["cancelled_qty"]), ("partially_filled", 1, 2))
        lost = X.execute("buy", 2, "21000.00", MNQ, X.EXTREME["lost connection"])
        self.assertEqual((lost["status"], lost["fills"]), ("no_answer", []))

    def test_a_stop_is_not_a_guaranteed_price(self):
        bar = {"o": "20980.00", "h": "20985.00", "l": "20970.00", "c": "20975.00"}
        hit = X.stop_exit("buy", "20990.00", bar, MNQ, {"slippage_ticks": 2})
        # the bar opened 10 points below the stop: filled at the open, minus 2 ticks
        self.assertEqual(hit["price"], "20979.50")
        self.assertIn("gapped", hit["why"])
        loss = (Decimal("21000.00") - Decimal(hit["price"])) * MNQ.point_value
        self.assertGreater(loss, Decimal("20.00"))                  # worse than the planned $20

    def test_bracket_stop_first_when_a_bar_touches_both(self):
        bars = [{"o": "21000.00", "h": "21030.00", "l": "20980.00", "c": "21000.00"}]
        out = X.walk_bracket("buy", "21000.00", "20990.00", "21020.00", bars, MNQ)
        self.assertEqual((out["exit"], out["why"]), ("20990.00", "stop touched"))

    def test_flat_by_the_first_bar(self):
        bars = [{"o": "21000.00", "h": "21001.00", "l": "20999.00", "c": "21000.60"},
                {"o": "21000.00", "h": "21001.00", "l": "20999.00", "c": "21005.00"}]
        out = X.walk_bracket("buy", "21000.00", "20990.00", "21020.00", bars, MNQ, flat_by_index=0)
        self.assertEqual((out["exit"], out["bar"]), ("21000.50", 0))

    def test_bad_scenarios_are_refused(self):
        for sc in ({"slippage_ticks": -1}, {"gap_ticks": 1.5}, {"partial_qty": 0}):
            with self.assertRaises(X.ExecError, msg=sc):
                X.execute("buy", 1, "21000.00", MNQ, sc)

    def test_fill_costs_differ_open_and_close(self):
        cm = CO.model({"commission_open": "0.40", "commission_close": "0.60", "exchange_fees_per_side": "0.30",
                       "regulatory_fees_per_side": "0.02", "spread_ticks": 1, "slippage_ticks": 1},
                      MNQ)
        self.assertEqual(X.fill_costs(cm, "open", 2), (Decimal("0.80"), Decimal("0.64")))
        self.assertEqual(X.fill_costs(cm, "close", 2), (Decimal("1.20"), Decimal("0.64")))


if __name__ == "__main__":
    unittest.main()
