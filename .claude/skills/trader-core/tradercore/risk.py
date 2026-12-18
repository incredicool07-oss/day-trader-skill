"""Position sizing from the drawdown that is left, not from the nominal balance.

A funded $50,000 account is not $50,000 of risk capital. What can be lost
before the account is gone is the distance from equity to the liquidation
level the firm sets:

  static           liquidation = starting balance - drawdown
  trailing_eod     liquidation = highest END-OF-DAY balance - drawdown
  trailing_intraday liquidation = highest equity seen (open P&L included) - drawdown
  lock_at          optional: once liquidation reaches this level it stops trailing

  drawdown left  = equity - liquidation
  daily left     = daily loss limit + today's P&L (if the firm has one)
  safety margin  = safety_margin_pct of the drawdown allowed (and of the
                   daily limit) that this system never uses: the internal
                   limits sit that far inside the firm's
  buffer         = min(internal drawdown left, internal daily left) - risk already open
                   (this is the INTERNAL risk budget)
  trade budget   = min(buffer x max_risk_pct_of_buffer / 100,
                       buffer x max_trade_share_pct / 100   (at most 50 in simulation),
                       max_risk_usd_per_trade)
  per contract   = ticks to the stop x tick value
                   + slippage_ticks x tick value      (assumed fill worse than the stop)
                   + commission_round_turn
  contracts      = floor(trade budget / per contract), capped by max_contracts
                   and by max_contracts_per_trade, whatever the stop distance;
                   a stop closer than min_stop_ticks is refused (a tight stop
                   would otherwise buy size)

Every input and output is an exact Decimal written as a string, each decision
says which limit bound it, and inputs_sha256 lets anyone repeat it by hand.
No randomness, no clock: the caller passes everything in.
"""

from decimal import Decimal, ROUND_FLOOR

from . import contracts as C
from . import costs as CO
from .safety import sha256_of

CENT = Decimal("0.01")
SIM_MAX_TRADE_SHARE_PCT = Decimal(50)   # Phase 1.1: provisional ceiling, simulation only
DD_TYPES = ("static", "trailing_eod", "trailing_intraday")
MODELS = ("direct", "evaluation")


class RiskError(ValueError):
    pass


def _d(v, what):
    return C.dec(v, what)


def _cents(x):
    return x.quantize(CENT, rounding=ROUND_FLOOR)


def validate_rules(rules):
    for k in ("id", "starting_balance", "model", "drawdown", "risk_policy", "max_contracts"):
        if k not in rules:
            raise RiskError("account rules miss %r" % k)
    if rules["model"] not in MODELS:
        raise RiskError("model must be direct or evaluation")
    dd = rules["drawdown"]
    if dd.get("type") not in DD_TYPES:
        raise RiskError("drawdown.type must be one of %s" % ", ".join(DD_TYPES))
    if _d(dd.get("amount"), "drawdown.amount") <= 0:
        raise RiskError("drawdown.amount must be above zero")
    if _d(rules["starting_balance"], "starting_balance") <= 0:
        raise RiskError("starting_balance must be above zero")
    pol = rules["risk_policy"]
    pct = _d(pol.get("max_risk_pct_of_buffer"), "max_risk_pct_of_buffer")
    if not (0 < pct <= 100):
        raise RiskError("max_risk_pct_of_buffer must be in (0, 100]")
    _d(pol.get("max_risk_usd_per_trade"), "max_risk_usd_per_trade")
    m = _d(pol.get("safety_margin_pct", "0"), "safety_margin_pct")
    if not (0 <= m < 100):
        raise RiskError("safety_margin_pct must be in [0, 100)")
    share = _d(pol.get("max_trade_share_pct", SIM_MAX_TRADE_SHARE_PCT), "max_trade_share_pct")
    if not (0 < share <= SIM_MAX_TRADE_SHARE_PCT):
        raise RiskError("max_trade_share_pct must be in (0, %s]: one trade never risks more than half of the "
                        "internal risk budget" % SIM_MAX_TRADE_SHARE_PCT)
    dm = pol.get("daily_margin_pct")
    if dm is not None and not (0 <= _d(dm, "daily_margin_pct") < 100):
        raise RiskError("daily_margin_pct must be in [0, 100)")
    for key in ("weekly_loss_limit", "review_stop_usd"):
        if rules.get(key) not in (None, "") and _d(rules[key], key) <= 0:
            raise RiskError("%s must be above zero" % key)
    mt = rules.get("max_trades_per_day")
    if mt is not None and (isinstance(mt, bool) or not isinstance(mt, int) or mt < 0):
        raise RiskError("max_trades_per_day must be a whole number")
    for key in ("max_contracts_per_trade", "min_stop_ticks"):
        for root, n in (rules.get(key) or {}).items():
            if str(root).startswith("_"):
                continue
            if isinstance(n, bool) or not isinstance(n, int) or n < 0:
                raise RiskError("%s.%s must be a whole number" % (key, root))
    return True


def new_state(rules):
    start = _d(rules["starting_balance"], "starting_balance")
    return {"account": rules["id"], "balance": str(start), "high_water": str(start),
            "peak_equity": str(start), "trade_date": None, "day_pnl": "0", "open_risk": "0",
            "breached": False, "breach_reason": None, "history": [],
            "week": None, "week_pnl": "0", "week_locked": False,
            "best_balance": str(start), "review_required": False, "review_reason": None}


def liquidation_level(rules, state):
    start = _d(rules["starting_balance"], "starting_balance")
    dd = rules["drawdown"]
    amount = _d(dd["amount"], "drawdown.amount")
    if dd["type"] == "static":
        level = start - amount
    else:
        hw = _d(state["peak_equity"] if dd["type"] == "trailing_intraday" else state["high_water"], "high_water")
        level = max(hw, start) - amount
        if dd.get("lock_at") not in (None, ""):
            level = min(level, _d(dd["lock_at"], "lock_at"))
    return level


def buffer(rules, state, open_pnl=None):
    """The dollars that can still be lost today without breaking a rule.
    open_pnl defaults to the marked open P&L the state carries (0 when flat)."""
    if open_pnl is None:
        open_pnl = state.get("open_pnl", "0")
    equity = _d(state["balance"], "balance") + _d(open_pnl, "open_pnl")
    level = liquidation_level(rules, state)
    dd_left = equity - level
    limit = rules.get("daily_loss_limit")
    if limit not in (None, ""):
        daily_left = _d(limit, "daily_loss_limit") + _d(state["day_pnl"], "day_pnl")
    else:
        daily_left = None
    open_risk = _d(state.get("open_risk", "0"), "open_risk")
    wlim = rules.get("weekly_loss_limit")
    weekly_left = None if wlim in (None, "") else _d(wlim, "weekly_loss_limit") + _d(state.get("week_pnl", "0"), "week_pnl")
    rlim = rules.get("review_stop_usd")
    review_left = None
    if rlim not in (None, ""):
        best = _d(state.get("best_balance") or rules["starting_balance"], "best_balance")
        review_left = _d(rlim, "review_stop_usd") - (best - equity)
    mpct = _d((rules.get("risk_policy") or {}).get("safety_margin_pct", "0"), "safety_margin_pct")
    dpct_raw = (rules.get("risk_policy") or {}).get("daily_margin_pct")
    dpct = mpct if dpct_raw is None else _d(dpct_raw, "daily_margin_pct")
    margin = _cents(_d(rules["drawdown"]["amount"], "drawdown.amount") * mpct / Decimal(100)) if mpct else Decimal(0)
    in_dd = dd_left - margin if margin else dd_left
    in_daily = None
    if daily_left is not None:
        dm = _cents(_d(limit, "daily_loss_limit") * dpct / Decimal(100)) if dpct else Decimal(0)
        in_daily = daily_left - dm if dm else daily_left
    cands = [("drawdown", in_dd), ("daily loss limit", in_daily), ("weekly loss limit", weekly_left),
             ("review stop", review_left)]
    cands = [(n, v) for n, v in cands if v is not None]
    bound_name, bound = cands[0]
    for n, v in cands[1:]:
        if v < bound:
            bound_name, bound = n, v
    left = bound - open_risk
    return {
        "safety_margin_pct": format(mpct.normalize(), "f"),
        "safety_margin_usd": str(margin),
        "internal_drawdown_left": str(in_dd),
        "internal_daily_left": None if in_daily is None else str(in_daily),
        "equity": str(equity),
        "liquidation_level": str(level),
        "drawdown_left": str(dd_left),
        "daily_left": None if daily_left is None else str(daily_left),
        "open_risk": str(open_risk),
        "weekly_left": None if weekly_left is None else str(weekly_left),
        "review_left": None if review_left is None else str(review_left),
        "buffer": str(left if left > 0 else Decimal(0)),
        "bound_by": bound_name,
    }


def trade_budget(rules, state, open_pnl=None):
    b = buffer(rules, state, open_pnl)
    pol = rules["risk_policy"]
    pct = _d(pol["max_risk_pct_of_buffer"], "max_risk_pct_of_buffer")
    cap = _d(pol["max_risk_usd_per_trade"], "max_risk_usd_per_trade")
    share = _d(pol.get("max_trade_share_pct", SIM_MAX_TRADE_SHARE_PCT), "max_trade_share_pct")
    buf = _d(b["buffer"], "buffer")
    by_pct = _cents(buf * pct / Decimal(100))
    by_share = _cents(buf * share / Decimal(100))
    budget = min(by_pct, by_share, cap)
    b["budget"] = str(budget)
    b["max_trade_share_pct"] = format(share.normalize(), "f")
    if budget == by_pct and by_pct <= by_share:
        b["budget_bound_by"] = "%s %% of the buffer" % format(pct.normalize(), "f")
    elif budget == by_share:
        b["budget_bound_by"] = "%s %% of the internal risk budget (one trade's ceiling)" % format(share.normalize(), "f")
    else:
        b["budget_bound_by"] = "max risk per trade"
    return b


def _spec_for(symbol):
    try:
        return C.get_spec(symbol), "future"
    except C.ContractError:
        if symbol and symbol.replace(".", "").replace("-", "").isalpha() and len(symbol) <= 6:
            return C.STOCK, "stock"
        raise


def for_trade_date(state, trade_date):
    """The state as seen on `trade_date`: a new day starts with no P&L and no lock."""
    if trade_date is None:
        return state
    s = dict(state)
    if state.get("trade_date") != trade_date:
        s["day_pnl"] = "0"
        s["day_locked"] = False
    if state.get("week") not in (None, week_of(trade_date)):
        s["week_pnl"] = "0"                     # a new week starts with no weekly loss and no lock
        s["week_locked"] = False
    return s


def week_of(trade_date):
    """ISO week of a CME trade date: '2026-W50'."""
    import datetime as _dt
    y, w, _ = _dt.date.fromisoformat(trade_date).isocalendar()
    return "%d-W%02d" % (y, w)


def size(rules, state, symbol, side, entry, stop, open_pnl=None, blocked_by=None, trade_date=None):
    """The decision for ONE account. Returns a dict with verdict OK or BLOCK."""
    validate_rules(rules)
    state = for_trade_date(state, trade_date)
    if open_pnl is None:
        open_pnl = state.get("open_pnl", "0")
    side = C.side_of(side)
    spec, asset = _spec_for(symbol)
    root = spec.root if asset == "future" else symbol.upper()
    inputs = {"rules": rules, "state": {k: state.get(k) for k in
                                         ("balance", "high_water", "peak_equity", "day_pnl", "open_risk", "breached")},
              "symbol": symbol, "side": side, "entry": str(entry), "stop": str(stop), "open_pnl": str(open_pnl),
              "week_pnl": state.get("week_pnl"), "best_balance": state.get("best_balance"),
              "review_required": bool(state.get("review_required")), "week_locked": bool(state.get("week_locked")),
              "blocked_by": sorted(blocked_by or []), "trade_date": trade_date,
              "day_locked": bool(state.get("day_locked"))}
    out = {"account": rules["id"], "symbol": symbol, "asset": asset, "side": side, "verdict": "BLOCK",
           "qty": 0, "reasons": [], "inputs_sha256": sha256_of(inputs)}

    if blocked_by:
        out["reasons"].extend(blocked_by)
    if state.get("breached"):
        out["reasons"].append("account breached: %s" % state.get("breach_reason"))
    if state.get("day_locked"):
        out["reasons"].append("daily loss limit reached today: no new entries until the next trade date")
    if state.get("week_locked"):
        out["reasons"].append("weekly loss limit reached: no new entries until next week")
    if state.get("review_required"):
        out["reasons"].append("review stop: %s. No new entries until the user reviews the account "
                              "(prop.py review-done)" % state.get("review_reason"))
    if rules.get("allowed_assets") and asset not in rules["allowed_assets"]:
        out["reasons"].append("%s trading is not allowed on this account" % asset)

    try:
        ticks, per_tick_risk = C.stop_risk(spec, side, entry, stop)
    except C.ContractError as exc:
        out["reasons"].append(str(exc))
        return out
    try:
        cm = CO.model(CO.for_root(rules.get("costs"), root), spec)
    except (CO.CostError, C.ContractError) as exc:
        out["reasons"].append("costs: %s" % exc)
        return out
    rt = _d(cm["round_turn_usd"], "round_turn")
    ticks_cost = _d(cm["tick_value"], "tv") * ((cm["spread_ticks"] + cm["slippage_ticks"]) *
                                               (1 if cm["legacy_form"] else 2))
    commission = rt - ticks_cost
    per_contract = per_tick_risk + rt

    b = trade_budget(rules, state, open_pnl)
    budget = _d(b["budget"], "budget")
    qty_by_risk = int((budget / per_contract).to_integral_value(rounding=ROUND_FLOOR)) if per_contract > 0 else 0
    cap = int((rules.get("max_contracts") or {}).get(root, 0))
    per_trade = (rules.get("max_contracts_per_trade") or {}).get(root)
    hard = cap if per_trade is None else min(cap, int(per_trade))
    qty = min(qty_by_risk, hard)
    min_ticks = (rules.get("min_stop_ticks") or {}).get(root)
    if min_ticks is not None and ticks < int(min_ticks):
        out["reasons"].append("the stop is %d tick(s) away, closer than the %d-tick minimum for %s: a tight stop "
                              "is not allowed to buy size" % (ticks, int(min_ticks), root))
    if qty_by_risk == 0:
        bound = "the stop is too far for the budget (one unit risks $%s, budget $%s)" % (_cents(per_contract), budget)
    elif qty == hard and per_trade is not None and int(per_trade) < cap:
        bound = "max contracts per trade for %s (%d), whatever the stop distance" % (root, int(per_trade))
    elif qty == cap:
        bound = "max contracts for %s on this account (%d)" % (root, cap)
    else:
        bound = b["budget_bound_by"]

    total = per_contract * qty
    start = _d(rules["starting_balance"], "starting_balance")
    dd_left = _d(b["drawdown_left"], "drawdown_left")
    out.update({
        "unit": "contracts" if asset == "future" else "shares",
        "entry": str(C.dec(entry, "entry")), "stop": str(C.dec(stop, "stop")),
        "ticks_to_stop": ticks, "tick_value": str(spec.tick_value),
        "risk_per_unit": {"stop": str(per_tick_risk), "slippage": str(ticks_cost),
                          "commission": str(commission), "total": str(per_contract)},
        "costs": cm, "costs_unverified": cm["unverified"],
        "budget": b, "qty_by_risk": qty_by_risk, "max_contracts": cap, "qty": qty,
        "bound_by": bound,
        "max_loss_usd": str(_cents(total)),
        "pct_of_drawdown_left": str(_cents(total * 100 / dd_left)) if dd_left > 0 else None,
        "pct_of_nominal": str(_cents(total * 100 / start)),
        "drawdown_left_after_stop": str(_cents(dd_left - total)),
    })
    if cap == 0:
        out["reasons"].append("%s is not tradable on this account (max_contracts 0 or missing)" % root)
    if qty == 0 and cap > 0:
        out["reasons"].append(bound)
    if not out["reasons"]:
        out["verdict"] = "OK"
    return out


# ---------------------------------------------------------------- simulated bookkeeping

def _check_breach(rules, state, when):
    level = liquidation_level(rules, state)
    bal = _d(state["balance"], "balance")
    if bal <= level and not state["breached"]:
        state["breached"] = True
        state["breach_reason"] = "balance %s at or below liquidation %s (%s)" % (bal, level, when)
    limit = rules.get("daily_loss_limit")
    if limit not in (None, "") and _d(state["day_pnl"], "day_pnl") <= -_d(limit, "daily_loss_limit"):
        state["day_locked"] = True
    wl = rules.get("weekly_loss_limit")
    if wl not in (None, "") and _d(state.get("week_pnl", "0"), "week_pnl") <= -_d(wl, "weekly_loss_limit"):
        state["week_locked"] = True
    rv = rules.get("review_stop_usd")
    if rv not in (None, "") and not state.get("review_required"):
        best = _d(state.get("best_balance") or rules["starting_balance"], "best_balance")
        equity = bal + _d(state.get("open_pnl", "0"), "open_pnl")
        if best - equity >= _d(rv, "review_stop_usd"):
            state["review_required"] = True
            state["review_reason"] = "down $%s from the best balance $%s (%s)" % (best - equity, best, when)
    return state


def review_done(rules, state, reason):
    """The user's decision after a review stop: the reference moves to today's balance."""
    if not reason:
        raise RiskError("say what was reviewed")
    s = dict(state)
    s["review_required"] = False
    s["review_reason"] = None
    s["best_balance"] = s["balance"]
    s.setdefault("history", [])
    s["history"] = list(s["history"]) + [{"review_done": reason, "balance": s["balance"]}]
    return s


def record_pnl(rules, state, pnl, trade_date, note=None, peak_equity=None):
    """Apply a realized (simulated) P&L. Returns the new state; does not mutate."""
    s = dict(state)
    s["history"] = list(state.get("history", []))
    if s.get("trade_date") != trade_date:
        s["trade_date"] = trade_date
        s["day_pnl"] = "0"
        s["day_locked"] = False
    wk = week_of(trade_date)
    if s.get("week") != wk:
        s["week"] = wk
        s["week_pnl"] = "0"
        s["week_locked"] = False
    p = _d(pnl, "pnl")
    s["balance"] = str(_d(s["balance"], "balance") + p)
    s["day_pnl"] = str(_d(s["day_pnl"], "day_pnl") + p)
    s["week_pnl"] = str(_d(s.get("week_pnl", "0"), "week_pnl") + p)
    peak = max(_d(s["peak_equity"], "peak_equity"), _d(s["balance"], "balance"))
    if peak_equity is not None:
        peak = max(peak, _d(peak_equity, "peak_equity"))
    s["peak_equity"] = str(peak)
    s["history"].append({"trade_date": trade_date, "pnl": str(p), "balance": s["balance"], "note": note})
    return _check_breach(rules, s, "after a trade on %s" % trade_date)


def close_day(rules, state, trade_date):
    """End of day: an end-of-day trailing drawdown moves up to the closing balance."""
    s = dict(state)
    bal = _d(s["balance"], "balance")
    if rules["drawdown"]["type"] == "trailing_eod":
        s["high_water"] = str(max(_d(s["high_water"], "high_water"), bal))
    # the review stop measures from the best CLOSING balance (never from an open peak)
    s["best_balance"] = str(max(_d(s.get("best_balance", rules["starting_balance"]), "best_balance"), bal))
    s["trade_date"] = trade_date
    s["day_pnl"] = "0"
    s["day_locked"] = False
    return _check_breach(rules, s, "end of day %s" % trade_date)
