"""A deterministic simulated executor. No broker, no network, no randomness:
the same order, prices and scenario always give the same fills.

execute(order, reference, spec, scenario)
    A market order (an entry or a close) at a reference price (the next bar's
    open, or the last price), always filled WORSE than the reference by the
    scenario's ticks.

stop_exit(position_side, stop, bar, spec, scenario)
    Where a stop fills on a bar: at the stop plus slippage, or at the bar's
    open when the bar gaps through the stop (a stop is not a guaranteed price).

walk_bracket(side, entry_price, stop, target, bars, spec, scenario, flat_by_index)
    Follows the bracket bar by bar after the fill: stop first when a bar
    touches both (conservative), a target fills at its price, else flat at the
    close of the flat-by bar.

Scenarios (all optional):
  slippage_ticks   extra ticks against every market or stop fill (default 0)
  gap_ticks        the reference jumps this many ticks against the order before
                   it fills (an open after news, a halt)
  reject           the order is rejected: nothing fills
  partial_qty      only this many contracts fill; the rest is cancelled
  no_answer        the order goes out and no answer comes back (a lost
                   connection): status "no_answer", nothing is known to fill;
                   the ledger keeps it submitted, then unknown, and the
                   account stays frozen until it is reconciled
EXTREME is a set of named scenarios for the stress tests.
"""

from decimal import Decimal

from . import contracts as C

STATUSES = ("filled", "partially_filled", "rejected", "no_answer")

EXTREME = {
    "normal": {"slippage_ticks": 1},
    "fast market": {"slippage_ticks": 8},
    "news gap": {"slippage_ticks": 4, "gap_ticks": 40},
    "limit move": {"slippage_ticks": 10, "gap_ticks": 200},
    "rejected": {"reject": True},
    "partial": {"partial_qty": 1, "slippage_ticks": 2},
    "lost connection": {"no_answer": True},
}


class ExecError(ValueError):
    pass


def _against(side, price, ticks, spec):
    """`ticks` worse for an order on `side` (a buy pays more, a sell gets less)."""
    step = spec.tick_size * ticks
    return price + step if C.side_of(side) == "buy" else price - step


def _scenario(sc):
    sc = dict(sc or {})
    for k in ("slippage_ticks", "gap_ticks"):
        v = sc.get(k, 0)
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise ExecError("%s must be a whole number of ticks, 0 or more" % k)
        sc[k] = v
    return sc


def execute(side, qty, reference, spec, scenario=None):
    sc = _scenario(scenario)
    qty = int(qty)
    if qty < 1:
        raise ExecError("qty must be 1 or more")
    ref = C.require_on_tick(reference, spec, "reference price")
    if sc.get("no_answer"):
        return {"status": "no_answer", "fills": [], "note": "no answer from the (simulated) venue"}
    if sc.get("reject"):
        return {"status": "rejected", "fills": [], "note": "rejected by the (simulated) venue"}
    moved = _against(side, ref, sc["gap_ticks"], spec)
    price = _against(side, moved, sc["slippage_ticks"], spec)
    n = qty
    status = "filled"
    if sc.get("partial_qty") is not None:
        pq = sc["partial_qty"]
        if isinstance(pq, bool) or not isinstance(pq, int) or pq < 1:
            raise ExecError("partial_qty must be a whole number of contracts, 1 or more")
        n = min(qty, pq)
        status = "filled" if n == qty else "partially_filled"
    return {"status": status, "fills": [{"qty": n, "price": str(price)}], "cancelled_qty": qty - n,
            "reference": str(ref), "slippage_ticks": sc["gap_ticks"] + sc["slippage_ticks"],
            "note": "filled %d of %d at %s (reference %s)" % (n, qty, price, ref)}


def stop_exit(position_side, stop, bar, spec, scenario=None):
    """The fill of a protective stop on this bar, or None if the bar does not reach it."""
    sc = _scenario(scenario)
    long_ = C.side_of(position_side) == "buy"
    stop = C.require_on_tick(stop, spec, "stop")
    o, h, l = (C.dec(str(bar[k]), k) for k in ("o", "h", "l"))
    exit_side = "sell" if long_ else "buy"
    if long_ and o <= stop:
        base, why = C.round_to_tick(o, spec, "down"), "gapped through the stop: filled at the open"
    elif not long_ and o >= stop:
        base, why = C.round_to_tick(o, spec, "up"), "gapped through the stop: filled at the open"
    elif (long_ and l <= stop) or (not long_ and h >= stop):
        base, why = stop, "stop touched"
    else:
        return None
    return {"price": str(_against(exit_side, base, sc["slippage_ticks"], spec)), "why": why}


def walk_bracket(side, entry_price, stop, target, bars, spec, scenario=None, flat_by_index=None):
    """-> {"exit": price, "why", "bar"}; bars are dicts with o, h, l, c."""
    long_ = C.side_of(side) == "buy"
    target = C.require_on_tick(target, spec, "target")
    for i, b in enumerate(bars):
        hit = stop_exit(side, stop, b, spec, scenario)
        if hit:
            return {"exit": hit["price"], "why": hit["why"], "bar": i}
        h, l = C.dec(str(b["h"]), "h"), C.dec(str(b["l"]), "l")
        if (long_ and h >= target) or (not long_ and l <= target):
            return {"exit": str(target), "why": "target filled", "bar": i}
        if flat_by_index is not None and i >= flat_by_index:
            break
    if not bars:
        raise ExecError("no bars to walk")
    k = min(len(bars) - 1, flat_by_index if flat_by_index is not None else len(bars) - 1)
    c = C.round_to_tick(C.dec(str(bars[k]["c"]), "c"), spec, "down" if long_ else "up")
    sc = _scenario(scenario)
    return {"exit": str(_against("sell" if long_ else "buy", c, sc["slippage_ticks"], spec)),
            "why": "flat by the close", "bar": k}


def fill_costs(cost_model, effect, qty):
    """Commission and market fees for one fill, from tradercore.costs.model()."""
    qty = int(qty)
    com = C.dec(cost_model["commission_open" if effect == "open" else "commission_close"], "commission") * qty
    fees = C.dec(cost_model["market_fees_per_side"], "fees") * qty
    return com, fees


__all__ = ["execute", "stop_exit", "walk_bracket", "fill_costs", "EXTREME", "STATUSES", "Decimal"]
