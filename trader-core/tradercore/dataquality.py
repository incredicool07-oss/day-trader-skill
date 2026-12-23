"""Phase 2A: quality checks for historical futures data (Databento GLBX.MDP3
records, decoded by tradercore.databento).

check_bars(): one-minute OHLCV bars of ONE instrument (or of a continuous
series). Finds:
  * conflicting duplicates (same minute, different values: an error) and
    exact duplicates (repeated record: a warning, the copy is ignored);
  * times out of order and times not on a whole minute;
  * impossible bars (low above open/close, high below them, zero volume) and
    prices off the contract's tick grid;
  * bars outside Globex hours (weekend, the 17:00-18:00 ET daily halt);
  * bars on NYSE holidays and early closes (CME hours there are unverified);
  * late records (ts_recv - ts_event over a limit) and a stale feed;
  * missing minutes, each run CLASSIFIED (see below);
  * data after a contract's expiry, roll days of a continuous series, and the
    price jump at each roll.

Missing minute is not the same as missing data. Databento publishes a
one-minute bar only for a minute with at least one trade, so a quiet minute
has no bar. A run of missing minutes is classified with the evidence given,
strongest first:
  holiday_unverified  the trade date is an NYSE holiday or early close;
  feed_failure        the vendor marks the day degraded / missing / pending
                      (metadata.get_dataset_condition), or the tick feed shows
                      a sequence-number gap over the run;
  trading_halt        the status schema shows the instrument halted;
  no_trades           the book was quoted (mbp-1 / bbo updates) during the run
                      but nobody traded: a real quiet market, not a fault;
  feed_failure_suspected  during regular hours EVERY instrument given was
                      silent for FEED_SILENCE_MIN minutes or more (MNQ, MES,
                      NQ and ES never all stop trading together in RTH);
  unexplained         no evidence either way. Never counted as "no trades".

The verdict is "rejected" when there is any error or any feed failure (proven
or suspected), "usable_with_warnings" when only warnings or unexplained gaps
remain, and "usable" otherwise. Rejected data is never evidence.
"""

import datetime
from decimal import Decimal

from . import contracts as C
from . import holidays as HO
from . import session as S

NS = 10 ** 9
MIN_NS = 60 * NS
FEED_SILENCE_MIN = 3
MAX_DELAY_NS = 5 * NS


def _utc(ns):
    return datetime.datetime(1970, 1, 1) + datetime.timedelta(microseconds=ns // 1000)


def _min_key(ns):
    return ns - ns % MIN_NS


def _seg(ns):
    """(segment, trade_date) of a time, without the 2026/2027 holiday limit."""
    et = S.to_eastern(_utc(ns))
    wd, t = et.weekday(), et.time()
    if wd == 5 or (wd == 4 and t >= S.GLOBEX_HALT) or (wd == 6 and t < S.GLOBEX_OPEN):
        seg = "weekend"
    elif S.GLOBEX_HALT <= t < S.GLOBEX_OPEN:
        seg = "halt"
    elif wd < 5 and S.RTH_OPEN <= t < S.RTH_CLOSE:
        seg = "rth"
    else:
        seg = "eth"
    return seg, S.trade_date_of(et)


def _iso_ns(ns):
    return _utc(ns).strftime("%Y-%m-%dT%H:%M:%SZ")


def contract_year(digit_or_year, near):
    """The year of a contract code's year part, nearest to the date `near`."""
    s = str(digit_or_year)
    if len(s) == 4:
        return int(s)
    if len(s) == 2:
        return 2000 + int(s)
    d = int(s)
    base = near.year - near.year % 10 + d
    return min((base - 10, base, base + 10), key=lambda y: abs(y - near.year))


def contract_of(raw_symbol, near):
    m = C._CONTRACT.match((raw_symbol or "").strip().upper())
    if not m or m.group(1) not in C.SPECS:
        return None
    return C.Contract(C.SPECS[m.group(1)], contract_year(m.group(3), near), C.MONTH_OF_CODE[m.group(2)])


class Report(object):
    def __init__(self):
        self.errors, self.warnings, self.info, self.gaps = [], [], [], []
        self.counts = {}

    def add(self, level, code, msg, at=None):
        bucket = {"error": self.errors, "warning": self.warnings, "info": self.info}[level]
        self.counts[code] = self.counts.get(code, 0) + 1
        if self.counts[code] <= 20:                    # keep reports readable
            bucket.append({"code": code, "at": at, "message": msg})

    def verdict(self):
        failed = [g for g in self.gaps if g["class"] in ("feed_failure", "feed_failure_suspected")]
        if self.errors or failed:
            return "rejected"
        if self.warnings or any(g["class"] == "unexplained" for g in self.gaps):
            return "usable_with_warnings"
        return "usable"

    def as_dict(self):
        by_class = {}
        for g in self.gaps:
            by_class[g["class"]] = by_class.get(g["class"], 0) + g["minutes"]
        return {"verdict": self.verdict(), "evidence": self.verdict() != "rejected",
                "errors": self.errors, "warnings": self.warnings, "info": self.info, "counts": self.counts,
                "gaps": self.gaps[:200], "gap_runs": len(self.gaps), "missing_minutes_by_class": by_class}


def _in_any(ranges, a, b):
    return any(s < b and a < e for s, e in ranges or ())


def classify_gap(start_ns, end_ns, seg, trade_date, evidence):
    """Class and the evidence used, for missing minutes [start_ns, end_ns)."""
    ev = evidence or {}
    hf = HO.flag(trade_date)
    if hf:
        return "holiday_unverified", hf[1]
    cond = (ev.get("condition") or {})
    for ns in (start_ns, end_ns - 1):
        c = cond.get(_utc(ns).date().isoformat())
        if c and c != "available":
            return "feed_failure", "vendor condition %r for %s" % (c, _utc(ns).date())
    if _in_any(ev.get("sequence_gaps"), start_ns, end_ns):
        return "feed_failure", "sequence-number gap in the tick feed"
    if _in_any(ev.get("halts"), start_ns, end_ns):
        return "trading_halt", "status schema: halted"
    quotes = ev.get("quote_minutes")
    if quotes is not None:
        k = start_ns
        while k < end_ns:
            if k in quotes:
                return "no_trades", "the book was quoted, no trade printed"
            k += MIN_NS
    peers = ev.get("peer_minutes")
    if peers is not None:
        k, any_peer = start_ns, False
        while k < end_ns:
            if k in peers:
                any_peer = True
                break
            k += MIN_NS
        minutes = (end_ns - start_ns) // MIN_NS
        if not any_peer and seg == "rth" and minutes >= FEED_SILENCE_MIN:
            return "feed_failure_suspected", "every instrument silent for %d minutes in regular hours" % minutes
        if any_peer:
            return "unexplained", "other instruments traded; no quotes given to prove a quiet market"
    return "unexplained", "no quotes, status or vendor condition given"


def check_bars(bars, root=None, now_ns=None, window=None, evidence=None, max_delay_ns=MAX_DELAY_NS,
               stale_after_ns=None, continuous=False):
    """bars: dicts with ts_event (int ns), open/high/low/close (Decimal), volume,
    optional ts_recv, instrument_id, symbol (raw contract code). window:
    (start_ns, end_ns) to search for missing minutes; default first..last bar."""
    rep = Report()
    spec = C.get_spec(root) if root else None
    seen = {}
    clean = []
    last = None
    for i, b in enumerate(bars):
        ts = b.get("ts_event")
        if not isinstance(ts, int):
            rep.add("error", "bad_time", "record %d has no integer ts_event" % i)
            continue
        at = _iso_ns(ts)
        key = (b.get("instrument_id"), ts)
        sig = tuple(str(b.get(k)) for k in ("open", "high", "low", "close", "volume"))
        if key in seen:
            if seen[key] == sig:
                rep.add("warning", "duplicate", "exact duplicate ignored", at)
            else:
                rep.add("error", "conflicting_duplicate", "two different bars for the same minute", at)
            continue
        seen[key] = sig
        if last is not None and ts < last:
            rep.add("error", "out_of_order", "time goes backwards", at)
        last = ts if last is None else max(last, ts)
        if ts % MIN_NS:
            rep.add("error", "not_on_minute", "a one-minute bar must start on a whole minute", at)
        o, h, l, c = (b.get(k) for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c):
            rep.add("error", "missing_price", "a price is missing", at)
            continue
        if not (l <= min(o, c) and h >= max(o, c) and l <= h):
            rep.add("error", "impossible_bar", "high/low do not contain open/close", at)
        if not b.get("volume"):
            rep.add("warning", "zero_volume", "a published bar should have at least one trade", at)
        if spec is not None:
            for v in (o, h, l, c):
                if Decimal(v) % spec.tick_size:
                    rep.add("error", "off_tick", "price %s is not on the %s tick" % (v, spec.tick_size), at)
                    break
        seg, td = _seg(ts)
        if seg in ("weekend", "halt"):
            rep.add("error", "outside_hours", "bar during the %s" % seg, at)
        hf = HO.flag(td)
        if hf:
            rep.add("info", hf[0], hf[1], at)
        rc = b.get("ts_recv")
        if isinstance(rc, int) and rc - ts > max_delay_ns + MIN_NS:
            rep.add("warning", "delayed", "received %.1f s after the bar closed" % ((rc - ts - MIN_NS) / NS), at)
        sym = b.get("symbol") or b.get("raw_symbol")
        if sym:
            ct = contract_of(sym, td)
            if ct is not None and td > ct.expiry:
                rep.add("error", "after_expiry", "%s expired on %s" % (ct.code, ct.expiry), at)
        clean.append(b)
    if now_ns is not None and stale_after_ns is not None and last is not None and now_ns - last > stale_after_ns:
        rep.add("warning", "stale", "the last bar is %d s old" % ((now_ns - last) // NS))
    _gaps(rep, clean, window, evidence)
    if continuous:
        _rolls(rep, clean)
    return rep.as_dict()


def _gaps(rep, bars, window, evidence):
    have = set(_min_key(b["ts_event"]) for b in bars)
    if window:
        a, z = _min_key(window[0]), window[1]
    elif bars:
        a, z = min(have), max(have) + MIN_NS
    else:
        return
    run_start = run_seg = run_td = None
    k = a
    while k < z:
        seg, td = _seg(k)
        missing = seg in ("rth", "eth") and k not in have
        if missing and run_start is not None and (td != run_td or (seg == "rth") != (run_seg == "rth")):
            _close(rep, run_start, k, run_seg, run_td, evidence)
            run_start = None
        if missing and run_start is None:
            run_start, run_seg, run_td = k, seg, td
        elif not missing and run_start is not None:
            _close(rep, run_start, k, run_seg, run_td, evidence)
            run_start = None
        k += MIN_NS
    if run_start is not None:
        _close(rep, run_start, z, run_seg, run_td, evidence)


def _close(rep, a, z, seg, td, evidence):
    cls, why = classify_gap(a, z, seg, td, evidence)
    rep.gaps.append({"start": _iso_ns(a), "end": _iso_ns(z), "minutes": (z - a) // MIN_NS, "segment": seg,
                     "trade_date": td.isoformat(), "class": cls, "evidence": why})


def _rolls(rep, bars):
    """Continuous series: where the underlying contract changes, compare the
    change with the calendar roll rule and report the price jump."""
    prev = None
    for b in sorted(bars, key=lambda x: x["ts_event"]):
        sym = b.get("raw_symbol") or b.get("symbol")
        if prev is not None and sym != prev[0]:
            seg, td = _seg(b["ts_event"])
            ct = contract_of(sym, td)
            front = C.front_contract(ct.spec.root, td) if ct else None
            jump = Decimal(b["open"]) - Decimal(prev[1])
            msg = "roll %s -> %s on %s, price jump %s" % (prev[0], sym, td, jump)
            if front is not None and front.code != ct.code:
                msg += "; the calendar rule's front contract that day is %s" % front.code
            rep.add("warning", "roll", msg + ". Never splice raw prices across a roll in a backtest: use "
                    "per-contract data or back-adjust", _iso_ns(b["ts_event"]))
        prev = (sym, b["close"])


def check_sequence(records, complete_channel=False):
    """Tick records (trades / mbp / mbo) with `sequence`: numbers going
    backwards are an error; holes are a feed failure only when the records are
    the COMPLETE channel (a single instrument's numbers have normal holes,
    because the exchange numbers a whole channel). Returns
    (report dict, gaps as (start_ns, end_ns) for classify_gap)."""
    rep = Report()
    last = {}
    gaps = []
    for r in records:
        key = r.get("channel_id", r.get("instrument_id"))
        seq, ts = r.get("sequence"), r.get("ts_recv", r.get("ts_event"))
        if not isinstance(seq, int):
            rep.add("error", "no_sequence", "record without a sequence number")
            continue
        if key in last:
            pseq, pts = last[key]
            if seq < pseq:
                rep.add("error", "sequence_backwards", "sequence %d after %d" % (seq, pseq), _iso_ns(ts))
            elif seq == pseq:
                rep.add("info", "same_sequence", "several records in one exchange message", _iso_ns(ts))
            elif complete_channel and seq > pseq + 1:
                rep.add("error", "sequence_gap", "%d messages lost" % (seq - pseq - 1), _iso_ns(ts))
                gaps.append((pts, ts))
        last[key] = (max(seq, last.get(key, (seq, ts))[0]), ts)
    return rep.as_dict(), gaps


def condition_map(rows):
    """{date: condition} from metadata.get_dataset_condition rows."""
    return dict((r.get("date"), r.get("condition")) for r in rows or [])


# ------------------------------------------------------------------ Phase 2A.1: quotes and liquidity

MAX_SPREAD_TICKS = 2          # default for the signal check; a profile or a call may set its own
MIN_VOLUME_PER_MINUTE = 50    # default liquidity floor on one-minute bars, contracts


def check_quotes(quotes, root, max_spread_ticks=MAX_SPREAD_TICKS):
    """Top-of-book records (mbp-1 / bbo, or a NinjaTrader tick export) with
    ts_event, bid_px_00, ask_px_00 and optionally bid_sz_00 / ask_sz_00.
    A missing side is reported, never filled in. Returns the report plus the
    spread of every minute: {minute_ns: {"max_ticks", "last_ticks", "quotes",
    "one_sided"}}."""
    rep = Report()
    spec = C.get_spec(root)
    minutes = {}
    last = None
    for i, q in enumerate(quotes):
        ts = q.get("ts_event")
        if not isinstance(ts, int):
            rep.add("error", "bad_time", "quote %d has no integer ts_event" % i)
            continue
        at = _iso_ns(ts)
        if last is not None and ts < last:
            rep.add("error", "out_of_order", "time goes backwards", at)
        last = ts if last is None else max(last, ts)
        k = _min_key(ts)
        m = minutes.setdefault(k, {"max_ticks": None, "last_ticks": None, "quotes": 0, "one_sided": 0,
                                   "crossed": 0})
        m["quotes"] += 1
        bid, ask = q.get("bid_px_00"), q.get("ask_px_00")
        if bid is None or ask is None:
            m["one_sided"] += 1
            rep.add("warning", "one_sided", "the %s side is missing (not filled in)"
                    % ("bid" if bid is None else "ask"), at)
            continue
        bid, ask = Decimal(bid), Decimal(ask)
        if bid % spec.tick_size or ask % spec.tick_size:
            rep.add("error", "off_tick", "bid %s / ask %s off the %s tick" % (bid, ask, spec.tick_size), at)
            continue
        if bid > ask:
            m["crossed"] += 1
            rep.add("error", "crossed_book", "bid %s above ask %s" % (bid, ask), at)
            continue
        if bid == ask:
            rep.add("warning", "locked_book", "bid equals ask (%s)" % bid, at)
        for side in ("bid_sz_00", "ask_sz_00"):
            if side in q and q[side] is not None and int(q[side]) <= 0:
                rep.add("warning", "zero_size", "%s is %s" % (side, q[side]), at)
        ticks = int((ask - bid) / spec.tick_size)
        m["last_ticks"] = ticks
        m["max_ticks"] = ticks if m["max_ticks"] is None else max(m["max_ticks"], ticks)
        if ticks > int(max_spread_ticks):
            rep.add("warning", "wide_spread", "spread %d ticks, limit %d" % (ticks, int(max_spread_ticks)), at)
    out = rep.as_dict()
    out["spread_by_minute"] = minutes
    out["max_spread_ticks_limit"] = int(max_spread_ticks)
    return out


def spread_check(spread_by_minute, minute_ns, max_spread_ticks=MAX_SPREAD_TICKS):
    """(ok, detail) for a signal at `minute_ns`: needs a two-sided, uncrossed
    quote in that minute with a spread within the limit. No quote is a fail."""
    m = (spread_by_minute or {}).get(_min_key(int(minute_ns)))
    if not m or m["max_ticks"] is None:
        return False, "no two-sided quote in that minute: the spread is unknown"
    if m.get("crossed"):
        return False, "crossed book in that minute"
    if m["max_ticks"] > int(max_spread_ticks):
        return False, "spread reached %d ticks, the limit is %d" % (m["max_ticks"], int(max_spread_ticks))
    return True, "spread %d tick(s) at most, limit %d" % (m["max_ticks"], int(max_spread_ticks))


def liquidity_check(bars, upto_ns, lookback_minutes=5, min_volume=MIN_VOLUME_PER_MINUTE):
    """(ok, detail): the completed one-minute bars in the `lookback_minutes`
    before `upto_ns` must each trade at least `min_volume` contracts. A minute
    with no bar has no volume: it fails (absent data is not assumed liquid)."""
    vol = dict((_min_key(b["ts_event"]), int(b.get("volume") or 0)) for b in bars)
    end = _min_key(int(upto_ns))
    thin = []
    for k in range(1, int(lookback_minutes) + 1):
        t = end - k * MIN_NS
        if vol.get(t, 0) < int(min_volume):
            thin.append((_iso_ns(t), vol.get(t, 0)))
    if thin:
        return False, "%d of the last %d minutes under %d contracts (first: %s with %d)" % (
            len(thin), int(lookback_minutes), int(min_volume), thin[0][0], thin[0][1])
    return True, "each of the last %d minutes traded %d contracts or more" % (int(lookback_minutes),
                                                                              int(min_volume))
