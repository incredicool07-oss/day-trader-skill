"""Phase 1.1: the ONE route from an approved order to a simulated position.

    trader-risk PASS -> trader-broker approve (your yes) -> ledger "proposed"
        -> simulate(): ledger "submitted" -> execsim -> positions journal
        -> account state -> ledger "filled" / "partially_filled" / "rejected"

No broker, no network. An order that is not in the ledger as "proposed"
(that is: never approved) cannot be simulated, a closing order can only reduce
a position that exists, and a lost answer keeps the order "submitted", which
freezes its account until reconcile() settles it from the journal.

reconcile() and recover() are what to run after a crash or a disconnection:
the positions journal is the record of what filled; the account states are
rebuilt from it (idempotently) and ledger orders that the journal shows filled
are closed in the ledger.
"""

import copy
import datetime
import os

from . import contracts as C
from . import costs as CO
from . import execsim as X
from . import econcal as EC
from . import futcheck as FC
from . import incidents as INC
from . import portfolio as P
from . import positions as POS
from . import propctx as PC
from . import risk as R
from . import safety as F


class SimError(F.SafetyError):
    pass


def _lock(ctx):
    return os.path.join(os.path.dirname(ctx["paths"]["state_dir"]), "prop.lock")


def _state_path(ctx, aid):
    return os.path.join(ctx["paths"]["state_dir"], "%s.json" % aid)


def _incident(accounts_path, code, severity, message, now_epoch, context=None):
    return INC.safe_record(PC.paths(accounts_path)["state"], "execution", code, severity, message, now_epoch,
                           context)


def simulate(accounts_path, order_id, reference, scenario, now_epoch, effect):
    """Fill an approved ledger order in simulation. Returns a report dict.
    Operational faults go to the incident log and feed the circuit breaker:
    a rejection or a lost answer is an error, a damaged state is critical."""
    try:
        rep = _simulate(accounts_path, order_id, reference, scenario, now_epoch, effect)
    except (F.StateError, OSError) as exc:
        _incident(accounts_path, "state_damaged", "critical", "%s: %s" % (type(exc).__name__, exc), now_epoch,
                  {"order_id": order_id})
        raise
    if rep["status"] == "no_answer":
        _incident(accounts_path, "no_answer", "error", "no answer from the simulated venue; the account is "
                  "frozen until reconciled", now_epoch, {"order_id": order_id, "account": rep["account"]})
    elif rep["status"] == "rejected":
        _incident(accounts_path, "rejected", "error", rep.get("note") or "rejected", now_epoch,
                  {"order_id": order_id, "account": rep["account"]})
    return rep


def _simulate(accounts_path, order_id, reference, scenario, now_epoch, effect):
    if effect not in POS.EFFECTS:
        raise SimError("effect must be open or close")
    ctx = PC.load(accounts_path)
    live = F.live_refusal(ctx["config"])
    if live:
        raise SimError(live)
    row = ctx["ledger"].states().get(order_id)
    if row is None:
        raise SimError("order %s is not in the ledger: only an order that passed trader-risk and got your yes "
                       "in trader-broker can be simulated" % order_id)
    if row["state"] != "proposed":
        raise SimError("order %s is %s, not proposed: it was already sent once" % (order_id, row["state"]))
    key = row["order"]
    aid = key["account"]
    rules, state = ctx["rules"][aid], ctx["states"][aid]
    spec = C.get_spec(key["symbol"])
    qty = int(key["qty"])
    side = C.side_of(key["side"])
    if effect == "open":
        why = entry_recheck(ctx, order_id, row, now_epoch)
        if why:
            with F.FileLock(_lock(ctx), int(now_epoch)):
                ctx["ledger"].transition(order_id, "cancelled", int(now_epoch), note="re-check at execution: " + why)
            _incident(accounts_path, "recheck_cancelled", "info", why, now_epoch, {"order_id": order_id})
            raise SimError("cancelled before sending, the limits changed since the approval: %s" % why)
    probe = copy.deepcopy(ctx["book"])
    try:                                      # reduce-only BEFORE anything is sent
        POS.apply(probe, POS.fill_event(aid, order_id, key["symbol"], side, qty, reference, effect,
                                        key["trade_date"], now_epoch))
    except POS.ReduceOnlyError as exc:
        raise SimError("refused before sending: %s" % exc)
    cm = CO.model(CO.for_root(rules.get("costs"), spec.root), spec)
    t = int(now_epoch)
    with F.FileLock(_lock(ctx), t):
        led = ctx["ledger"]
        led.transition(order_id, "submitted", t, note="simulated venue")
        res = X.execute(side, qty, reference, spec, scenario)
        report = {"order_id": order_id, "account": aid, "status": res["status"], "fills": [],
                  "note": res.get("note"), "costs_unverified": cm["unverified"], "simulation": True}
        if res["status"] == "no_answer":
            report["frozen"] = True
            return report
        if res["status"] == "rejected":
            led.transition(order_id, "rejected", t, note=res["note"])
            return report
        for f in res["fills"]:
            com, fees = X.fill_costs(cm, effect, f["qty"])
            ev = POS.fill_event(aid, order_id, key["symbol"], side, f["qty"], f["price"], effect,
                                key["trade_date"], t, com, fees,
                                stop=key.get("stop") if effect == "open" else None,
                                target=key.get("target") if effect == "open" else None,
                                note="scenario slippage %d tick(s)" % res.get("slippage_ticks", 0))
            b, _ = ctx["positions"].state()
            result = POS.apply(b, dict(ev))
            written = ctx["positions"].record(ev)
            state = POS.account_update(rules, state, written, result)
            F.atomic_write_json(_state_path(ctx, aid), state)
            report["fills"].append({"qty": f["qty"], "price": f["price"], "commission_usd": str(com),
                                    "fees_usd": str(fees), "realized_usd": str(result["realized_usd"]),
                                    "seq": written["seq"]})
        b, marks = ctx["positions"].state()          # open P&L and open risk follow the book
        sm = POS.summary(b, marks).get(aid, {"unrealized_usd": "0", "open_risk_usd": "0"})
        state = POS.mark_account(rules, state, sm["unrealized_usd"], sm["open_risk_usd"])
        F.atomic_write_json(_state_path(ctx, aid), state)
        if res["status"] == "filled":
            led.transition(order_id, "filled", t)
        else:
            led.transition(order_id, "acknowledged", t)
            led.transition(order_id, "partially_filled", t, note=res["note"])
            led.transition(order_id, "cancelled", t, note="the rest (%d) was cancelled" % res["cancelled_qty"])
        report["balance"] = state["balance"]
        return report


def entry_recheck(ctx, order_id, row, now_epoch=None):
    """The limits again, at execution time, on the state as it is NOW: the
    account's size (daily, weekly, review stop, drawdown, contracts, costs),
    the account and joint guards, trades per day, and the limits across the
    three accounts. Returns the reason to refuse, or None."""
    key = row["order"]
    aid = key["account"]
    td = key["trade_date"]
    d = R.size(ctx["rules"][aid], ctx["states"][aid], key["symbol"], key["side"], key["entry"], key["stop"],
               blocked_by=PC.account_guards(ctx, aid, td), trade_date=td)
    if d["verdict"] != "OK":
        return "; ".join(d["reasons"])
    if int(key["qty"]) > d["qty"]:
        return "%s contracts, %s allows %d now (%s)" % (key["qty"], aid, d["qty"], d["bound_by"])
    states = ctx["ledger"].states()
    n = FC.trades_on(states, aid, td)                 # this order included
    cap = PC.max_trades(ctx, aid, None)
    if cap is not None and n > cap:
        return "%d entries today on %s, the limit is %d" % (n, aid, cap)
    positions = FC.ledger_positions(states, td) + PC.book_positions(ctx, td)
    _, viol = P.check_limits(positions, ctx["limits"])
    viol = viol + PC.joint_room_violations(ctx, td, positions)
    if viol:
        return "; ".join(viol)
    if now_epoch is not None:                         # Phase 2A.1: a release may have come closer since
        now_utc = datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=int(now_epoch))
        ok, why = EC.check(ctx.get("calendar"), now_utc, td)
        if not ok:
            return "economic calendar: " + why
    return None


def mark(accounts_path, symbol, price, now_epoch):
    """Record a price and bring every account's open P&L, equity, peak equity
    and intraday trailing level up to date."""
    ctx = PC.load(accounts_path)
    t = int(now_epoch)
    with F.FileLock(_lock(ctx), t):
        ev = ctx["positions"].mark(symbol, price, t)
        b, marks = ctx["positions"].state()
        summ = POS.summary(b, marks)
        out = {}
        for aid, rules in sorted(ctx["rules"].items()):
            s = summ.get(aid, {"unrealized_usd": "0", "open_risk_usd": "0", "unpriced": []})
            st = POS.mark_account(rules, ctx["states"][aid], s["unrealized_usd"], s["open_risk_usd"])
            F.atomic_write_json(_state_path(ctx, aid), st)
            out[aid] = {"equity": st["equity"], "peak_equity": st["peak_equity"], "open_pnl": st["open_pnl"],
                        "open_risk": st["open_risk"], "liquidation_level": str(R.liquidation_level(rules, st)),
                        "breached": bool(st.get("breached")), "unpriced": s["unpriced"]}
        return {"mark_seq": ev["seq"], "accounts": out}


def recover(accounts_path, now_epoch):
    """After a crash: re-apply fills the account states missed, and settle
    ledger orders the journal shows filled. Safe to run any number of times."""
    ctx = PC.load(accounts_path)
    t = int(now_epoch)
    with F.FileLock(_lock(ctx), t):
        events = ctx["positions"].journal.events()
        states, done = POS.recover(ctx["rules"], ctx["states"], events)
        for aid in sorted({d["account"] for d in done}):
            F.atomic_write_json(_state_path(ctx, aid), states[aid])
        settled = reconcile_ledger(ctx, events, t)
    if done:
        _incident(accounts_path, "state_behind_journal", "warning", "re-applied %d fill(s) from the journal"
                  % len(done), t)
    return {"reapplied": done, "ledger_settled": settled,
            "still_frozen": {a: ctx["ledger"].frozen(a) for a in ctx["rules"] if ctx["ledger"].frozen(a)}}


def reconcile_ledger(ctx, events, t):
    """A submitted/unknown order that has fills in the journal is closed in the
    ledger; one with no fills stays frozen: the user must decide (in a real
    setup, by asking the broker; here there is nothing else to ask)."""
    filled = {}
    for ev in events:
        if ev.get("type") == "fill" and ev.get("order_id"):
            filled[ev["order_id"]] = filled.get(ev["order_id"], 0) + int(ev["qty"])
    out = []
    for oid, row in sorted(ctx["ledger"].states().items()):
        if row["state"] not in F.FREEZING or oid not in filled:
            continue
        want = int(row["order"]["qty"])
        if filled[oid] >= want:
            ctx["ledger"].transition(oid, "filled", t, note="reconciled from the positions journal")
            out.append({"order_id": oid, "state": "filled"})
        else:
            if row["state"] == "submitted":
                ctx["ledger"].transition(oid, "acknowledged", t)
            ctx["ledger"].transition(oid, "partially_filled", t, note="reconciled: %d of %d" % (filled[oid], want))
            ctx["ledger"].transition(oid, "cancelled", t, note="reconciled: the rest is cancelled")
            out.append({"order_id": oid, "state": "partially_filled"})
    return out


def cancel_lost(accounts_path, order_id, now_epoch, reason):
    """The user's decision for a frozen order with no fill: cancel it."""
    ctx = PC.load(accounts_path)
    t = int(now_epoch)
    row = ctx["ledger"].states().get(order_id)
    if row is None or row["state"] not in F.FREEZING:
        raise SimError("order %s is not waiting for an answer" % order_id)
    if not reason:
        raise SimError("say why it is safe to cancel (for example: checked, nothing filled)")
    with F.FileLock(_lock(ctx), t):
        if row["state"] == "submitted":
            ctx["ledger"].transition(order_id, "unknown", t, note="no answer")
        ctx["ledger"].transition(order_id, "cancelled", t, note=reason)
    return {"order_id": order_id, "state": "cancelled"}
