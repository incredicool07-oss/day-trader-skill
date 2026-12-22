"""Phase 2A: NYSE holiday and early-close dates for any year, computed from the
published rules, so that the data checks can cover 60 months of history.

The rules (NYSE Rule 7.2 holidays, as applied since 2022 when Juneteenth was
added):
  * New Year's Day, Martin Luther King Jr. Day (3rd Monday of January),
    Washington's Birthday (3rd Monday of February), Good Friday, Memorial Day
    (last Monday of May), Juneteenth (from 2022), Independence Day, Labor Day
    (1st Monday of September), Thanksgiving (4th Thursday of November),
    Christmas Day.
  * A holiday on a Saturday is observed the Friday before, one on a Sunday the
    Monday after. Exception: New Year's Day on a Saturday is NOT observed on
    the Friday before (that Friday ends the previous year).
  * Early closes (1:00 p.m.): the day after Thanksgiving, Christmas Eve when it
    is a Monday to Thursday, and July 3 when it is a Monday to Thursday.
  * One-off closures are listed by hand in EXCEPTIONS.

The 2026 and 2027 results are checked by a test against the hand-written table
in tradercore.session. These are NYSE dates. CME equity-index futures usually
trade on shortened hours on these days, but the CME holiday hours are NOT
verified here: every check that meets one of these dates says so and treats a
quiet market as unverified, never as an error or a success.
"""

import datetime

FIRST_JUNETEENTH = 2022

EXCEPTIONS = {
    "2025-01-09": "National Day of Mourning for President Jimmy Carter (NYSE closed)",
}


def _nth_weekday(year, month, weekday, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(weekday - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def _last_weekday(year, month, weekday):
    nxt = datetime.date(year + (month == 12), month % 12 + 1, 1)
    d = nxt - datetime.timedelta(days=1)
    return d - datetime.timedelta(days=(d.weekday() - weekday) % 7)


def easter(year):
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return datetime.date(year, month, day)


def _observed(d):
    if d.weekday() == 5:
        return d - datetime.timedelta(days=1)
    if d.weekday() == 6:
        return d + datetime.timedelta(days=1)
    return d


def nyse_holidays(year):
    """{iso date: name} of the NYSE full closures in `year`."""
    out = {}
    ny = datetime.date(year, 1, 1)
    if ny.weekday() != 5:
        out[_observed(ny).isoformat()] = "New Year's Day" + (" (observed)" if ny.weekday() == 6 else "")
    out[_nth_weekday(year, 1, 0, 3).isoformat()] = "Martin Luther King, Jr. Day"
    out[_nth_weekday(year, 2, 0, 3).isoformat()] = "Washington's Birthday"
    out[(easter(year) - datetime.timedelta(days=2)).isoformat()] = "Good Friday"
    out[_last_weekday(year, 5, 0).isoformat()] = "Memorial Day"
    fixed = [(7, 4, "Independence Day"), (12, 25, "Christmas Day")]
    if year >= FIRST_JUNETEENTH:
        fixed.insert(0, (6, 19, "Juneteenth National Independence Day"))
    for month, day, name in fixed:
        d = datetime.date(year, month, day)
        o = _observed(d)
        out[o.isoformat()] = name + (" (observed)" if o != d else "")
    out[_nth_weekday(year, 9, 0, 1).isoformat()] = "Labor Day"
    out[_nth_weekday(year, 11, 3, 4).isoformat()] = "Thanksgiving Day"
    for iso, name in EXCEPTIONS.items():
        if iso.startswith("%04d-" % year):
            out[iso] = name
    return dict(sorted(out.items()))


def nyse_early_closes(year):
    """{iso date: reason} of the NYSE 1:00 p.m. closes in `year`."""
    out = {}
    thanks = _nth_weekday(year, 11, 3, 4)
    out[(thanks + datetime.timedelta(days=1)).isoformat()] = "day after Thanksgiving"
    for month, day, name in ((7, 3, "day before Independence Day"), (12, 24, "Christmas Eve")):
        d = datetime.date(year, month, day)
        if d.weekday() <= 3:
            out[d.isoformat()] = name
    full = nyse_holidays(year)
    return dict(sorted((k, v) for k, v in out.items() if k not in full))


def flag(trade_date):
    """None, or why a trade date has unverified CME hours (holiday or early close)."""
    iso = trade_date.isoformat()
    h = nyse_holidays(trade_date.year)
    if iso in h:
        return "holiday", "NYSE holiday (%s): CME hours not verified" % h[iso]
    e = nyse_early_closes(trade_date.year)
    if iso in e:
        return "early_close", "NYSE early close (%s): CME hours not verified" % e[iso]
    return None
