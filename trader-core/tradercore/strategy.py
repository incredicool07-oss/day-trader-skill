"""Phase 2A.1: versioned, reproducible strategies. ORB v1 is the reference.

ONE engine takes the decisions, bar by bar, for both the backtest and the
simulated route, so the two cannot drift apart:

  eng = Engine(spec, root, trade_date, calendar, quotes=..., policy=...)
  for bar in bars:              # completed one-minute bars, in time order
      eng.on_bar(bar)           # decides only from the bars given so far
  day = eng.finish()            # end of data: the day's result

  run_day(...) is exactly that loop (the backtest); the route feeds the same
  Engine one bar at a time as each bar completes, and eng.signal is the entry
  it would hand to trader-exit / trader-risk (plan_for_route).

No look-ahead: on_bar(bar) can only see bars already given. A signal is taken
on a COMPLETED bar and filled at the open of the NEXT bar, which is not known
when the signal is made. The tests feed future bars that differ and check
that every decision up to a time is unchanged.

Rules (trader-prop/strategies/orb-v1.json, sha256 identifies the version;
orb-v2.json is the same plus day_filters: no trade on FOMC decision days):
  * opening range: the bars starting 09:30 .. 09:30 + N - 1 (N minutes); a
    missing minute makes the day "no trade" (never filled in);
  * entry: the first bar that closes beyond the range, closing inside the
    entry window; one attempt a day; filled at the next bar's open;
  * invalidation: range width outside min/max ticks, next bar missing, next
    open back inside the range, economic-calendar window, spread / liquidity /
    data checks (tradercore.signals, the same as the simulated route);
  * stop: tradercore.exits "or-mid"; target "2R" (rounded conservatively);
  * exit: stop first when a bar touches both; a gap through the stop fills at
    the open (tradercore.execsim); else flat at the close of the bar ending at
    flat_by (or the open of the first later bar when that bar is missing).

Prices are filled WITHOUT slippage here: commissions, fees, spread and
slippage are charged once, from the cost model, by tradercore.profilesim.
"""

import copy
import datetime
import hashlib
import json
import os

from . import contracts as C
from . import dataquality as Q
from . import execsim as X
from . import exits as EX
from . import instrument as I
from . import session as S
from . import signals as SG

SCHEMA = "tradercore.strategy/1"
NS = 10 ** 9
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SPECS = os.path.join(HERE, "trader-prop", "strategies")


class StrategyError(ValueError):
    pass


def canonical(spec):
    return json.dumps({k: v for k, v in spec.items() if k != "sha256"}, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def spec_hash(spec):
    return hashlib.sha256(canonical(spec)).hexdigest()


def _hhmm(v, what):
    try:
        return datetime.datetime.strptime(str(v), "%H:%M").time()
    except ValueError:
        raise StrategyError("%s must be HH:MM, not %r" % (what, v))


def validate(spec):
    if not isinstance(spec, dict) or spec.get("schema") != SCHEMA:
        raise StrategyError("not a %s file" % SCHEMA)
    if spec.get("name") != "orb":
        raise StrategyError("only the orb strategy is implemented, not %r" % spec.get("name"))
    if spec.get("bar_seconds") != 60:
        raise StrategyError("orb runs on one-minute bars (bar_seconds 60)")
    n = spec.get("opening_range_minutes")
    if not isinstance(n, int) or not 1 <= n <= 120:
        raise StrategyError("opening_range_minutes must be 1 .. 120")
    for path in (("session_open_et",), ("entry", "window_from_et"), ("entry", "window_to_et"),
                 ("exit", "flat_by_et")):
        node = spec
        for k in path:
            node = (node or {}).get(k)
        _hhmm(node, ".".join(path))
    if spec["entry"].get("max_attempts_per_day") != 1:
        raise StrategyError("ORB v1 takes one attempt a day")
    if not set(spec["entry"].get("sides") or []) <= {"buy", "sell"} or not spec["entry"].get("sides"):
        raise StrategyError("entry.sides must list buy and/or sell")
    if spec["stop"].get("rule") != "or-mid" or not str(spec["target"].get("rule", "")).upper().endswith("R"):
        raise StrategyError("ORB v1: stop or-mid, target nR")
    if spec["exit"].get("ambiguous_bar") != "stop_first":
        raise StrategyError("a bar touching stop and target must be resolved as the stop (stop_first)")
    inv = spec.get("invalidation") or {}
    for k in ("or_min_ticks", "or_max_ticks"):
        if not isinstance(inv.get(k), int) or inv[k] < 1:
            raise StrategyError("invalidation.%s must be a whole number of ticks" % k)
    for r in spec.get("instruments") or []:
        C.get_spec(r)
    df = spec.get("day_filters")
    if df is not None:
        from . import econcal as EC
        kinds = df.get("skip_days_with_events") if isinstance(df, dict) else None
        if not kinds or not isinstance(kinds, list) or not set(kinds) <= set(EC.TYPES):
            raise StrategyError("day_filters.skip_days_with_events must list calendar event types")
    if spec.get("sha256") not in (None, spec_hash(spec)):
        raise StrategyError("the spec was changed: its sha256 does not match (a change is a new version)")
    return spec


def load(path_or_name="orb-v1"):
    path = path_or_name if os.path.sep in path_or_name or path_or_name.endswith(".json") \
        else os.path.join(SPECS, path_or_name + ".json")
    with open(path, encoding="utf-8") as fh:
        spec = json.load(fh)
    validate(spec)
    spec = dict(spec, sha256=spec_hash(spec))
    return spec


def variant(spec, **changes):
    """A copy with changed parameters ('entry.window_to_et'='10:30'): a new version."""
    out = copy.deepcopy({k: v for k, v in spec.items() if k != "sha256"})
    for dotted, v in changes.items():
        node = out
        keys = dotted.replace("__", ".").split(".")
        for k in keys[:-1]:
            node = node[k]
        if keys[-1] not in node:
            raise StrategyError("no parameter %s" % dotted)
        node[keys[-1]] = v
    out["version"] = "%s+%s" % (spec["version"].split("+")[0], spec_hash(out)[:8])
    validate(out)
    return dict(out, sha256=spec_hash(out))


def _utc(ns):
    return datetime.datetime(1970, 1, 1) + datetime.timedelta(microseconds=int(ns) // 1000)


def _et(ns):
    return S.to_eastern(_utc(ns))


def _ns_at(day, hhmm):
    local = datetime.datetime.combine(day, hhmm)
    u = S.eastern_to_utc(local)
    return int((u - datetime.datetime(1970, 1, 1)).total_seconds()) * NS


def _bar(b):
    return {"ts_event": int(b["ts_event"]), "o": C.dec(str(b["open"]), "open"), "h": C.dec(str(b["high"]), "high"),
            "l": C.dec(str(b["low"]), "low"), "c": C.dec(str(b["close"]), "close"), "volume": int(b.get("volume") or 0)}


class Engine(object):
    """One day of ORB for one contract. Feed completed one-minute bars in order."""

    def __init__(self, spec, root, trade_date, calendar=None, quotes_by_minute=None, policy="block",
                 quality=None):
        self.spec = validate(spec)
        self.sp = C.get_spec(root)
        self.root = self.sp.root
        self.inst = I.resolve(self.root, "future", trade_date if isinstance(trade_date, datetime.date)
                              else datetime.date.fromisoformat(trade_date))
        self.day = trade_date if isinstance(trade_date, datetime.date) else datetime.date.fromisoformat(trade_date)
        self.calendar = calendar
        self.quotes = quotes_by_minute
        self.policy = policy
        self.quality = quality
        n = spec["opening_range_minutes"]
        self.open_ns = _ns_at(self.day, _hhmm(spec["session_open_et"], "open"))
        self.or_end_ns = self.open_ns + n * 60 * NS          # first bar after the range
        self.win_from_ns = _ns_at(self.day, _hhmm(spec["entry"]["window_from_et"], "from"))
        self.win_to_ns = _ns_at(self.day, _hhmm(spec["entry"]["window_to_et"], "to"))
        self.flat_ns = _ns_at(self.day, _hhmm(spec["exit"]["flat_by_et"], "flat"))
        self.state = "range"
        self.bars = []
        self.or_bars = {}
        self.or_high = self.or_low = None
        self.signal = None
        self.trade = None
        self.result = None
        self.flags = []
        self.log = []                  # (bar ts, event) in order: the decisions so far
        self._day_filter()

    def _day_filter(self):
        """ORB v2: no trade on a day with a listed event of the given types. Known
        before the session (the schedule is published in advance)."""
        kinds = (self.spec.get("day_filters") or {}).get("skip_days_with_events")
        if not kinds:
            return
        if self.calendar is None:
            return self._done("no_trade", "day filter: no economic calendar, so it cannot be known whether "
                              "this is a %s day" % "/".join(kinds))
        day = self.day.isoformat()
        hit = [e for e in self.calendar.get("events") or [] if e["type"] in kinds and e["date"] == day]
        if hit:
            self._done("no_trade", "day filter: %s day (%s), not traded by %s v%s" % (
                hit[0]["type"], day, self.spec["name"], self.spec["version"]))

    # -- helpers ---------------------------------------------------------
    def _done(self, status, reason):
        if self.result is None:
            self.result = {"status": status, "reason": reason}
            self.state = "done"
            self.log.append((self.bars[-1]["ts_event"] if self.bars else None, status, reason))

    def _market(self, close_ns):
        f = self.spec.get("filters") or {}
        m = {"quality": self.quality}
        if self.quotes is not None:
            ok, why = Q.spread_check(self.quotes, close_ns - 60 * NS, f.get("max_spread_ticks", 2))
            row = self.quotes.get(Q._min_key(close_ns - 60 * NS)) or {}
            m.update(spread_ticks=row.get("max_ticks"), spread_ok=ok, spread_detail=why)
        raw = [{"ts_event": b["ts_event"], "volume": b["volume"]} for b in self.bars]
        ok, why = Q.liquidity_check(raw, close_ns, f.get("liquidity_lookback_min", 5),
                                    f.get("min_volume_per_minute", 50))
        m.update(liquidity_ok=ok, liquidity_detail=why)
        return m

    # -- the rules ---------------------------------------------------------
    def on_bar(self, raw):
        b = _bar(raw)
        if self.bars and b["ts_event"] <= self.bars[-1]["ts_event"]:
            raise StrategyError("bars must be in time order without repeats")
        C.require_on_tick(str(b["o"]), self.sp, "open")
        self.bars.append(b)
        ts = b["ts_event"]
        if self.state == "done" or ts < self.open_ns:
            return self.state
        if self.state == "range":
            if ts < self.or_end_ns:
                self.or_bars[ts] = b
                return self.state
            self._close_range()
            if self.state == "done":
                return self.state
        if self.state == "armed":
            self._look_for_breakout(b)
        elif self.state == "pending":
            self._fill(b)
        elif self.state == "in_trade":
            self._manage(b)
        return self.state

    def _close_range(self):
        n = self.spec["opening_range_minutes"]
        want = [self.open_ns + i * 60 * NS for i in range(n)]
        missing = [w for w in want if w not in self.or_bars]
        if missing:
            return self._done("no_trade", "opening range incomplete: %d of %d minutes missing (never filled in)"
                              % (len(missing), n))
        self.or_high = max(self.or_bars[w]["h"] for w in want)
        self.or_low = min(self.or_bars[w]["l"] for w in want)
        width = C.ticks_between(self.or_high, self.or_low, self.sp)
        inv = self.spec["invalidation"]
        self.log.append((want[-1], "range", "%s - %s (%d ticks)" % (self.or_low, self.or_high, width)))
        if width < inv["or_min_ticks"] or width > inv["or_max_ticks"]:
            return self._done("no_trade", "opening range %d ticks, outside %d .. %d" % (
                width, inv["or_min_ticks"], inv["or_max_ticks"]))
        self.state = "armed"

    def _look_for_breakout(self, b):
        close_ns = b["ts_event"] + 60 * NS
        if close_ns > self.win_to_ns:
            return self._done("no_trade", "no breakout inside the entry window")
        if close_ns < self.win_from_ns:
            return
        side = "buy" if b["c"] > self.or_high else ("sell" if b["c"] < self.or_low else None)
        if side is None or side not in self.spec["entry"]["sides"]:
            return
        self.signal = {"side": side, "bar_ts": b["ts_event"], "close": str(b["c"]), "or_high": str(self.or_high),
                       "or_low": str(self.or_low), "close_ns": close_ns}
        self.log.append((b["ts_event"], "signal", side))
        crit, warns = SG.evaluate(self.calendar, _utc(close_ns), self.day, self._market(close_ns),
                                  dict(self.spec.get("filters") or {}, market_checks_without_quotes=self.policy))
        self.signal["checks"] = crit
        self.signal["warnings"] = warns
        bad = [c for c in crit if not c["ok"]]
        if bad:
            return self._done("no_trade", "signal invalidated: " + "; ".join("%s: %s" % (c["id"], c["detail"])
                                                                            for c in bad))
        self.state = "pending"

    def _fill(self, b):
        sig = self.signal
        if b["ts_event"] != sig["bar_ts"] + 60 * NS:
            return self._done("no_trade", "the bar after the signal is missing: the fill price is unknown")
        o = b["o"]
        side = sig["side"]
        if self.spec["invalidation"].get("cancel_if_next_open_inside_range") and \
                ((side == "buy" and o <= self.or_high) or (side == "sell" and o >= self.or_low)):
            return self._done("no_trade", "the next bar opened back inside the range (%s): breakout failed" % o)
        try:
            p = EX.plan(self.inst, side, str(o), "or-mid", self.spec["target"]["rule"],
                        str(self.or_high), str(self.or_low))
        except (EX.ExitError, C.ContractError) as e:
            return self._done("no_trade", "no valid plan at the fill: %s" % e)
        self.trade = {"side": side, "entry": p["entry"], "stop": p["stop"], "target": p["target"],
                      "entry_ts": b["ts_event"], "risk_ticks": p["risk_ticks"], "reward_ticks": p["reward_ticks"]}
        self.log.append((b["ts_event"], "fill", p["entry"]))
        self.state = "in_trade"
        self._manage(b)

    def _manage(self, b):
        t = self.trade
        last = self.bars[-2] if len(self.bars) > 1 else None
        if b["ts_event"] >= self.flat_ns:          # the bar ending at flat_by is missing
            if last is not None and last["ts_event"] + 60 * NS < self.flat_ns:
                self.flags.append("flat-by bar missing: flat at the next bar's open")
            hit = X.stop_exit(t["side"], t["stop"], b, self.sp)
            if hit and hit["why"].startswith("gapped"):
                return self._exit(hit["price"], hit["why"], b)
            px = C.round_to_tick(b["o"], self.sp, "down" if t["side"] == "buy" else "up")
            return self._exit(str(px), "flat by the close (next bar's open)", b)
        if last is not None and b["ts_event"] != last["ts_event"] + 60 * NS and t.get("entry_ts") != b["ts_event"]:
            self.flags.append("missing minute during the trade before %s" % _et(b["ts_event"]).strftime("%H:%M"))
        res = X.walk_bracket(t["side"], t["entry"], t["stop"], t["target"], [b], self.sp, None, 0)
        if res["why"] != "flat by the close":
            return self._exit(res["exit"], res["why"], b)
        if b["ts_event"] + 60 * NS >= self.flat_ns:
            return self._exit(res["exit"], "flat by the close", b)

    def _exit(self, price, why, b):
        t = self.trade
        sign = 1 if t["side"] == "buy" else -1
        ticks = int((C.dec(price, "exit") - C.dec(t["entry"], "entry")) * sign / self.sp.tick_size)
        t.update(exit=str(price), why=why, exit_ts=b["ts_event"], pnl_ticks=ticks)
        self.log.append((b["ts_event"], "exit", "%s %s" % (price, why)))
        self._done("trade", why)

    def finish(self):
        """End of the data for this day."""
        if self.state == "range":
            self._close_range()
        if self.state == "armed":
            self._done("no_trade", "data ended before a breakout")
        elif self.state == "pending":
            self._done("no_trade", "data ended before the fill")
        elif self.state == "in_trade":
            last = self.bars[-1]
            px = C.round_to_tick(last["c"], self.sp, "down" if self.trade["side"] == "buy" else "up")
            self.flags.append("data ended during the trade: flat at the last close")
            self._exit(str(px), "data ended", last)
        return self.day_result()

    def day_result(self):
        out = {"trade_date": self.day.isoformat(), "root": self.root, "contract": self.inst.symbol,
               "strategy": "%s v%s" % (self.spec["name"], self.spec["version"]), "spec_sha256": spec_hash(self.spec),
               "status": (self.result or {}).get("status", "open"), "reason": (self.result or {}).get("reason"),
               "opening_range": None if self.or_high is None else {"high": str(self.or_high), "low": str(self.or_low)},
               "signal": None if self.signal is None else {k: v for k, v in self.signal.items() if k != "close_ns"},
               "trade": copy.deepcopy(self.trade), "flags": list(self.flags)}
        return out


def run_day(spec, root, trade_date, bars, calendar=None, quotes_by_minute=None, policy="block", quality=None):
    eng = Engine(spec, root, trade_date, calendar, quotes_by_minute, policy, quality)
    for b in bars:
        eng.on_bar(b)
    return eng.finish()


def plan_for_route(eng):
    """The entry an Engine with a fill hands to the simulated route (trader/plan.json shape)."""
    if eng.trade is None:
        return None
    t, s = eng.trade, eng.signal
    return {"asset": "future", "symbol": eng.inst.symbol, "side": t["side"], "date": eng.day.isoformat(),
            "setup": "orb", "strategy": "%s v%s" % (eng.spec["name"], eng.spec["version"]),
            "spec_sha256": spec_hash(eng.spec), "entry": t["entry"], "stop": t["stop"], "target": t["target"],
            "entry_time": _et(t["entry_ts"]).strftime("%H:%M"), "flat_by": eng.spec["exit"]["flat_by_et"],
            "opening_range": {"high": s["or_high"], "low": s["or_low"],
                              "minutes": eng.spec["opening_range_minutes"]}}
