"""Stop and target for a long OR a short, on the instrument's tick grid.

Stop rules (the stop is always on the losing side of the entry):

  or-mid        middle of the opening range, rounded away from the entry
  or-opposite   the far side of the range: its low for a long, its high for a short
  ticks:N       N ticks from the entry
  points:X      X points from the entry (rounded away from the entry to the grid)
  price:X       an exact price, which must be on the grid

Target rules (on the winning side):

  NR            N times the gross risk (1R, 1.5R, 2R...), rounded TOWARD the
                entry so the reward can only look smaller
  price:X       an exact price on the grid

Costs: per unit, round turn (commission + slippage ticks). The plan reports
reward:risk both gross and net of costs; trader-risk uses the net one.
Exact decimals throughout; same inputs, same plan.
"""

from decimal import Decimal, ROUND_FLOOR

from . import contracts as C


class ExitError(ValueError):
    pass


def _side(side):
    try:
        return C.side_of(side)
    except C.ContractError as exc:
        raise ExitError(str(exc))


def stop_price(inst, side, entry, rule, or_high=None, or_low=None):
    side = _side(side)
    e = C.require_on_tick(entry, inst.spec, "entry")
    long = side == "buy"
    rule = (rule or "").strip().lower()
    if rule in ("or-mid", "or-opposite"):
        if or_high is None or or_low is None:
            raise ExitError("%s needs the opening range high and low" % rule)
        hi, lo = C.dec(or_high, "or_high"), C.dec(or_low, "or_low")
        if lo >= hi:
            raise ExitError("opening range low %s must be under its high %s" % (lo, hi))
        raw = (hi + lo) / 2 if rule == "or-mid" else (lo if long else hi)
        s = C.conservative_stop(raw, inst.spec, side)
        label = "opening-range %s" % ("midpoint" if rule == "or-mid" else ("low" if long else "high"))
    elif rule.startswith("ticks:"):
        n = int(rule.split(":", 1)[1])
        if n <= 0:
            raise ExitError("ticks:N needs N above zero")
        s = e - n * inst.tick_size if long else e + n * inst.tick_size
        label = "%d ticks" % n
    elif rule.startswith("points:"):
        pts = C.dec(rule.split(":", 1)[1], "points")
        if pts <= 0:
            raise ExitError("points:X needs X above zero")
        s = C.conservative_stop(e - pts if long else e + pts, inst.spec, side)
        label = "%s points" % pts
    elif rule.startswith("price:"):
        s = C.require_on_tick(rule.split(":", 1)[1], inst.spec, "stop")
        label = "your price"
    else:
        raise ExitError("stop rule must be or-mid, or-opposite, ticks:N, points:X or price:X, not %r" % rule)
    if (long and s >= e) or (not long and s <= e):
        raise ExitError("the stop %s is not on the losing side of a %s entry at %s" % (s, "long" if long else "short", e))
    return s, label


def target_price(inst, side, entry, stop, rule):
    side = _side(side)
    long = side == "buy"
    e, s = C.dec(entry, "entry"), C.dec(stop, "stop")
    risk = abs(e - s)
    rule = (rule or "2R").strip().upper()
    if rule.endswith("R"):
        mult = C.dec(rule[:-1], "R multiple")
        if mult <= 0:
            raise ExitError("the R multiple must be above zero")
        raw = e + risk * mult if long else e - risk * mult
        t = C.conservative_target(raw, inst.spec, side)
        label = "%sR" % format(mult.normalize(), "f")
    elif rule.startswith("PRICE:"):
        t = C.require_on_tick(rule.split(":", 1)[1], inst.spec, "target")
        label = "your price"
    else:
        raise ExitError("target rule must be like 2R or price:X, not %r" % rule)
    if (long and t <= e) or (not long and t >= e):
        raise ExitError("the target %s is not on the winning side of the entry %s" % (t, e))
    return t, label


def plan(inst, side, entry, stop_rule, target_rule="2R", or_high=None, or_low=None, costs=None):
    """The exit plan as a dict of exact strings."""
    side = _side(side)
    e = C.require_on_tick(entry, inst.spec, "entry")
    s, s_label = stop_price(inst, side, e, stop_rule, or_high, or_low)
    t, t_label = target_price(inst, side, e, s, target_rule)
    risk_ticks = C.ticks_between(e, s, inst.spec)
    reward_ticks = C.ticks_between(e, t, inst.spec)
    costs = costs or {}
    commission = C.dec(costs.get("commission_round_turn", "0"), "commission_round_turn")
    slip_ticks = int(costs.get("slippage_ticks", 0))
    cost = commission + slip_ticks * inst.tick_value
    gross_risk = risk_ticks * inst.tick_value
    gross_reward = reward_ticks * inst.tick_value
    net_risk = gross_risk + cost
    net_reward = gross_reward - cost
    q = Decimal("0.01")
    return {
        "instrument": inst.as_dict(), "side": side, "entry": str(e),
        "stop": str(s), "stop_label": s_label, "target": str(t), "target_label": t_label,
        "risk_ticks": risk_ticks, "reward_ticks": reward_ticks,
        "per_unit": {"gross_risk": str(gross_risk), "gross_reward": str(gross_reward), "costs": str(cost),
                     "net_risk": str(net_risk), "net_reward": str(net_reward)},
        "reward_risk_gross": str((gross_reward / gross_risk).quantize(q, rounding=ROUND_FLOOR)),
        "reward_risk_net": str((net_reward / net_risk).quantize(q, rounding=ROUND_FLOOR)) if net_risk > 0 else None,
    }
