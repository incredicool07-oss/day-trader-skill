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
  buffer         = min(drawdown left, daily left) - risk already open
  trade budget   = min(buffer x max_risk_pct_of_buffer / 100, max_risk_usd_per_trade)
  per contract   = ticks to the stop x tick value
                   + slippage_ticks x tick value      (assumed fill worse than the stop)
                   + commission_round_turn
  contracts      = floor(trade budget / per contract), capped by max_contracts

Every input and output is an exact Decimal written as a string, each decision
says which limit bound it, and inputs_sha256 lets anyone repeat it by hand.
No randomness, no clock: the caller passes everything in.
"""

from decimal import Decimal, ROUND_FLOOR

from . import contracts as C
from .safety import sha256_of

CENT = Decimal("0.01")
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
    return True


def new_state(rules):
    start = _d(rules["starting_balance"], "starting_balance")
    return {"account": rules["id"], "balance": str(start), "high_water": str(start),
            "peak_equity": str(start), "trade_date": None, "day_pnl": "0", "open_risk": "0",
            "breached": False, "breach_reason": None, "history": []}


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


def buffer(rules, state, open_pnl="0"):
    """The dollars that can still be lost today without breaking a rule."""
    equity = _d(state["balance"], "balance") + _d(open_pnl, "open_pnl")
    level = liquidation_level(rules, state)
    dd_left = equity - level
    limit = rules.get("daily_loss_limit")
    if limit not in (None, ""):
        daily_left = _d(limit, "daily_loss_limit") + _d(state["day_pnl"], "day_pnl")
    else:
        daily_left = None
    open_risk = _d(state.get("open_risk", "0"), "open_risk")
    bound = dd_left if daily_left is None or dd_left <= daily_left else daily_left
    left = bound - open_risk
    return {
        "equity": str(equity),
        "liquidation_level": str(level),
        "drawdown_left": str(dd_left),
        "daily_left": None if daily_left is None else str(daily_left),
        "open_risk": str(open_risk),
        "buffer": str(left if left > 0 else Decimal(0)),
        "bound_by": "daily loss limit" if (daily_left is not None and daily_left < dd_left) else "drawdown",
    }


def trade_budget(rules, state, open_pnl="0"):
    b = buffer(rules, state, open_pnl)
    pol = rules["risk_policy"]
    pct = _d(pol["max_risk_pct_of_buffer"], "max_risk_pct_of_buffer")
    cap = _d(pol["max_risk_usd_per_trade"], "max_risk_usd_per_trade")
    by_pct = _cents(_d(b["buffer"], "buffer") * pct / Decimal(100))
    budget = min(by_pct, cap)
    b["budget"] = str(budget)
    b["budget_bound_by"] = ("%s %% of the buffer" % format(pct.normalize(), "f")) if by_pct <= cap else "max risk per trade"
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
    if trade_date is None or state.get("trade_date") == trade_date:
        return state
    s = dict(state)
    s["day_pnl"] = "0"
    s["day_locked"] = False
    return s


def size(rules, state, symbol, side, entry, stop, open_pnl="0", blocked_by=None, trade_date=None):
    """The decision for ONE account. Returns a dict with verdict OK or BLOCK."""
    validate_rules(rules)
    state = for_trade_date(state, trade_date)
    side = C.side_of(side)
    spec, asset = _spec_for(symbol)
    root = spec.root if asset == "future" else symbol.upper()
    inputs = {"rules": rules, "state": {k: state.get(k) for k in
                                         ("balance", "high_water", "peak_equity", "day_pnl", "open_risk", "breached")},
              "symbol": symbol, "side": side, "entry": str(entry), "stop": str(stop), "open_pnl": str(open_pnl),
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
    if rules.get("allowed_assets") and asset not in rules["allowed_assets"]:
        out["reasons"].append("%s trading is not allowed on this account" % asset)

    try:
        ticks, per_tick_risk = C.stop_risk(spec, side, entry, stop)
    except C.ContractError as exc:
        out["reasons"].append(str(exc))
        return out
    costs = (rules.get("costs") or {}).get(root) or (rules.get("costs") or {}).get("default") or {}
    slip_ticks = int(costs.get("slippage_ticks", 0))
    commission = _d(costs.get("commission_round_turn", "0"), "commission_round_turn")
    per_contract = per_tick_risk + slip_ticks * spec.tick_value + commission

    b = trade_budget(rules, state, open_pnl)
    budget = _d(b["budget"], "budget")
    qty_by_risk = int((budget / per_contract).to_integral_value(rounding=ROUND_FLOOR)) if per_contract > 0 else 0
    cap = int((rules.get("max_contracts") or {}).get(root, 0))
    qty = min(qty_by_risk, cap)
    if qty_by_risk == 0:
        bound = "the stop is too far for the budget (one unit risks $%s, budget $%s)" % (_cents(per_contract), budget)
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
        "risk_per_unit": {"stop": str(per_tick_risk), "slippage": str(slip_ticks * spec.tick_value),
                          "commission": str(commission), "total": str(per_contract)},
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
    return state


def record_pnl(rules, state, pnl, trade_date, note=None, peak_equity=None):
    """Apply a realized (simulated) P&L. Returns the new state; does not mutate."""
    s = dict(state)
    s["history"] = list(state.get("history", []))
    if s.get("trade_date") != trade_date:
        s["trade_date"] = trade_date
        s["day_pnl"] = "0"
        s["day_locked"] = False
    p = _d(pnl, "pnl")
    s["balance"] = str(_d(s["balance"], "balance") + p)
    s["day_pnl"] = str(_d(s["day_pnl"], "day_pnl") + p)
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
    s["trade_date"] = trade_date
    s["day_pnl"] = "0"
    s["day_locked"] = False
    return _check_breach(rules, s, "end of day %s" % trade_date)
