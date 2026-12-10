"""Check price bars BEFORE any signal is computed from them.

check_bars() takes plain bars ({"t", "o", "h", "l", "c", "v"}, numbers or
strings) and returns a report:

  {"ok": bool, "errors": [...], "warnings": [...], "stats": {...}}

Errors stop the signal (the tools report "invalid-data", never a trigger):

  empty             no bars at all
  price             a price at or below zero, or not a number
  ohlc              low above open/close or high below them
  order             a timestamp out of order or repeated
  grid              a timestamp off the bar interval (e.g. 10:49:45 on 5m bars)
  future            a bar that starts after `now` (clock skew or bad data)
  tick              a futures price off the contract's tick grid
  volume            negative volume
  spike             a bar whose range is over spike_x (25) times the median
                    range of the series: a bad print or a flash crash; either
                    way nothing to trade on

Warnings are shown but do not stop it:

  gap               missing bars inside the series
  zero_volume       bars with no volume (thin or broken feed)
  wide_bar          a bar over warn_x (10) times the median range. Opening
                    bars do this on real days (TSLA's 9:30 bar on 2026-09-25
                    was 18x), so it is shown, not blocked

Exact decimal comparisons, no tolerance games: numbers are read with
Decimal(str(x)), so 6000.25 stays 6000.25.
"""

from decimal import Decimal, InvalidOperation

SPIKE_X = Decimal(25)
WARN_X = Decimal(10)
MIN_BARS_FOR_SPIKE = 8


def _d(x):
    if isinstance(x, bool):
        raise InvalidOperation
    return Decimal(str(x))


def _median(values):
    s = sorted(values)
    n = len(s)
    if n == 0:
        return None
    mid = n // 2
    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2


def check_bars(bars, interval_seconds, now_epoch=None, tick_size=None, spike_x=SPIKE_X, warn_x=WARN_X):
    errors, warnings = [], []
    stats = {"bars": len(bars or []), "gaps": 0, "zero_volume": 0}
    if not bars:
        return {"ok": False, "errors": ["empty: no bars"], "warnings": [], "stats": stats}
    step = int(interval_seconds)
    tick = _d(tick_size) if tick_size is not None else None
    ranges, last_t = [], None
    for i, b in enumerate(bars):
        try:
            t = int(b["t"])
            o, h, l, c = (_d(b[k]) for k in ("o", "h", "l", "c"))
        except (KeyError, TypeError, ValueError, InvalidOperation):
            errors.append("price: bar %d is missing a field or has a non-number" % i)
            continue
        if not all(x.is_finite() for x in (o, h, l, c)) or min(o, h, l, c) <= 0:
            errors.append("price: bar %d has a price at or below zero" % i)
            continue
        if l > min(o, c) or h < max(o, c) or l > h:
            errors.append("ohlc: bar %d is inconsistent (o %s h %s l %s c %s)" % (i, o, h, l, c))
        if t % step:
            errors.append("grid: bar %d starts at %d, off the %d-second grid" % (i, t, step))
        if last_t is not None:
            if t <= last_t:
                errors.append("order: bar %d (%d) is not after the bar before it (%d)" % (i, t, last_t))
            elif t - last_t > step:
                stats["gaps"] += (t - last_t) // step - 1
        if now_epoch is not None and t > int(now_epoch):
            errors.append("future: bar %d starts after now (%d > %d): clock or data is wrong" % (i, t, int(now_epoch)))
        if tick is not None:
            for name, x in (("o", o), ("h", h), ("l", l), ("c", c)):
                if (x / tick) != (x / tick).to_integral_value():
                    errors.append("tick: bar %d %s %s is off the %s tick grid" % (i, name, x, tick))
                    break
        v = b.get("v", 0) or 0
        try:
            v = int(v)
        except (TypeError, ValueError):
            v = -1
        if v < 0:
            errors.append("volume: bar %d has negative or unreadable volume" % i)
        elif v == 0:
            stats["zero_volume"] += 1
        ranges.append((i, h - l))
        last_t = t if last_t is None or t > last_t else last_t
    if len(ranges) >= MIN_BARS_FOR_SPIKE:
        med = _median([r for _, r in ranges if r > 0])
        if med:
            for i, r in ranges:
                if r > med * _d(spike_x):
                    errors.append("spike: bar %d range %s is over %sx the median range %s" % (i, r, spike_x, med))
                elif r > med * _d(warn_x):
                    warnings.append("wide_bar: bar %d range %s is over %sx the median range %s" % (i, r, warn_x, med))
            stats["median_range"] = str(med)
    if stats["gaps"]:
        warnings.append("gap: %d missing bar(s) inside the series" % stats["gaps"])
    if stats["zero_volume"]:
        warnings.append("zero_volume: %d bar(s) with no volume" % stats["zero_volume"])
    return {"ok": not errors, "errors": errors, "warnings": warnings, "stats": stats}


def summary(report):
    if report["ok"]:
        return "data checked: %d bars, no errors%s" % (
            report["stats"]["bars"], (" (" + "; ".join(report["warnings"]) + ")") if report["warnings"] else "")
    return "data rejected: " + "; ".join(report["errors"][:3]) + (
        " (+%d more)" % (len(report["errors"]) - 3) if len(report["errors"]) > 3 else "")
