"""The three simulated funded accounts as one context, for trader-budget and
trader-risk.

load() reads trader/accounts.json (must say "mode": "simulation") and each
account's state from trader/state/prop/, plus the shared guards: the kill
switch, the circuit breaker and the order ledger (orders without a final
answer freeze their account). A missing or damaged file is an error.

allocate() sizes one futures plan on every account from its own drawdown,
then, if the orders together break a portfolio limit (combined risk,
correlated risk, exposure per index), takes one contract off the largest
order (ties: the last account id) and checks again, until every limit holds
or nothing is left. Deterministic: same inputs, same orders.
"""

import os

from . import instrument as TI
from . import portfolio as P
from . import risk as R
from . import safety as F

DEFAULT_LIMITS = {
    "max_combined_risk_usd": "300",
    "max_correlated_risk_usd": "300",
    "max_group_gross_micros": 30,
    "max_open_positions": 6,
    "max_accounts_same_group": 3,
}


class PropContextError(ValueError):
    pass


def paths(accounts_path):
    root = os.path.dirname(os.path.abspath(accounts_path))
    st = os.path.join(root, "state")
    return {"config": accounts_path, "state_dir": os.path.join(st, "prop"),
            "kill": os.path.join(st, "killswitch.json"), "breaker": os.path.join(st, "breaker.json"),
            "ledger": os.path.join(st, "orders.ledger.jsonl")}


def load(accounts_path):
    p = paths(accounts_path)
    if not os.path.exists(accounts_path):
        raise PropContextError("no %s: run /trader-prop init first" % accounts_path)
    cfg = F.read_json(accounts_path)
    if cfg.get("mode") != "simulation":
        raise PropContextError("%s must say \"mode\": \"simulation\": futures here are simulation only" % accounts_path)
    rules = {}
    for r in cfg.get("accounts", []):
        R.validate_rules(r)
        if r["id"] in rules:
            raise PropContextError("account id %s appears twice" % r["id"])
        rules[r["id"]] = r
    if not rules:
        raise PropContextError("no accounts in %s" % accounts_path)
    states = {}
    for aid in rules:
        sp = os.path.join(p["state_dir"], "%s.json" % aid)
        if not os.path.exists(sp):
            raise PropContextError("no state for %s: run /trader-prop init first" % aid)
        states[aid] = F.read_json(sp)
    guards = []
    ks = F.KillSwitch(p["kill"]).state()
    if ks["engaged"]:
        guards.append("kill switch on: %s" % ks["reason"])
    if F.CircuitBreaker(p["breaker"]).tripped():
        guards.append("circuit breaker tripped: reset it by hand after checking")
    ledger = F.OrderLedger(p["ledger"])
    frozen = {aid: ledger.frozen(aid) for aid in rules}
    limits = dict(DEFAULT_LIMITS)
    limits.update(cfg.get("portfolio_limits") or {})
    return {"paths": p, "config": cfg, "rules": rules, "states": states, "guards": guards,
            "ledger": ledger, "frozen": frozen, "limits": limits}


def account_guards(ctx, aid):
    g = list(ctx["guards"])
    if ctx["frozen"].get(aid):
        g.append("orders without a final answer on %s (%s): reconcile first" % (aid, ", ".join(ctx["frozen"][aid])))
    return g


def position_of(inst, aid, side, qty, entry, stop, costs_per_unit):
    return {"account": aid, "group": inst.group, "side": side, "qty": int(qty), "entry": str(entry),
            "stop": str(stop), "point_value": str(inst.point_value), "micros": inst.micro_equivalent(qty),
            "costs_per_unit": str(costs_per_unit)}


def allocate(ctx, inst, side, entry, stop, trade_date, extra_positions=()):
    """{account: decision} with qty fitted to the portfolio limits, plus the
    exposure report and the list of reductions made."""
    decisions = {}
    for aid in sorted(ctx["rules"]):
        d = R.size(ctx["rules"][aid], ctx["states"][aid], inst.symbol, side, entry, stop,
                   blocked_by=account_guards(ctx, aid), trade_date=trade_date)
        decisions[aid] = d
    qty = {aid: (d["qty"] if d["verdict"] == "OK" else 0) for aid, d in decisions.items()}
    cost = {aid: (d.get("risk_per_unit") or {}).get("total", "0") for aid, d in decisions.items()}
    stop_cost = {aid: (d.get("risk_per_unit") or {}).get("stop", "0") for aid, d in decisions.items()}
    reductions = []

    def positions():
        out = list(extra_positions)
        for aid in sorted(qty):
            if qty[aid] > 0:
                c = str(R._d(cost[aid], "c") - R._d(stop_cost[aid], "s"))
                out.append(position_of(inst, aid, side, qty[aid], entry, stop, c))
        return out

    rep, viol = P.check_limits(positions(), ctx["limits"])
    while viol and any(q > 0 for q in qty.values()):
        top = max(qty.values())
        aid = sorted(a for a, q in qty.items() if q == top)[-1]
        qty[aid] -= 1
        reductions.append({"account": aid, "to": qty[aid], "because": viol[0]})
        rep, viol = P.check_limits(positions(), ctx["limits"])
    for aid, d in decisions.items():
        if d["verdict"] == "OK" and qty[aid] != d["qty"]:
            d["qty_before_portfolio"] = d["qty"]
            d["qty"] = qty[aid]
            d["max_loss_usd"] = str(R._cents(R._d(d["risk_per_unit"]["total"], "total") * qty[aid]))
            if qty[aid] == 0:
                d["verdict"] = "BLOCK"
                d["reasons"].append("portfolio limits leave no room on this account")
    return {"decisions": decisions, "exposure": rep, "violations": viol, "reductions": reductions,
            "instrument": inst.as_dict()}


def resolve_future(symbol, on_date):
    return TI.resolve(symbol, "future", on_date)
