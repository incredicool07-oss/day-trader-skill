"""Phase 2A.1: the economic calendar and its blackout windows.

The calendar is a file the USER fills from the official schedules, kept at
trader/calendar.json (a template ships at
trader-prop/calendar/economic-calendar.template.json). Nothing in this
repository lists a release date: no date is invented, and none is marked
verified unless the user checked it on the agency's own page.

Event types and the only accepted sources:
  FOMC_RATE_DECISION  Federal Reserve (federalreserve.gov): the FOMC
                      statement with the federal funds rate decision
  FOMC_MINUTES        Federal Reserve (federalreserve.gov)
  CPI                 Bureau of Labor Statistics (bls.gov)
  NFP                 Bureau of Labor Statistics (bls.gov): the
                      Employment Situation report
  PCE                 Bureau of Economic Analysis (bea.gov): Personal
                      Income and Outlays
  GDP                 Bureau of Economic Analysis (bea.gov)

Each event: {"type", "date" YYYY-MM-DD, "time_et" HH:MM, "source_url",
"verified_on", "status": "verified" | "unverified"}. A verified event needs a
source on the agency's own domain and a date it was checked. An unverified
event (typed in, not checked yet) still BLOCKS: the safe side.

Optional per event: "tz": "America/New_York" (time_et is always New York
time), "evidence": {"page_sha256", "retrieved_at"} (the official page as
read), and "change": {"kind": postponed | rescheduled | cancelled,
"original_date", "original_time_et", "note"} for a release that moved (the
event's date is the NEW one) or was cancelled. A cancellation only stops
blocking when it is verified on the agency's page.

Coverage: {"from", "to", "types", "source_url", "verified_on"} says the user
checked that the calendar lists EVERY event of those types between the two
dates. A trade date outside a verified coverage of every required type is
blocked: an empty calendar can never mean "no events".

Windows: minutes before and after each event type in which no new entry is
allowed. They are the user's policy, set in the file; the template proposes
values marked as a proposal. Exits are never blocked by the calendar.
"""

import copy
import datetime
import json
import os
import re

TYPES = ("FOMC_RATE_DECISION", "FOMC_MINUTES", "CPI", "NFP", "PCE", "GDP")
AGENCY = {"FOMC_RATE_DECISION": "federalreserve.gov", "FOMC_MINUTES": "federalreserve.gov",
          "CPI": "bls.gov", "NFP": "bls.gov", "PCE": "bea.gov", "GDP": "bea.gov"}
REQUIRED_TYPES = TYPES
SCHEMA = "tradercore.econcal/1"
CHANGES = ("postponed", "rescheduled", "cancelled")
_URL = re.compile(r"^https://([A-Za-z0-9.-]+)(/|$)")


class CalendarError(ValueError):
    pass


def _date(v, what):
    try:
        return datetime.date.fromisoformat(str(v))
    except ValueError:
        raise CalendarError("%s: %r is not a date (YYYY-MM-DD)" % (what, v))


def _official(url, agency, what):
    m = _URL.match(url or "")
    host = (m.group(1).lower() if m else "")
    if not (host == agency or host.endswith("." + agency)):
        raise CalendarError("%s: the source must be on %s (got %r)" % (what, agency, url))


def validate(cal):
    if not isinstance(cal, dict) or cal.get("schema") != SCHEMA:
        raise CalendarError("not a %s file" % SCHEMA)
    win = cal.get("windows") or {}
    for t in TYPES:
        w = win.get(t)
        if not isinstance(w, dict) or not all(isinstance(w.get(k), int) and w.get(k) >= 0
                                               for k in ("before_min", "after_min")):
            raise CalendarError("windows.%s needs whole minutes before_min and after_min (0 or more)" % t)
    for i, e in enumerate(cal.get("events") or []):
        what = "event %d" % (i + 1)
        if e.get("type") not in TYPES:
            raise CalendarError("%s: type must be one of %s" % (what, ", ".join(TYPES)))
        _date(e.get("date"), what)
        if not re.match(r"^\d{2}:\d{2}$", str(e.get("time_et") or "")):
            raise CalendarError("%s: time_et must be HH:MM (New York time)" % what)
        if e.get("status") not in ("verified", "unverified"):
            raise CalendarError("%s: status must be verified or unverified" % what)
        if e.get("tz", "America/New_York") != "America/New_York":
            raise CalendarError("%s: time_et is New York time; tz must be America/New_York" % what)
        if e["status"] == "verified":
            _official(e.get("source_url"), AGENCY[e["type"]], what)
            if not e.get("verified_on"):
                raise CalendarError("%s: a verified event needs verified_on" % what)
        ch = e.get("change")
        if ch is not None:
            if not isinstance(ch, dict) or ch.get("kind") not in CHANGES:
                raise CalendarError("%s: change.kind must be one of %s" % (what, ", ".join(CHANGES)))
            if ch.get("original_date") is not None:
                _date(ch["original_date"], what + " change.original_date")
            if ch["kind"] == "cancelled" and e["status"] != "verified":
                raise CalendarError("%s: a cancellation must be verified on the agency's page; until then the "
                                    "event stays scheduled (it blocks)" % what)
    for i, c in enumerate(cal.get("coverage") or []):
        what = "coverage %d" % (i + 1)
        a, b = _date(c.get("from"), what), _date(c.get("to"), what)
        if b < a:
            raise CalendarError("%s: to is before from" % what)
        types = c.get("types") or []
        if not types or any(t not in TYPES for t in types):
            raise CalendarError("%s: types must list event types" % what)
        if not c.get("verified_on"):
            raise CalendarError("%s: coverage needs verified_on (when the schedule was checked)" % what)
        for t in types:
            _official((c.get("source_urls") or {}).get(t), AGENCY[t], "%s %s" % (what, t))
    return cal


def load(path):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        try:
            cal = json.load(fh)
        except ValueError:
            raise CalendarError("%s is damaged" % path)
    return validate(cal)


def covered_types(cal, day):
    out = set()
    for c in cal.get("coverage") or []:
        if _date(c["from"], "from") <= day <= _date(c["to"], "to"):
            out.update(c["types"])
    return out


def _event_utc(e):
    from . import session as S
    local = datetime.datetime.combine(_date(e["date"], "date"),
                                      datetime.datetime.strptime(e["time_et"], "%H:%M").time())
    return S.eastern_to_utc(local)


def as_known(cal):
    """The calendar a BACKTEST must use: no information from later revisions.

    The final calendar knows that a release moved or was cancelled. A trader on
    the original date may not have known it, so the backtest also blocks every
    date and time a release was EVER scheduled for: the original date of a
    move, a cancelled date, a time that changed. A cancelled event keeps
    blocking. An original time the sources do not give blocks the whole trade
    date (it is never guessed). Blocking more than happened can only cost
    trades; it never lets a trade through that the final calendar would block.
    Coverage is unchanged."""
    if cal is None:
        return None
    out = copy.deepcopy(cal)
    events = []
    for e in out.get("events") or []:
        ch = e.get("change") or {}
        if ch.get("kind") == "cancelled":
            e = dict(e, change=dict(ch, kind="cancelled-but-blocking-in-backtest"))
        events.append(e)
        if ch.get("original_date") and ch.get("original_time_et") and \
                (ch["original_date"], ch["original_time_et"]) != (e["date"], e["time_et"]):
            events.append(_original(e["type"], ch["original_date"], ch["original_time_et"], e.get("source_url"),
                                    "time or date before a change: %s" % ch.get("note", "")))
    for c in out.get("schedule_changes") or []:
        events.append(_original(c["type"], c["original_date"], c.get("original_time_et"), c.get("source_url"),
                                c.get("outcome", "")))
    seen, uniq = set(), []
    for e in events:
        k = (e["type"], e["date"], e.get("time_et"))
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    out["events"] = sorted(uniq, key=lambda e: (e["date"], e.get("time_et") or "", e["type"]))
    out["view"] = "as_known: original schedules also block (backtest, no look-ahead from revisions)"
    return out


def _original(typ, date, time_et, url, note):
    return {"type": typ, "date": date, "time_et": time_et, "tz": "America/New_York", "status": "verified",
            "source_url": url, "as_originally_scheduled": True,
            "note": "originally scheduled; %s%s" % (note, "" if time_et else " (time not stated: whole day blocked)")}


def check(cal, now_utc, trade_date, required=REQUIRED_TYPES):
    """(ok, detail) for a NEW entry at now_utc (naive UTC) on trade_date."""
    if cal is None:
        return False, "no economic calendar (trader/calendar.json): it cannot be known that no release is near"
    td = trade_date if isinstance(trade_date, datetime.date) else _date(trade_date, "trade_date")
    missing = [t for t in required if t not in covered_types(cal, td)]
    if missing:
        return False, "the calendar does not cover %s for %s (verified coverage needed)" % (", ".join(missing), td)
    win = cal["windows"]
    for e in cal.get("events") or []:
        if (e.get("change") or {}).get("kind") == "cancelled":
            continue                    # verified cancelled: no release, nothing to block
        if e.get("time_et") is None:    # as_known view: an original time nobody stated
            if e["date"] == td.isoformat():
                return False, "%s %s originally scheduled, time not stated: no new entries that day" % (
                    e["type"], e["date"])
            continue
        at = _event_utc(e)
        w = win[e["type"]]
        if at - datetime.timedelta(minutes=w["before_min"]) <= now_utc <= at + datetime.timedelta(minutes=w["after_min"]):
            return False, "%s %s %s ET (%s): no new entries from %d min before to %d min after" % (
                e["type"], e["date"], e["time_et"], e["status"], w["before_min"], w["after_min"])
    return True, "no listed release within its window; calendar covers %s" % td


def template():
    return {
        "schema": SCHEMA,
        "_read_me": "Economic calendar for the blackout windows. EMPTY ON PURPOSE: fill events and coverage only "
                    "from the official schedules (Federal Reserve: FOMC; BLS: CPI, Employment Situation; BEA: "
                    "Personal Income and Outlays, GDP). A verified event or coverage needs the agency's own page in "
                    "source_url / source_urls and the date you checked it. An unverified event still blocks. "
                    "Without verified coverage of a trade date, no new futures entry is allowed that day.",
        "windows_read_me": "PROPOSAL, the user's policy to confirm: minutes with no new entries before and after "
                           "each release. Exits are never blocked.",
        "windows": {"FOMC_RATE_DECISION": {"before_min": 60, "after_min": 90},
                    "FOMC_MINUTES": {"before_min": 15, "after_min": 30},
                    "CPI": {"before_min": 30, "after_min": 30}, "NFP": {"before_min": 30, "after_min": 30},
                    "PCE": {"before_min": 30, "after_min": 30}, "GDP": {"before_min": 30, "after_min": 30}},
        "official_schedules_to_check": {
            "FOMC_RATE_DECISION": "federalreserve.gov (FOMC meeting calendar)",
            "CPI": "bls.gov (release schedule)", "NFP": "bls.gov (release schedule)",
            "PCE": "bea.gov (release schedule)", "GDP": "bea.gov (release schedule)"},
        "coverage": [],
        "events": [],
    }


def verify(cal, first="2022-01-03", last=None):
    """A full check of a calendar: -> report with "ok" and the failures.
    Every listed release blocks at its own time (live view) and in the
    backtest view; a time between releases is allowed on a covered day; a day
    outside the verified coverage is blocked; a cancelled or moved original
    date only blocks in the backtest view."""
    from . import session as S
    validate(cal)
    fails, n = [], {"events_checked": 0, "originals_checked": 0}
    known = as_known(cal)

    def at(day, hhmm):
        return S.eastern_to_utc(datetime.datetime.combine(day, datetime.datetime.strptime(hhmm, "%H:%M").time()))
    for e in cal.get("events") or []:
        if e.get("scheduled_only") or (e.get("change") or {}).get("kind") == "cancelled":
            continue
        d = _date(e["date"], "date")
        if not covered_types(cal, d):
            continue
        n["events_checked"] += 1
        for view, c in (("live", cal), ("backtest", known)):
            ok, why = check(c, at(d, e["time_et"]), d, required=(e["type"],))
            if ok:
                fails.append("%s view: %s %s %s not blocked" % (view, e["type"], e["date"], e["time_et"]))
    for e in known["events"]:
        if not e.get("as_originally_scheduled"):
            continue
        d = _date(e["date"], "date")
        n["originals_checked"] += 1
        if check(known, at(d, e["time_et"] or "10:00"), d, required=(e["type"],))[0]:
            fails.append("backtest view: original %s %s not blocked" % (e["type"], e["date"]))
    days = sorted(set(_date(e["date"], "date") for e in cal.get("events") or []))
    ends = [max(_date(c["to"], "to") for c in cal["coverage"] if t in c["types"]) for t in REQUIRED_TYPES
            if any(t in c["types"] for c in cal.get("coverage") or [])]
    full_to = min(ends) if len(ends) == len(REQUIRED_TYPES) else None
    starts = [min(_date(c["from"], "from") for c in cal["coverage"] if t in c["types"]) for t in REQUIRED_TYPES
              if any(t in c["types"] for c in cal.get("coverage") or [])]
    full_from = max(starts) if len(starts) == len(REQUIRED_TYPES) else None
    if full_from is None:
        fails.append("no date is covered for every required type")
    else:
        before, after = full_from - datetime.timedelta(days=1), full_to + datetime.timedelta(days=1)
        for d in (before, after):
            if check(cal, at(d, "10:00"), d)[0]:
                fails.append("%s is outside the full coverage but was not blocked" % d)
        quiet = [d for d in (full_from + datetime.timedelta(days=i) for i in range((full_to - full_from).days + 1))
                 if d.weekday() < 5 and d not in days][:200]
        for d in quiet:
            if not check(cal, at(d, "10:00"), d)[0]:
                fails.append("%s 10:00 has no release but was blocked" % d)
                break
        n["quiet_days_checked"] = len(quiet)
    return {"ok": not fails, "failures": fails, "full_coverage": None if full_from is None else
            [full_from.isoformat(), full_to.isoformat()], "counts": n}
