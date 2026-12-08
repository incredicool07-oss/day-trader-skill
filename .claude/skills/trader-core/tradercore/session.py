"""CME Globex equity-index session (MES, MNQ, ES, NQ) in New York time.

  open      Sunday 18:00 to Friday 17:00 ET
  halt      every day 17:00 to 18:00 ET (daily maintenance break)
  trade date a session that opens at 18:00 ET belongs to the NEXT weekday
  RTH       9:30 to 16:00 ET, the stock market's hours, where most of the
            volume and the strategies in this pack live

US holidays: CME runs shortened or closed equity-index sessions on them, and
the exact hours change from year to year. This module does not guess them.
Any trade date that is an NYSE holiday or an NYSE early-close day is marked
"holiday_unverified" and is NOT tradable unless the caller explicitly allows
it after checking CME's holiday calendar. That keeps every decision
deterministic and on the safe side.

Time without tz files (works on Python 3.8 and on Windows without tzdata):
US daylight time runs from 2:00 a.m. on the second Sunday of March to 2:00
a.m. on the first Sunday of November (rule since 2007). All datetimes here are
naive: UTC when the name says utc, New York otherwise.
"""

import datetime

# The same NYSE dates as trader-alerts (2026 and 2027).
NYSE_HOLIDAYS = {
    "2026-01-01": "New Year's Day",
    "2026-01-19": "Martin Luther King, Jr. Day",
    "2026-02-16": "Washington's Birthday",
    "2026-04-03": "Good Friday",
    "2026-05-25": "Memorial Day",
    "2026-06-19": "Juneteenth National Independence Day",
    "2026-07-03": "Independence Day (observed)",
    "2026-09-07": "Labor Day",
    "2026-11-26": "Thanksgiving Day",
    "2026-12-25": "Christmas Day",
    "2027-01-01": "New Year's Day",
    "2027-01-18": "Martin Luther King, Jr. Day",
    "2027-02-15": "Washington's Birthday",
    "2027-03-26": "Good Friday",
    "2027-05-31": "Memorial Day",
    "2027-06-18": "Juneteenth National Independence Day (observed)",
    "2027-07-05": "Independence Day (observed)",
    "2027-09-06": "Labor Day",
    "2027-11-25": "Thanksgiving Day",
    "2027-12-24": "Christmas Day (observed)",
}
NYSE_EARLY_CLOSE = {
    "2026-11-27": "day after Thanksgiving",
    "2026-12-24": "Christmas Eve",
    "2027-11-26": "day after Thanksgiving",
}
CALENDAR_YEARS = (2026, 2027)

GLOBEX_OPEN = datetime.time(18, 0)
GLOBEX_HALT = datetime.time(17, 0)
RTH_OPEN = datetime.time(9, 30)
RTH_CLOSE = datetime.time(16, 0)


class SessionError(ValueError):
    pass


def _nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def eastern_offset(utc):
    y = utc.year
    start = datetime.datetime.combine(_nth_sunday(y, 3, 2), datetime.time(7, 0))
    end = datetime.datetime.combine(_nth_sunday(y, 11, 1), datetime.time(6, 0))
    return -4 if start <= utc.replace(tzinfo=None) < end else -5


def to_eastern(utc):
    return utc.replace(tzinfo=None) + datetime.timedelta(hours=eastern_offset(utc))


def eastern_to_utc(local):
    """New York wall time -> UTC. A time skipped by the spring change is refused;
    an hour repeated in the autumn takes the first (daylight) reading."""
    for off in (-4, -5):
        utc = local - datetime.timedelta(hours=off)
        if eastern_offset(utc) == off:
            return utc
    raise SessionError("%s does not exist in New York (clocks jump forward)" % local)


def parse_eastern(text):
    """'2026-12-08 10:00' (New York) -> naive UTC."""
    t = (text or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return eastern_to_utc(datetime.datetime.strptime(t, fmt))
        except ValueError:
            pass
    raise SessionError("time must look like 2026-12-08 10:00 (New York), not %r" % text)


def calendar_covers(d):
    return d.year in CALENDAR_YEARS


def trade_date_of(et):
    """The CME trade date for a New York time: from 18:00 it is the next weekday."""
    d = et.date()
    if et.time() >= GLOBEX_OPEN:
        d += datetime.timedelta(days=1)
    while d.weekday() >= 5:
        d += datetime.timedelta(days=1)
    return d


def holiday_flag(trade_date):
    """None, or a reason this trade date needs a verified CME holiday schedule."""
    iso = trade_date.isoformat()
    if iso in NYSE_HOLIDAYS:
        return "NYSE holiday (%s): CME hours not verified" % NYSE_HOLIDAYS[iso]
    if iso in NYSE_EARLY_CLOSE:
        return "NYSE early close (%s): CME hours not verified" % NYSE_EARLY_CLOSE[iso]
    if not calendar_covers(trade_date):
        return "no holiday calendar for %d: add it before trading" % trade_date.year
    return None


def session_info(utc, allow_unverified_holidays=False):
    """Where `utc` falls in the CME week. Returns a dict:
    open (bool), tradable (bool), segment (rth / eth / halt / weekend),
    trade_date, et (New York time), reason."""
    et = to_eastern(utc)
    wd = et.weekday()   # Monday 0 .. Sunday 6
    t = et.time()
    if wd == 5 or (wd == 4 and t >= GLOBEX_HALT) or (wd == 6 and t < GLOBEX_OPEN):
        segment, is_open, reason = "weekend", False, "Globex is closed for the weekend"
    elif GLOBEX_HALT <= t < GLOBEX_OPEN:
        segment, is_open, reason = "halt", False, "daily maintenance halt, 17:00 to 18:00 ET"
    elif wd < 5 and RTH_OPEN <= t < RTH_CLOSE:
        segment, is_open, reason = "rth", True, "regular trading hours"
    else:
        segment, is_open, reason = "eth", True, "extended (overnight) hours"
    td = trade_date_of(et)
    tradable = is_open
    flag = holiday_flag(td) if is_open else None
    if flag:
        reason = flag
        if not allow_unverified_holidays:
            tradable = False
    return {
        "et": et.strftime("%Y-%m-%d %H:%M"),
        "weekday": et.strftime("%A"),
        "segment": segment,
        "open": is_open,
        "tradable": tradable,
        "trade_date": td.isoformat(),
        "holiday_flag": flag,
        "reason": reason,
    }
