"""Phase 0: tradercore.data, provenance labels and the synthetic-data rule."""

import copy
import os
import sys
import unittest

from _load import ROOT

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import data as Dt  # noqa: E402

BARS = [
    {"t": 1000, "o": "6000.00", "h": "6002.00", "l": "5999.00", "c": "6001.25", "v": 10},
    {"t": 1060, "o": "6001.25", "h": "6003.00", "l": "6000.50", "c": "6002.75", "v": 12},
]


def hist(**kw):
    args = dict(symbol="MESZ26", interval="1m", bars=BARS, kind="historical", source="recorded sample")
    args.update(kw)
    return Dt.make_dataset(**args)


class Provenance(unittest.TestCase):
    def test_every_dataset_carries_kind_source_and_hash(self):
        ds = hist()
        self.assertEqual(ds["provenance"]["kind"], "historical")
        self.assertEqual(len(ds["sha256"]), 64)
        self.assertIn("HISTÓRICO", Dt.label(ds))

    def test_unknown_kind_or_no_source(self):
        with self.assertRaises(Dt.DataError):
            hist(kind="guess")
        with self.assertRaises(Dt.DataError):
            hist(source="")

    def test_tampering_is_detected(self):
        ds = hist()
        bad = copy.deepcopy(ds)
        bad["bars"][1]["c"] = "6002.50"
        with self.assertRaises(Dt.DataError):
            Dt.validate(bad)

    def test_realtime_cannot_be_late(self):
        with self.assertRaises(Dt.DataError):
            hist(kind="realtime", delay_seconds=900)
        hist(kind="delayed", delay_seconds=900)

    def test_bar_checks(self):
        broken = [dict(BARS[0], h="5999.50")]                       # high below the open
        with self.assertRaises(Dt.DataError):
            hist(bars=broken)
        with self.assertRaises(Dt.DataError):
            hist(bars=[BARS[0], dict(BARS[1], t=1000)])             # duplicate time
        with self.assertRaises(Dt.DataError):
            hist(bars=[BARS[1], BARS[0]])                           # out of order
        with self.assertRaises(Dt.DataError):
            hist(bars=[dict(BARS[0], v=-1)])


class Synthetic(unittest.TestCase):
    def make(self, seed=7):
        return Dt.synthetic_bars("MNQ", 1000, 50, 60, "21000.00", seed)

    def test_repeatable_with_its_seed(self):
        self.assertEqual(self.make(7)["sha256"], self.make(7)["sha256"])
        self.assertNotEqual(self.make(7)["sha256"], self.make(8)["sha256"])
        self.assertEqual(self.make(7)["provenance"]["seed"], 7)

    def test_prices_on_the_tick_grid(self):
        from tradercore import contracts as C
        spec = C.get_spec("MNQ")
        for b in self.make()["bars"]:
            for k in ("o", "h", "l", "c"):
                self.assertTrue(C.is_on_tick(b[k], spec), b)

    def test_never_evidence_of_profitability(self):
        ds = self.make()
        self.assertIn("SINTÉTICO", Dt.label(ds))
        with self.assertRaises(Dt.EvidenceError):
            Dt.require_evidence(ds, "profitability")
        self.assertTrue(Dt.require_evidence(ds, "software_test"))
        with self.assertRaises(Dt.EvidenceError):
            Dt.require_evidence(ds, "live_decision")

    def test_cannot_be_relabelled(self):
        ds = self.make()
        with self.assertRaises(Dt.DataError):
            Dt.make_dataset("MNQ", "60s", ds["bars"], "historical", Dt.SYNTHETIC_SOURCE)
        forged = copy.deepcopy(ds)
        forged["provenance"]["kind"] = "historical"
        with self.assertRaises(Dt.DataError):
            Dt.validate(forged)

    def test_synthetic_needs_a_seed(self):
        with self.assertRaises(Dt.DataError):
            Dt.make_dataset("MNQ", "1m", BARS, "synthetic", "my generator")

    def test_the_label_travels_through_derivation(self):
        mixed = Dt.derive([hist(), self.make()], "MESZ26", "5m", BARS, "resampled")
        self.assertEqual(mixed["provenance"]["kind"], "synthetic")
        with self.assertRaises(Dt.EvidenceError):
            Dt.require_evidence(mixed, "profitability")
        clean = Dt.derive([hist(), hist(kind="delayed", delay_seconds=600)], "MESZ26", "5m", BARS, "merged")
        self.assertEqual(clean["provenance"]["kind"], "historical")
        self.assertTrue(Dt.require_evidence(clean, "profitability"))


class Freshness(unittest.TestCase):
    def test_live_data_must_be_recent(self):
        ds = hist(kind="delayed", delay_seconds=0)
        # last bar opens at 1060 and closes at 1120
        self.assertEqual(Dt.check_fresh(ds, 1150, 60, 60), 30)
        with self.assertRaises(Dt.StaleData):
            Dt.check_fresh(ds, 1200, 60, 60)          # 80 s: feed down or disconnected
        with self.assertRaises(Dt.StaleData):
            Dt.check_fresh(ds, 1100, 60, 60)          # bar still forming

    def test_recorded_data_is_never_fresh(self):
        with self.assertRaises(Dt.StaleData):
            Dt.check_fresh(hist(), 1150, 60, 60)


if __name__ == "__main__":
    unittest.main()
