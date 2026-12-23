"""Phase 2B preparation: build the economic calendar from OFFICIAL pages saved
to disk. No network here: the pages are read by a person or a separate fetch
step, and every event keeps the SHA-256 of the page it came from.

Parsers (each refuses a page it does not recognise, never guesses):

  fomc_calendar(html)        federalreserve.gov/monetarypolicy/fomccalendars.htm
                             -> meetings: year, month, days, statement and
                             minutes links, minutes release date, flags
                             (SEP *, notation vote, unscheduled, cancelled)
  fed_release_time(html)     a Federal Reserve press release: "For release at
                             2:00 p.m. EST" -> ("14:00", "EST")
  bea_archive(html)          bea.gov/news/archive?field_related_product_target_id=..
                             -> releases with the published date-time
                             (<time datetime="2024-11-27T10:00:00-05:00">)
  bea_schedule(html)         bea.gov/news/schedule/full (and next-year)
                             -> scheduled releases: date, time, title
  bls_schedule(html)         NOT IMPLEMENTED: bls.gov refuses automated
                             reads, so no page has been seen; a parser is only
                             written against a real saved page

Times are converted to New York wall time and checked against the offset the
page states (EST = -05:00, EDT = -04:00): a mismatch is an error.
"""

import datetime
import hashlib
import html as _html
import re

from . import econcal as EC

_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
MONTHS = dict((m, i + 1) for i, m in enumerate(_NAMES))
MONTHS.update((m[:3], i + 1) for i, m in enumerate(_NAMES))     # "Apr/May" on the FOMC page
FED = "https://www.federalreserve.gov"
BEA = "https://www.bea.gov"


class OfficialPageError(ValueError):
    pass


def sha256(text):
    return hashlib.sha256(text.encode("utf-8") if isinstance(text, str) else text).hexdigest()


def _text(h):
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", h))).strip()


# -- Federal Reserve -----------------------------------------------------------

def fomc_calendar(h):
    if "FOMC Meetings" not in h or "fomc-meeting" not in h:
        raise OfficialPageError("not the FOMC meeting calendar page")
    out = []
    parts = re.split(r"(\d{4}) FOMC Meetings</a>", h)
    for i in range(1, len(parts) - 1, 2):
        year = int(parts[i])
        body = parts[i + 1]
        for blk in re.split(r'<div class="[^"]*\brow fomc-meeting\b[^"]*"', body)[1:]:
            mm = re.search(r'fomc-meeting__month[^>]*>\s*<strong>([^<]+)</strong>', blk)
            dd = re.search(r'fomc-meeting__date[^>]*>([^<]+)</div>', blk)
            if not (mm and dd):
                continue
            month_txt, days_txt = _text(mm.group(1)), _text(dd.group(1))
            first = month_txt.split("/")[0].strip()
            if first not in MONTHS:
                raise OfficialPageError("unknown month %r in %d" % (month_txt, year))
            st = re.search(r'Statement:</strong><br>\s*(?:<a[^>]*>PDF</a>\s*\|\s*)?<a href="([^"]+)">HTML', blk)
            mn = re.search(r'Minutes:</strong>.*?<a href="([^"]+\.htm)">HTML</a>', blk, re.S)
            rel = re.search(r'\(Released ([A-Z][a-z]+ \d{1,2}, \d{4})\)', blk)
            out.append({
                "year": year, "month": month_txt, "days": days_txt,
                "sep": "*" in days_txt, "notation_vote": "notation vote" in days_txt.lower(),
                "unscheduled": "unscheduled" in days_txt.lower(), "cancelled": "cancel" in _text(blk).lower(),
                "statement_url": FED + st.group(1) if st else None,
                "minutes_url": FED + mn.group(1) if mn else None,
                "minutes_released": (datetime.datetime.strptime(rel.group(1), "%B %d, %Y").date().isoformat()
                                     if rel else None)})
    if not out:
        raise OfficialPageError("no meetings found on the FOMC calendar page")
    return out


def decision_date(meeting):
    """The day the statement is released: the meeting's last day."""
    m = meeting["month"].split("/")
    days = re.sub(r"[^0-9-]", "", meeting["days"].split("(")[0]).split("-")
    last = int(days[-1])
    month = m[-1].strip() if len(m) > 1 and last < int(days[0]) else m[0].strip()
    return datetime.date(meeting["year"], MONTHS[month], last)


_REL = re.compile(r"For release at\s+(\d{1,2}):(\d{2})\s*([ap])\.?m\.?\s*(EST|EDT|ET)", re.I)


def fed_release_time(h):
    m = _REL.search(_text(h))
    if not m:
        raise OfficialPageError("no 'For release at ...' line on the page")
    hh, mi, ap, zone = int(m.group(1)), int(m.group(2)), m.group(3).lower(), m.group(4).upper()
    hh = hh % 12 + (12 if ap == "p" else 0)
    return "%02d:%02d" % (hh, mi), zone


def _check_zone(date, zone):
    """EST / EDT as printed must match New York's clock on that date."""
    from . import session as S
    noon = S.eastern_to_utc(datetime.datetime.combine(date, datetime.time(12, 0)))
    want = "EDT" if S.eastern_offset(noon) == -4 else "EST"
    if zone in ("EST", "EDT") and zone != want:
        raise OfficialPageError("%s says %s but New York is on %s that day" % (date, zone, want))


# -- BEA ---------------------------------------------------------------------

_BEA_ROW = re.compile(r'<a href="(/news/[^"]+)"[^>]*>([^<]+)</a>\s*</td>\s*<td[^>]*>\s*<time datetime="'
                      r'(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):\d{2}([+-]\d{2}):\d{2}"')


def bea_archive(h):
    if "release-row" not in h:
        raise OfficialPageError("not a BEA news archive page")
    out = []
    for href, title, d, hh, mi, off in _BEA_ROW.findall(h):
        date = datetime.date.fromisoformat(d)
        _check_zone(date, {"-05": "EST", "-04": "EDT"}.get(off, "?"))
        out.append({"date": d, "time_et": "%s:%s" % (hh, mi), "title": _text(title), "url": BEA + href})
    return out


def bea_kind(title):
    """GDP or PCE (Personal Income and Outlays), or None for other releases."""
    t = title.lower()
    if "personal income and outlays" in t:
        return "PCE"
    if re.match(r"^(gross domestic product|gdp)\b", t) and not re.search(
            r"by state|by county|metropolitan|for (the )?(u\.s\. )?(guam|puerto|american samoa|commonwealth|virgin"
            r"|northern mariana|territor)", t):
        return "GDP"
    return None


_BEA_SCHED = re.compile(r'<tr class="scheduled-releases-type-[^"]*">(.*?)</tr>', re.S)


def bea_schedule(h):
    """Rows of a BEA schedule page. A row whose release page link is empty was
    scheduled but has no release page (not published that day)."""
    m = re.search(r"Year (\d{4}) Release", _text(h))
    if not m or "scheduled-releases-type" not in h:
        raise OfficialPageError("not a BEA release schedule page")
    year = int(m.group(1))
    out = []
    for row in _BEA_SCHED.findall(h):
        d = re.search(r'class="release-date">([A-Z][a-z]+) (\d{1,2})</div>', row)
        t = re.search(r'<small[^>]*>(\d{1,2}):(\d{2}) (AM|PM)</small>', row)
        ti = re.search(r'class="release-title[^"]*"[^>]*>(.*?)</td>', row, re.S)
        if ti and not d and "To Be Announced" in _text(row):
            out.append({"date": None, "time_et": None, "title": _text(ti.group(1)), "url": None, "tba": True})
            continue
        if not (d and t and ti):
            raise OfficialPageError("a BEA schedule row could not be read: %r" % _text(row)[:80])
        link = re.search(r'scheduled-release-url"><a [^>]*href="([^"]+)"', row)
        h24 = int(t.group(1)) % 12 + (12 if t.group(3) == "PM" else 0)
        out.append({"date": datetime.date(year, MONTHS[d.group(1)], int(d.group(2))).isoformat(),
                    "time_et": "%02d:%s" % (h24, t.group(2)), "title": _text(ti.group(1)),
                    "url": (BEA + link.group(1)) if link else None})
    return out


_PDF_ROW = re.compile(r"^\s*(.+?)\s{2,}(January|February|March|April|May|June|July|August|September|October|"
                     r"November|December)\s+(\d{1,2})\s+(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+(\d{1,2}):(\d{2})\s*"
                     r"([AaPp])\.?[Mm]\.?", re.M)


def bea_pdf_schedule(text, year):
    """The ORIGINAL annual BEA schedule, from the text of its PDF (pdftotext
    -layout). Titles can be cut at the line end: only the start is kept."""
    out = []
    for title, mon, day, hh, mi, ap in _PDF_ROW.findall(text):
        h24 = int(hh) % 12 + (12 if ap.lower() == "p" else 0)
        out.append({"date": datetime.date(int(year), MONTHS[mon], int(day)).isoformat(),
                    "time_et": "%02d:%s" % (h24, mi), "title": title.strip()})
    if not out:
        raise OfficialPageError("no schedule rows in the BEA PDF text")
    return out


def bls_schedule(h):
    raise OfficialPageError("the BLS parser is not written yet: no BLS page has been read (bls.gov refuses "
                            "automated reads). Save the schedule page from a browser and build it against that.")


# -- events ------------------------------------------------------------------

def event(typ, date, time_et, url, page_sha, retrieved, note=None, change=None, scheduled=False, page_url=None):
    """page_url / page_sha256: the official page the date and time were READ from
    (it can differ from source_url, the release itself)."""
    e = {"type": typ, "date": date, "time_et": time_et, "tz": "America/New_York", "source_url": url,
         "verified_on": retrieved[:10], "status": "verified",
         "evidence": {"page_url": page_url or url, "page_sha256": page_sha, "retrieved_at": retrieved}}
    if note:
        e["note"] = note
    if change:
        e["change"] = change
    if scheduled:
        e["scheduled_only"] = True     # from a schedule, not yet a published release
    if typ not in EC.TYPES:
        raise OfficialPageError("unknown type %s" % typ)
    return e


# -- the builder ---------------------------------------------------------------

ROLES = ("fomc_calendar", "fed_release", "bea_archive", "bea_schedule", "bea_pdf_text")
MINUTES_TITLE = "Minutes of the Federal Open Market Committee"


def _last_update(h):
    m = re.search(r"Last Update:\s*([A-Z][a-z]+ \d{1,2}, \d{4})", _text(h))
    if not m:
        raise OfficialPageError("the FOMC calendar page has no 'Last Update' date")
    return datetime.datetime.strptime(m.group(1), "%B %d, %Y").date()


def build(pages, start="2022-01-01", today=None):
    """pages: [{"role", "url", "retrieved_at", "text", "sha256"(, "year", "pdf_url")}]
    -> calendar body: events, coverage, schedule_changes, excluded, pending."""
    start_d = datetime.date.fromisoformat(start)
    by_url = {}
    for p in pages:
        if p["role"] not in ROLES:
            raise OfficialPageError("unknown page role %r" % p["role"])
        by_url[p["url"]] = p
    events, excluded, changes, pending, coverage = [], [], [], [], []

    # Federal Reserve
    cals = [p for p in pages if p["role"] == "fomc_calendar"]
    if len(cals) != 1:
        pending.append("FOMC: give exactly one FOMC calendar page")
    else:
        cp = cals[0]
        last = _last_update(cp["text"])
        ok_dec, ok_min = True, True
        for m in fomc_calendar(cp["text"]):
            d = decision_date(m)
            if d < start_d and not (m["minutes_released"] and m["minutes_released"] >= start):
                continue
            if m["notation_vote"]:
                excluded.append({"type": "FOMC", "date": d.isoformat(), "why": "notation vote (%s): no meeting "
                                 "statement with a rate decision listed" % m["days"], "source_url": cp["url"]})
                continue
            if d > last:
                events.append(dict(event("FOMC_RATE_DECISION", d.isoformat(), "14:00", cp["url"], cp["sha256"],
                                         cp["retrieved_at"], note="tentative meeting date on the Fed calendar; "
                                         "the time is not published yet (2:00 p.m. on every 2022-2026 statement)"),
                                    status="unverified"))
                continue
            sp = by_url.get(m["statement_url"]) if m["statement_url"] else None
            if d < start_d:
                pass                    # an earlier meeting: only its minutes fall in the period
            elif sp is None:
                ok_dec = False
                pending.append("FOMC statement page missing for %s (%s)" % (d, m["statement_url"]))
            else:
                t, zone = fed_release_time(sp["text"])
                _check_zone(d, zone)
                events.append(event("FOMC_RATE_DECISION", d.isoformat(), t, sp["url"], sp["sha256"],
                                    sp["retrieved_at"], note="FOMC statement (%s %s%s)" % (
                                        m["month"], m["days"], ", unscheduled" if m["unscheduled"] else "")))
            if m["minutes_released"]:
                url = "%s/newsevents/pressreleases/monetary%sa.htm" % (FED, m["minutes_released"].replace("-", ""))
                mp = by_url.get(url)
                if mp is None or MINUTES_TITLE not in _text(mp["text"]):
                    ok_min = False
                    pending.append("FOMC minutes release page missing or not the minutes: %s" % url)
                else:
                    md = datetime.date.fromisoformat(m["minutes_released"])
                    t, zone = fed_release_time(mp["text"])
                    _check_zone(md, zone)
                    events.append(event("FOMC_MINUTES", md.isoformat(), t, url, mp["sha256"], mp["retrieved_at"],
                                        note="minutes of the %s %s %d meeting" % (m["month"], m["days"],
                                                                                   m["year"])))
            elif d <= last - datetime.timedelta(days=28):
                ok_min = False
                pending.append("FOMC minutes of %s not listed as released" % d)
        for typ, ok in (("FOMC_RATE_DECISION", ok_dec), ("FOMC_MINUTES", ok_min)):
            if ok:
                coverage.append({"from": start, "to": last.isoformat(), "types": [typ],
                                 "source_urls": {typ: cp["url"]}, "verified_on": cp["retrieved_at"][:10],
                                 "basis": "Fed FOMC calendar, last updated %s, and each release page" % last})

    # BEA
    arch = [p for p in pages if p["role"] == "bea_archive"]
    actual = {}
    for p in arch:
        for r in bea_archive(p["text"]):
            k = bea_kind(r["title"])
            if k and datetime.date.fromisoformat(r["date"]) >= start_d:
                actual[(k, r["date"], r["title"])] = (r, p)
    for (k, d, title), (r, p) in sorted(actual.items()):
        events.append(event(k, d, r["time_et"], r["url"], p["sha256"], p["retrieved_at"], note=title,
                            page_url=p["url"]))
    newest = max([d for (_, d, _) in actual] or [start])
    retrieved = max([p["retrieved_at"][:10] for p in arch] or [start])
    for p in [x for x in pages if x["role"] == "bea_schedule"]:
        for r in bea_schedule(p["text"]):
            k = bea_kind(r["title"])
            if not k or r.get("tba") or r["date"] <= newest:
                continue
            if r["date"] < p["retrieved_at"][:10] and not r["url"]:
                changes.append({"type": k, "original_date": r["date"], "original_time_et": r["time_et"],
                                "title": r["title"], "outcome": "on the BEA schedule without a release page: not "
                                "released that day", "source_url": p["url"]})
                continue
            events.append(event(k, r["date"], r["time_et"], r["url"] or p["url"], p["sha256"], p["retrieved_at"],
                                note=r["title"], scheduled=True, page_url=p["url"]))
    sched_time = {}
    for p in [x for x in pages if x["role"] == "bea_schedule"]:     # the CURRENT schedule only; the original
        for r in bea_schedule(p["text"]):                            # PDF's times are changes, not corrections
            if bea_kind(r["title"]) and not r.get("tba"):
                sched_time.setdefault((bea_kind(r["title"]), r["date"]), set()).add(r["time_et"])
    for e in events:
        st = sched_time.get((e["type"], e["date"]))
        if e["type"] in ("GDP", "PCE") and st and e["time_et"] not in st:
            first = min(st | {e["time_et"]})
            e["note"] = "%s (archive stamp %s, schedule %s: the earlier is kept)" % (
                e.get("note", ""), e["time_et"], "/".join(sorted(st)))
            e["time_et"] = first
    days_actual = set((k, d) for (k, d, _) in actual)
    for p in [x for x in pages if x["role"] == "bea_pdf_text"]:
        for r in bea_pdf_schedule(p["text"], p["year"]):
            k = bea_kind(r["title"])
            if not k or r["date"] > newest:
                continue
            if (k, r["date"]) not in days_actual:
                changes.append({"type": k, "original_date": r["date"], "original_time_et": r["time_et"],
                                "title": r["title"], "outcome": "in BEA's original %s schedule (PDF) but no %s "
                                "release that day: postponed or cancelled" % (p["year"], k),
                                "source_url": p.get("pdf_url"), "pdf_sha256": p.get("pdf_sha256")})
            else:
                same = [x for x in events if x["type"] == k and x["date"] == r["date"]]
                if same and all(x["time_et"] != r["time_et"] for x in same):
                    for x in same:
                        x["change"] = {"kind": "rescheduled", "original_date": r["date"],
                                       "original_time_et": r["time_et"],
                                       "note": "time moved from the original schedule"}
    years = sorted(set(int(r[1][:4]) for r in actual))
    want = list(range(start_d.year, int(retrieved[:4]) + 1))
    if arch and years == want:
        for k in ("GDP", "PCE"):
            coverage.append({"from": start, "to": retrieved, "types": [k],
                             "source_urls": {k: arch[0]["url"].split("?")[0]}, "verified_on": retrieved,
                             "basis": "BEA news archive (every year %d-%d) and the release schedule" % (
                                 want[0], want[-1])})
    else:
        pending.append("BEA: archive pages for every year %s are needed for coverage (have %s)" % (want, years))
    pending.append("CPI and NFP (BLS): bls.gov refuses automated reads; no event and no coverage yet")
    events.sort(key=lambda e: (e["date"], e["time_et"], e["type"]))
    return {"events": events, "coverage": coverage, "schedule_changes": changes, "excluded": excluded,
            "pending": pending}


def calendar_doc(body, generated_at, windows=None):
    doc = EC.template()
    doc["_read_me"] = ("Built from official pages (Federal Reserve, BEA) by tradercore.officialcal on %s. Each "
                       "event keeps its source page and the page's SHA-256. CPI and NFP (BLS) are still missing, "
                       "so this calendar does not yet cover any trade date for every required type." % generated_at)
    if windows:
        doc["windows"] = windows
    doc.update(body)
    doc["generated_at"] = generated_at
    EC.validate(doc)
    return doc
