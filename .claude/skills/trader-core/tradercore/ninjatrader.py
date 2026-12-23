"""Read historical data files exported from NinjaTrader Desktop (NinjaTrader 8:
Control Center > Tools > Historical Data > Export). Files only: nothing here
connects to NinjaTrader, a data feed or a broker.

Formats, as written in the official NinjaTrader 8 help guide ("Importing
Historical Data" and "Exporting Historical Data", read on 2026-12-23 at
https://ninjatrader.com/support/helpGuides/nt8/importing.htm and exporting.htm):

  minute bars          yyyyMMdd HHmmss;open;high;low;close;volume
  ticks                yyyyMMdd HHmmss;price;volume
  ticks (sub-second)   yyyyMMdd HHmmss fffffff;price;volume
  Tick Replay          yyyyMMdd HHmmss;last;bid;ask;volume
  Tick Replay (sub-s)  yyyyMMdd HHmmss fffffff;last;bid;ask;volume

  * file name: "<instrument>.<Last|Bid|Ask>.txt", e.g. "MNQ 03-27.Last.txt";
    the data type is read from it (or given with data_type). A Bid or Ask file
    holds bid or ask PRICES, not trades: it is never read as trade bars;
  * the guide says an export uses END-of-bar timestamps and the UTC time
    zone. The caller still says tz and stamp (files from other tools use the
    same layout with other conventions); a value that differs from the export
    convention gets a warning.

Still NOT verified: a real export file from the user's installation (the
guide's layout is what is checked). provenance() keeps format_verified False
until the user confirms a file was exported by NinjaTrader 8 itself.

Every line must parse: a bad line rejects the whole file (it can be
quarantined); no line is skipped quietly. A minute or a tick that is not in
the file is never created. Ticks can become one-minute bars (only minutes with
trades) and quotes (from Tick Replay lines, or by merging a Bid and an Ask
file): derived, never invented.
"""

import datetime
import os
import re
from decimal import Decimal, InvalidOperation

from . import contracts as C
from . import session as S

TZS = ("UTC", "America/New_York", "America/Chicago")
STAMPS = ("end", "start")
DATA_TYPES = ("Last", "Bid", "Ask")
EXPORT_TZ, EXPORT_STAMP = "UTC", "end"          # the official export convention
GUIDE = ("https://ninjatrader.com/support/helpGuides/nt8/importing.htm",
         "https://ninjatrader.com/support/helpGuides/nt8/exporting.htm")
NS = 10 ** 9
_TIME = r"^(\d{8}) (\d{6})(?: (\d{7}))?;"
_BAR = re.compile(r"^(\d{8}) (\d{6});([^;]+);([^;]+);([^;]+);([^;]+);(\d+)$")
_REPLAY = re.compile(_TIME + r"([^;]+);([^;]+);([^;]+);(\d+)$")
_TICK = re.compile(_TIME + r"([^;]+);(\d+)$")
_TYPE = re.compile(r"\.(Last|Bid|Ask)\.txt$", re.I)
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


def data_type_from_name(filename):
    m = _TYPE.search(os.path.basename(filename))
    return m.group(1).capitalize() if m else None


def convention_warnings(tz, stamp):
    out = []
    if tz != EXPORT_TZ:
        out.append("NinjaTrader exports are in UTC (official guide); this file is read as %s" % tz)
    if stamp not in (None, EXPORT_STAMP):
        out.append("NinjaTrader exports use end-of-bar timestamps (official guide); read as %s" % stamp)
    return out


def parse(text, tz, stamp=None, bar_seconds=60, data_type="Last"):
    """-> (kind, records). kind: "bars" or "ticks"; a Tick Replay tick also
    carries bid_px_00 / ask_px_00 (the quote at that trade), a plain tick only
    price and size. Bars: ts_event = START of the bar in
    UTC ns. Ticks of a Bid or Ask file: the price is that side's price."""
    if tz not in TZS:
        raise NinjaError("say the export's time zone: one of %s (it is not assumed)" % ", ".join(TZS))
    if data_type not in DATA_TYPES:
        raise NinjaError("data type must be Last, Bid or Ask (from the file name or given)")
    kind, fmt, out = None, None, []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        m = _BAR.match(line)
        r = None if m else _REPLAY.match(line)
        t = None if (m or r) else _TICK.match(line)
        this = "bars" if m else "replay" if r else "ticks" if t else None
        if this is None:
            raise NinjaError("line %d is not a NinjaTrader minute-bar or tick line: %r" % (n, line[:60]))
        if fmt is None:
            fmt = this
            kind = "bars" if this == "bars" else "ticks"
            if kind == "bars" and stamp not in STAMPS:
                raise NinjaError("say whether bar times are the bar's end or start (stamp); it is not assumed")
            if kind == "bars" and data_type != "Last":
                raise NinjaError("%s minute bars are %s prices, not trades: ORB needs Last bars" % (
                    data_type, data_type.lower()))
            if fmt == "replay" and data_type != "Last":
                raise NinjaError("Tick Replay lines belong in a .Last.txt file")
        elif fmt != this:
            raise NinjaError("line %d mixes %s and %s lines in one file" % (n, fmt, this))
        if m:
            ts = _epoch_ns(m.group(1), m.group(2), None, tz)
            if stamp == "end":
                ts -= int(bar_seconds) * NS
            o, h, l, c = (_dec(m.group(k), w, n) for k, w in ((3, "open"), (4, "high"), (5, "low"), (6, "close")))
            out.append({"ts_event": ts, "open": o, "high": h, "low": l, "close": c, "volume": int(m.group(7))})
        elif r:
            ts = _epoch_ns(r.group(1), r.group(2), r.group(3), tz)
            out.append({"ts_event": ts, "price": _dec(r.group(4), "last", n), "bid_px_00": _dec(r.group(5), "bid", n),
                        "ask_px_00": _dec(r.group(6), "ask", n), "size": int(r.group(7))})
        else:
            ts = _epoch_ns(t.group(1), t.group(2), t.group(3), tz)
            out.append({"ts_event": ts, "price": _dec(t.group(4), "price", n), "size": int(t.group(5)),
                        "side": data_type})
    if kind is None:
        raise NinjaError("the file has no data lines")
    return kind, out


def merge_bid_ask(bid_ticks, ask_ticks):
    """Top-of-book quotes from a Bid file and an Ask file: each change of one
    side makes a quote with the other side's LAST known price. Before both
    sides have been seen there is no quote (nothing is filled in); at the
    same timestamp the bid change is applied before the ask change."""
    ev = [(t["ts_event"], 0, t["price"]) for t in bid_ticks] + [(t["ts_event"], 1, t["price"]) for t in ask_ticks]
    bid = ask = None
    out = []
    for ts, side, px in sorted(ev, key=lambda x: (x[0], x[1])):
        if side == 0:
            bid = px
        else:
            ask = px
        if bid is not None and ask is not None:
            out.append({"ts_event": ts, "bid_px_00": bid, "ask_px_00": ask})
    return out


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
    """Top-of-book records for dataquality.check_quotes, from Tick Replay lines
    (the bid and ask current at each trade). Plain ticks carry no quote."""
    return [{"ts_event": t["ts_event"], "bid_px_00": t["bid_px_00"], "ask_px_00": t["ask_px_00"]} for t in ticks
            if "bid_px_00" in t]


def provenance(path, provider, tz, stamp, kind):
    if not (provider or "").strip():
        raise NinjaError("say which data connection recorded the export (provider); it becomes the source")
    return {"kind": "historical", "vendor": "ninjatrader-export", "provider": provider,
            "source": "NinjaTrader export %s (%s, recorded by %s, times %s%s)"
                      % (os.path.basename(path), kind, provider, tz, ", bar %s" % stamp if stamp else ""),
            "format_verified": False, "format_reference": list(GUIDE),
            "note": "line layout checked against the official NinjaTrader 8 help guide; a real export from the "
                    "user's installation is still to be checked (format_verified false)"}
