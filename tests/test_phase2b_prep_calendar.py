"""Phase 2B preparation: the economic calendar built from official pages.

The parser tests use SHORT MADE-UP fragments shaped like the official pages
(the real pages are not stored in the repository); the last class checks the
calendar file built from the real pages: coverage only where every source was
read, no BLS event, evidence on every event."""

import datetime
import json
import os
import sys
import unittest

from _load import ROOT
import _phase1 as H

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import econcal as EC        # noqa: E402
from tradercore import officialcal as OC    # noqa: E402

BUILT = os.path.join(ROOT, "trader-prop", "calendar", "official-calendar-2022-2026.json")

FOMC = """<h4><a>2030 FOMC Meetings</a></h4>
<div class="row fomc-meeting" ">
 <div class="fomc-meeting__month col-xs-5"><strong>January</strong></div>
 <div class="fomc-meeting__date col-xs-4">29-30</div>
 <div><strong>Statement:</strong><br>
 <a href="/monetarypolicy/files/monetary20300130a1.pdf">PDF</a> | <a href="/newsevents/pressreleases/monetary20300130a.htm">HTML</a><br></div>
 <div class="fomc-meeting__minutes"><strong>Minutes:</strong><br>
 <a href="/monetarypolicy/files/fomcminutes20300130.pdf">PDF</a> | <a href="/monetarypolicy/fomcminutes20300130.htm">HTML</a>
 <br> (Released February 20, 2030)</div>
</div>
<div class="fomc-meeting--shaded row fomc-meeting" ">
 <div class="fomc-meeting__month col-xs-5"><strong>Apr/May</strong></div>
 <div class="fomc-meeting__date col-xs-4">30-1*</div>
 <div><strong>Statement:</strong><br>
 <a href="/x.pdf">PDF</a> | <a href="/newsevents/pressreleases/monetary20300501a.htm">HTML</a><br></div>
</div>
<div class="row fomc-meeting" ">
 <div class="fomc-meeting__month col-xs-5"><strong>August</strong></div>
 <div class="fomc-meeting__date col-xs-4">22 (notation vote)</div>
</div>
<div class="row fomc-meeting" ">
 <div class="fomc-meeting__month col-xs-5"><strong>June</strong></div>
 <div class="fomc-meeting__date col-xs-4">11-12</div>
</div>
<p>Last Update: May 10, 2030</p>"""

STATEMENT_EST = "<p>For release at 2:00 p.m. EST</p><p>Made-up statement</p>"
STATEMENT_EDT = "<p>For release at 2:00 p.m. EDT</p>"
MINUTES = "<p>Minutes of the Federal Open Market Committee, January 29-30, 2030</p><p>For release at 2:00 p.m. EST</p>"

ARCHIVE = """<tr class="release-row"><td class="views-field-title"><a href="/news/2030/gdp-advance" hreflang="en">Gross Domestic Product, 4th Quarter 2029 (Advance Estimate)</a>        </td>
 <td class="views-field-created"><time datetime="2030-01-30T08:30:00-05:00">January 30, 2030</time></td></tr>
<tr class="release-row"><td class="views-field-title"><a href="/news/2030/pio" hreflang="en">Personal Income and Outlays, December 2029</a>        </td>
 <td class="views-field-created"><time datetime="2030-01-31T10:00:00-05:00">January 31, 2030</time></td></tr>
<tr class="release-row"><td class="views-field-title"><a href="/news/2030/gdp-state" hreflang="en">Gross Domestic Product by State, 3rd Quarter 2029</a>        </td>
 <td class="views-field-created"><time datetime="2030-01-31T10:00:00-05:00">January 31, 2030</time></td></tr>"""


def sched_row(day, time, title, href):
    link = '<a class="btn" href="%s">View</a>' % href if href else ""
    return ('<tr class="scheduled-releases-type-press"><td class="scheduled-date"><div class="release-date">%s</div>'
            '<small class="text-muted">%s</small></td><td class="release-title views-field" headers="x">%s</td>'
            '<td class="views-field views-field-field-scheduled-release-url">%s</td></tr>' % (day, time, title, link))


SCHEDULE = "<h2>Year 2030 Release</h2>" + "".join([
    sched_row("February 27", "8:30 AM", "GDP (Second Estimate), 4th Quarter 2029", "/news/2030/gdp-second"),
    sched_row("February 28", "8:30 AM", "Personal Income and Outlays, January 2030", None),
    sched_row("June 25", "8:30 AM", "GDP (Third Estimate), 1st Quarter 2030", None)])
PDF = ("Gross Domestic Product, 4th Quarter      January 30    Wed   8:30 a.m.    News Release\n"
       "Personal Income and Outlays, December    January 31    Thu   8:30 a.m.    News Release\n"
       "Gross Domestic Product, 4th Quarter      January 16    Wed   8:30 a.m.    News Release\n")


def page(role, url, text, **kw):
    return dict(kw, role=role, url=url, text=text, sha256=OC.sha256(text), retrieved_at="2030-05-11T12:00:00Z")


FED = "https://www.federalreserve.gov"
PAGES = [page("fomc_calendar", FED + "/monetarypolicy/fomccalendars.htm", FOMC),
         page("fed_release", FED + "/newsevents/pressreleases/monetary20300130a.htm", STATEMENT_EST),
         page("fed_release", FED + "/newsevents/pressreleases/monetary20300501a.htm", STATEMENT_EDT),
         page("fed_release", FED + "/newsevents/pressreleases/monetary20300220a.htm", MINUTES),
         page("bea_archive", "https://www.bea.gov/news/archive?x=1", ARCHIVE),
         page("bea_schedule", "https://www.bea.gov/news/schedule/full", SCHEDULE),
         page("bea_pdf_text", "https://www.bea.gov/x.pdf#text", PDF, year=2030)]


class Parsers(unittest.TestCase):
    def test_fomc_calendar(self):
        ms = OC.fomc_calendar(FOMC)
        self.assertEqual([OC.decision_date(m).isoformat() for m in ms],
                         ["2030-01-30", "2030-05-01", "2030-08-22", "2030-06-12"])
        self.assertTrue(ms[1]["sep"])
        self.assertTrue(ms[2]["notation_vote"])
        self.assertEqual(ms[0]["minutes_released"], "2030-02-20")
        with self.assertRaises(OC.OfficialPageError):
            OC.fomc_calendar("<html>nothing</html>")

    def test_release_time_and_zone(self):
        self.assertEqual(OC.fed_release_time(STATEMENT_EST), ("14:00", "EST"))
        with self.assertRaises(OC.OfficialPageError):
            OC.fed_release_time("<p>no time here</p>")
        OC._check_zone(datetime.date(2030, 1, 30), "EST")
        with self.assertRaises(OC.OfficialPageError):
            OC._check_zone(datetime.date(2030, 1, 30), "EDT")             # the page and the clock disagree

    def test_bea_pages(self):
        rows = OC.bea_archive(ARCHIVE)
        self.assertEqual([(r["date"], r["time_et"], OC.bea_kind(r["title"])) for r in rows],
                         [("2030-01-30", "08:30", "GDP"), ("2030-01-31", "10:00", "PCE"), ("2030-01-31", "10:00", None)])
        s = OC.bea_schedule(SCHEDULE)
        self.assertEqual([r["url"] is None for r in s], [False, True, True])
        self.assertEqual(len(OC.bea_pdf_schedule(PDF, 2030)), 3)

    def test_bls_is_not_guessed(self):
        with self.assertRaises(OC.OfficialPageError):
            OC.bls_schedule("<html></html>")


class Build(unittest.TestCase):
    def setUp(self):
        self.b = OC.build(PAGES, start="2030-01-01")

    def by(self, typ):
        return [e for e in self.b["events"] if e["type"] == typ]

    def test_fed_events_verified_from_their_pages(self):
        dec = self.by("FOMC_RATE_DECISION")
        self.assertEqual([(e["date"], e["time_et"], e["status"]) for e in dec],
                         [("2030-01-30", "14:00", "verified"), ("2030-05-01", "14:00", "verified"),
                          ("2030-06-12", "14:00", "unverified")])          # after the page's last update
        self.assertEqual(self.by("FOMC_MINUTES")[0]["date"], "2030-02-20")
        self.assertEqual(self.b["excluded"][0]["date"], "2030-08-22")
        e = dec[0]
        self.assertEqual(e["evidence"]["page_sha256"], OC.sha256(STATEMENT_EST))
        self.assertEqual(e["tz"], "America/New_York")

    def test_a_missing_statement_page_means_no_coverage(self):
        b = OC.build([p for p in PAGES if not p["url"].endswith("20300501a.htm")], start="2030-01-01")
        self.assertNotIn("FOMC_RATE_DECISION", [t for c in b["coverage"] for t in c["types"]])
        self.assertTrue(any("statement page missing" in x for x in b["pending"]))

    def test_bea_actual_scheduled_and_changes(self):
        gdp = self.by("GDP")
        self.assertEqual([(e["date"], bool(e.get("scheduled_only"))) for e in gdp],
                         [("2030-01-30", False), ("2030-02-27", True), ("2030-06-25", True)])   # future: scheduled
        pce = self.by("PCE")
        self.assertEqual(pce[0]["time_et"], "10:00")
        self.assertEqual(pce[0]["change"]["original_time_et"], "08:30")    # the time moved
        outcomes = sorted((c["original_date"], c["outcome"][:20]) for c in self.b["schedule_changes"])
        self.assertEqual([o[0] for o in outcomes], ["2030-01-16", "2030-02-28"])   # PDF only; no release page
        self.assertNotIn("2030-02-28", [e["date"] for e in pce])           # a row without a release page

    def test_never_covers_bls(self):
        types = [t for c in self.b["coverage"] for t in c["types"]]
        self.assertNotIn("CPI", types)
        self.assertNotIn("NFP", types)
        self.assertTrue(any("BLS" in x for x in self.b["pending"]))
        doc = OC.calendar_doc(self.b, "2030-05-11T12:00:00Z")
        ok, why = EC.check(doc, datetime.datetime(2030, 3, 5, 15, 0), datetime.date(2030, 3, 5))
        self.assertFalse(ok)
        self.assertIn("CPI", why)


class Events(unittest.TestCase):
    def test_cancelled_and_rescheduled(self):
        cal = H.test_calendar([
            {"type": "CPI", "date": "2026-12-08", "time_et": "10:00", "status": "verified", "verified_on": "x",
             "source_url": "https://www.bls.gov/x", "change": {"kind": "cancelled", "original_date": "2026-12-08"}}])
        self.assertTrue(EC.check(cal, datetime.datetime(2026, 12, 8, 15, 0), datetime.date(2026, 12, 8))[0])
        bad = H.test_calendar([{"type": "CPI", "date": "2026-12-08", "time_et": "10:00", "status": "unverified",
                                "change": {"kind": "cancelled"}}])
        with self.assertRaises(EC.CalendarError):
            EC.validate(bad)                                   # an unverified cancellation never unblocks
        with self.assertRaises(EC.CalendarError):
            EC.validate(H.test_calendar([dict(cal["events"][0], tz="Europe/Madrid")]))


class BuiltFile(unittest.TestCase):
    """The calendar built from the real official pages on 2026-12-23."""

    @classmethod
    def setUpClass(cls):
        with open(BUILT) as fh:
            cls.d = json.load(fh)

    def test_valid_and_evidenced(self):
        EC.validate(self.d)
        for e in self.d["events"]:
            self.assertEqual(e["tz"], "America/New_York")
            self.assertEqual(len(e["evidence"]["page_sha256"]), 64)
            host = e["source_url"].split("/")[2]
            self.assertTrue(host.endswith(EC.AGENCY[e["type"]]), e)
        self.assertEqual(len(self.d["sources"]), 96)

    def test_counts_and_coverage(self):
        n = {}
        for e in self.d["events"]:
            if e["status"] == "verified" and not e.get("scheduled_only") and e["date"] <= "2026-12-31":
                n[e["type"]] = n.get(e["type"], 0) + 1
        self.assertEqual(n["FOMC_RATE_DECISION"], 40)           # 8 a year, 2022-2026
        self.assertEqual(n["FOMC_MINUTES"], 40)
        cov = dict((c["types"][0], (c["from"], c["to"])) for c in self.d["coverage"])
        self.assertEqual(sorted(cov), ["FOMC_MINUTES", "FOMC_RATE_DECISION", "GDP", "PCE"])
        self.assertEqual(cov["GDP"][0], "2022-01-01")
        self.assertFalse([e for e in self.d["events"] if e["type"] in ("CPI", "NFP")])

    def test_the_2025_shutdown_changes_are_recorded(self):
        orig = sorted(c["original_date"] for c in self.d["schedule_changes"])
        self.assertIn("2025-10-30", orig)
        self.assertIn("2025-10-31", orig)
        pce = [e["date"] for e in self.d["events"] if e["type"] == "PCE"]
        self.assertIn("2025-12-05", pce)
        self.assertNotIn("2025-10-31", pce)

    def test_it_still_blocks_without_bls(self):
        ok, why = EC.check(self.d, datetime.datetime(2024, 3, 5, 15, 0), datetime.date(2024, 3, 5))
        self.assertFalse(ok)
        self.assertIn("CPI", why)


if __name__ == "__main__":
    unittest.main()
