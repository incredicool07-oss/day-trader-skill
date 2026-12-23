"""Phase 2A.1: read historical data files exported from NinjaTrader Desktop
(Tools > Historical Data > Export). Files only: nothing here connects to
NinjaTrader, a data feed or a broker.

Line formats read (semicolon-separated text, as NinjaTrader exports them):

  minute bars  yyyyMMdd HHmmss;open;high;low;close;volume
  ticks        yyyyMMdd HHmmss fffffff;last;bid;ask;volume

NOT VERIFIED here, so the caller must say it (nothing is assumed):
  * tz     the time zone of the timestamps: "UTC", "America/New_York" or
           "America/Chicago" (NinjaTrader can export in the PC's or a chosen
           time zone);
  * stamp  for bars, whether the time is the bar's END (NinjaTrader's usual
           convention) or its START.
  * the data provider behind the export (the connection that recorded it),
    which becomes the provenance source.

Every line must parse: a bad line is an error and the whole file is
rejected (it can be quarantined); no line is skipped quietly. A minute or a
tick that is not in the file is not created. Ticks can be turned into
one-minute bars (only minutes that have trades) and into top-of-book quotes
for the spread check: derived, never invented.
"""

import datetime
import os
import re
from decimal import Decimal, InvalidOperation

from . import contracts as C
from . import session as S

TZS = ("UTC", "America/New_York", "America/Chicago")
STAMPS = ("end", "start")
NS = 10 ** 9
_BAR = re.compile(r"^(\d{8}) (\d{6});([^;]+);([^;]+);([^;]+);([^;]+);(\d+)$")
_TICK = re.compile(r"^(\d{8}) (\d{6}) (\d{7});([^;]+);([^;]+);([^;]+);(\d+)$")
_NAME = re.compile(r"^([A-Z]{1,3}) (\d{2})-(\d{2})\b")


class NinjaError(ValueError):
    pass


def _epoch_ns(day, hms, frac7, tz):
    local = datetime.datetime.strptime(day + hms, "%Y%m%d%H%M%S")
    if tz == "UTC":
        utc = local
    elif tz == "America/New_York":
        utc = S.eastern_to_utc(local)
    elif tz == "America/Chicago":
        utc = S.eastern_to_utc(local + datetime.timedelta(hours=1))   # Central is always Eastern - 1 h
    else:
        raise NinjaError("tz must be one of %s" % ", ".join(TZS))
    secs = int((utc - datetime.datetime(1970, 1, 1)).total_seconds())
    return secs * NS + int(frac7 or 0) * 100


def _dec(text, what, n):
    try:
        v = Decimal(text.strip())
    except InvalidOperation:
        raise NinjaError("line %d: %s %r is not a number" % (n, what, text))
    if not v.is_finite() or v <= 0:
        raise NinjaError("line %d: %s %r must be a positive price" % (n, what, text))
    return v


def contract_from_name(filename):
    """'MNQ 03-27.Last.txt' -> 'MNQH27', or None when the name does not say."""
    m = _NAME.match(os.path.basename(filename))
    if not m or m.group(1) not in C.SPECS:
        return None
    return "%s%s%s" % (m.group(1), C.CODE_OF_MONTH[int(m.group(2))], m.group(3))


def parse(text, tz, stamp=None, bar_seconds=60):
    """-> (kind "bars" | "ticks", records). Bars: ts_event = START of the bar
    in UTC ns, open/high/low/close as Decimals, volume. Ticks: ts_event,
    price, bid_px_00, ask_px_00, size."""
    if tz not in TZS:
        raise NinjaError("say the export's time zone: one of %s (it is not assumed)" % ", ".join(TZS))
    kind, out = None, []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        m = _BAR.match(line)
        t = None if m else _TICK.match(line)
        this = "bars" if m else "ticks" if t else None
        if this is None:
            raise NinjaError("line %d is not a NinjaTrader minute-bar or tick line: %r" % (n, line[:60]))
        if kind is None:
            kind = this
            if kind == "bars" and stamp not in STAMPS:
                raise NinjaError("say whether bar times are the bar's end or start (stamp); it is not assumed")
        elif kind != this:
            raise NinjaError("line %d mixes bars and ticks in one file" % n)
        if m:
            ts = _epoch_ns(m.group(1), m.group(2), None, tz)
            if stamp == "end":
                ts -= int(bar_seconds) * NS
            o, h, l, c = (_dec(m.group(k), w, n) for k, w in ((3, "open"), (4, "high"), (5, "low"), (6, "close")))
            out.append({"ts_event": ts, "open": o, "high": h, "low": l, "close": c, "volume": int(m.group(7))})
        else:
            ts = _epoch_ns(t.group(1), t.group(2), t.group(3), tz)
            out.append({"ts_event": ts, "price": _dec(t.group(4), "last", n), "bid_px_00": _dec(t.group(5), "bid", n),
                        "ask_px_00": _dec(t.group(6), "ask", n), "size": int(t.group(7))})
    if kind is None:
        raise NinjaError("the file has no data lines")
    return kind, out


def ticks_to_bars(ticks):
    """One-minute OHLCV bars from trades. Only minutes with at least one trade
    get a bar, like an exchange's own one-minute bars."""
    bars = {}
    for t in sorted(ticks, key=lambda x: x["ts_event"]):
        k = t["ts_event"] - t["ts_event"] % (60 * NS)
        p = t["price"]
        b = bars.get(k)
        if b is None:
            bars[k] = {"ts_event": k, "open": p, "high": p, "low": p, "close": p, "volume": int(t["size"])}
        else:
            b["high"], b["low"], b["close"] = max(b["high"], p), min(b["low"], p), p
            b["volume"] += int(t["size"])
    return [bars[k] for k in sorted(bars)]


def ticks_to_quotes(ticks):
    """Top-of-book records for dataquality.check_quotes (bid and ask as recorded with each trade)."""
    return [{"ts_event": t["ts_event"], "bid_px_00": t["bid_px_00"], "ask_px_00": t["ask_px_00"]} for t in ticks]


def provenance(path, provider, tz, stamp, kind):
    if not (provider or "").strip():
        raise NinjaError("say which data connection recorded the export (provider); it becomes the source")
    return {"kind": "historical", "vendor": "ninjatrader-export", "provider": provider,
            "source": "NinjaTrader export %s (%s, recorded by %s, times %s%s)"
                      % (os.path.basename(path), kind, provider, tz, ", bar %s" % stamp if stamp else ""),
            "format_verified": False,
            "note": "export format and time stamping as declared by the user; check against the platform"}
