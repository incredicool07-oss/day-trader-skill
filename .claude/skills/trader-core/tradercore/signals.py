"""Phase 2A.1: signal checks added to the gate for every NEW futures entry.

  economic_calendar  the trade date is covered by a verified calendar and no
                     listed release (FOMC, CPI, NFP, PCE, GDP...) is within its
                     blackout window (tradercore.econcal)
  spread             the signal's minute had a two-sided, uncrossed quote with
                     a spread within max_spread_ticks
  liquidity          each of the last liquidity_lookback_min one-minute bars
                     traded at least min_volume_per_minute contracts
  data_quality       the data-quality verdict of the signal's data is not
                     "rejected" (when the signal carries one)

The market facts come with the signal, in plan["data"]["market"]:
  {"spread_ticks": int or null, "spread_ok": bool, "spread_detail",
   "liquidity_ok": bool or null, "liquidity_detail", "quality": verdict}
tradercore.strategy writes them from recorded quotes and bars.

A signal from data WITHOUT quotes (Yahoo's free chart has no bid or ask) has
an unknown spread. By default that BLOCKS the entry. The cost_model policy
(accept the cost model's spread, with a warning that the spread and the
liquidity were NOT checked) is used only by EXPLORATORY backtests
(prop.py backtest --policy cost_model, results labelled estimates): the
simulated route (tradercore.futcheck) refuses it and always calls this with
"block".

Exits are never checked here: getting out is always allowed.
"""

from . import econcal as EC

DEFAULTS = {"max_spread_ticks": 2, "min_volume_per_minute": 50, "liquidity_lookback_min": 5,
            "market_checks_without_quotes": "block"}
POLICIES = ("block", "cost_model")


def settings(st):
    out = dict(DEFAULTS)
    for k in DEFAULTS:
        if st.get(k) is not None:
            out[k] = st[k]
    if out["market_checks_without_quotes"] not in POLICIES:
        raise ValueError("market_checks_without_quotes must be one of %s" % ", ".join(POLICIES))
    return out


def evaluate(calendar, now_utc, trade_date, market, st):
    """-> (criteria [{id, ok, detail}], warnings)."""
    s = settings(st or {})
    crit, warns = [], []

    def add(cid, ok, detail):
        crit.append({"id": cid, "ok": bool(ok), "detail": detail})

    ok, why = EC.check(calendar, now_utc, trade_date)
    add("economic_calendar", ok, why)
    m = market if isinstance(market, dict) else {}
    lax = s["market_checks_without_quotes"] == "cost_model"
    if m.get("spread_ticks") is None:
        if lax:
            add("spread", True, "no quotes: spread NOT checked (policy cost_model: the cost model's spread is used)")
            warns.append("spread not checked: the signal has no bid/ask quotes")
        else:
            add("spread", False, "no bid/ask quotes with the signal: the spread is unknown")
    else:
        lim = int(s["max_spread_ticks"])
        add("spread", m.get("spread_ok", True) and int(m["spread_ticks"]) <= lim,
            m.get("spread_detail") or "spread %s ticks, limit %d" % (m["spread_ticks"], lim))
    if m.get("liquidity_ok") is None:
        if lax:
            add("liquidity", True, "liquidity NOT checked (policy cost_model)")
            warns.append("liquidity not checked")
        else:
            add("liquidity", False, "no volume check with the signal: the liquidity is unknown")
    else:
        add("liquidity", m["liquidity_ok"] is True, m.get("liquidity_detail") or "volume check")
    q = m.get("quality")
    add("data_quality", q != "rejected", "data quality: %s" % (q or "no data-quality verdict with the signal"))
    return crit, warns
