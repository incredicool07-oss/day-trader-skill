"""The risk check for simulated futures orders (used by trader-risk and
trader-broker).

check_orders() takes the orders trader-budget wrote, the three-account
context (propctx.load) and the clock, and returns one verdict per order. An
entry passes only when EVERY objective criterion in gate.evaluate() passes,
plus the order-level checks below:

  format      account known, contract resolvable, buy or sell, whole contracts,
              market bracket, simulation flag, stop and target on the tick grid
              and on the right side of the entry
  plan date   the plan is for the CME trade date of `now`
  size        qty no larger than tradercore.risk.size() allows on that account
              today (drawdown left, daily limit, max contracts, guards)
  data        the signal was made on checked, labelled data; synthetic is
              refused; in paper-live mode the signal must be fresh
  portfolio   the passed orders together stay inside the portfolio limits
  duplicate   the deterministic order id is not in the ledger nor earlier in
              this batch

An exit (kind "exit") is never blocked by a day limit, a window or the gate:
getting out is always allowed. Nothing here talks to a broker.
"""

import datetime

from . import contracts as C
from . import gate as G
from . import signals as SG
from . import instrument as TI
from . import portfolio as P
from . import propctx as PC
from . import risk as R
from . import session as S
from . import safety as F

DEFAULTS = {"min_reward_risk_net": "1", "max_trades_per_day": 3, "max_signal_age_seconds": 300,
            "no_entries_before": None, "no_entries_after": None}
DONE = ("declined", "cancelled", "rejected")
IN_BOOK = ("filled", "partially_filled", "closed")


class FutCheckError(ValueError):
    pass


def settings(cfg):
    """Futures settings: cfg["futures"] first, then the stock keys it shares."""
    cfg = cfg or {}
    out = dict(DEFAULTS)
    for k in ("max_trades_per_day", "no_entries_before", "no_entries_after"):
        if cfg.get(k) is not None:
            out[k] = cfg[k]
    if cfg.get("min_reward_risk") is not None:
        out["min_reward_risk_net"] = str(cfg["min_reward_risk"])
    out.update({k: v for k, v in (cfg.get("futures") or {}).items() if not str(k).startswith("_")})
    return out


def _hhmm(text):
    if text in (None, ""):
        return None
    try:
        h, m = str(text).split(":")
        return datetime.time(int(h), int(m))
    except ValueError:
        raise FutCheckError("time %r must look like 09:45" % text)


def entry_window(et, st):
    """(ok, reason) for the New York time `et` against no_entries_before/after.
    With neither set, any open Globex minute is inside the window."""
    before, after = _hhmm(st.get("no_entries_before")), _hhmm(st.get("no_entries_after"))
    t = et.time().replace(second=0, microsecond=0)
    if before is not None and t < before:
        return False, "no new entries before %s New York (it is %s)" % (before.strftime("%H:%M"), t.strftime("%H:%M"))
    if after is not None and t > after:
        return False, "no new entries after %s New York (it is %s)" % (after.strftime("%H:%M"), t.strftime("%H:%M"))
    return True, None


def ledger_order(o, trade_date):
    """The ledger's view of a budget order (the fields that make its id)."""
    plan = o.get("plan") or {}
    return {"account": o.get("account"), "trade_date": trade_date, "symbol": o.get("symbol"),
            "side": o.get("side"), "qty": o.get("qty"), "type": o.get("type", "market"),
            "entry": plan.get("entry"), "stop": o.get("stop_loss_stop_price"),
            "target": o.get("take_profit_limit_price"), "intent": plan.get("intent") or "unnamed"}


def _epoch(utc):
    return int((utc - datetime.datetime(1970, 1, 1)).total_seconds())


def _parse_iso(text):
    if not text:
        return None
    try:
        return datetime.datetime.strptime(str(text).rstrip("Z")[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None


def trades_on(ledger_states, aid, trade_date):
    """Entries on this account and trade date (an exit closes a trade, it is not a new one;
    a row without a kind, from before Phase 1.1, counts as an entry: the safe way)."""
    return sum(1 for r in ledger_states.values()
               if r["account"] == aid and r["order"].get("trade_date") == trade_date and r["state"] not in DONE
               and r.get("kind", "entry") != "exit")


def ledger_positions(states, trade_date):
    """Orders already in the ledger for this trade date and not declined,
    cancelled or rejected count as exposure (stop risk only; costs unknown)."""
    out = []
    for r in sorted(states.values(), key=lambda r: r["id"]):
        o = r["order"]
        if o.get("trade_date") != trade_date or r["state"] in DONE or r["state"] in IN_BOOK:
            continue                 # filled orders are counted from the position book instead
        if r.get("kind") == "exit":
            continue                 # a pending close reduces exposure; it never adds risk
        try:
            inst = TI.resolve(o["symbol"], "future", datetime.date.fromisoformat(trade_date))
            out.append(PC.position_of(inst, r["account"], o["side"], o["qty"], o["entry"], o["stop"], "0"))
        except (KeyError, TypeError, ValueError, TI.InstrumentError, C.ContractError):
            raise FutCheckError("ledger order %s cannot be read as a position" % r["id"])
    return out


def reduce_only(ctx, aid, inst, side, qty, closing):
    """An exit may only reduce an open simulated position: same account, same
    contract, the other side, no more than is held (minus exits already passed
    in this batch). It can never open or flip a position."""
    pos = (ctx.get("book") or {}).get(aid, {}).get(inst.symbol)
    if not pos:
        return ["reduce-only: %s holds no %s, so a closing order would OPEN a position" % (aid, inst.symbol)]
    if pos["side"] == side:
        return ["reduce-only: %s is %s %d %s; a close must be the other side, this one would ADD"
                % (aid, "long" if pos["side"] == "buy" else "short", pos["qty"], inst.symbol)]
    left = pos["qty"] - closing.get((aid, inst.symbol), 0)
    if qty > left:
        return ["reduce-only: %s holds %d %s still to close; %d would open %d the other way"
                % (aid, left, inst.symbol, qty, qty - left)]
    closing[(aid, inst.symbol)] = closing.get((aid, inst.symbol), 0) + qty
    return []


def _format(o, ctx, trade_date):
    """(reasons, entry_reasons, inst, side, entry, stop, target, qty) for one
    order. `reasons` apply to every order; `entry_reasons` (bracket and prices)
    only to an entry."""
    reasons, more = [], []
    aid = o.get("account")
    if aid not in ctx["rules"]:
        reasons.append("format: unknown account %r (accounts: %s)" % (aid, ", ".join(sorted(ctx["rules"]))))
    if o.get("simulation") is not True:
        reasons.append("format: a futures order here must say \"simulation\": true")
    side = str(o.get("side", "")).lower()
    if side not in ("buy", "sell"):
        reasons.append("format: side must be buy or sell, got %r" % o.get("side"))
    try:
        q = o.get("qty")
        if isinstance(q, float) or str(q).strip() != str(int(str(q).strip())) or int(q) < 1:
            raise ValueError
        qty = int(q)
    except (TypeError, ValueError):
        reasons.append("format: qty must be a whole number of contracts, 1 or more, got %r" % o.get("qty"))
        qty = 0
    if str(o.get("type", "market")).lower() != "market" or str(o.get("order_class", "")).lower() != "bracket":
        more.append("format: a futures entry must be a market bracket order")
    inst = entry = stop = target = None
    try:
        inst = TI.resolve(str(o.get("symbol", "")), "future", datetime.date.fromisoformat(trade_date))
        front = TI.resolve(inst.root, "future", datetime.date.fromisoformat(trade_date))
        if inst.symbol != str(o.get("symbol", "")).upper():
            reasons.append("format: give the full contract code, not %r (the front one is %s)" % (o.get("symbol"), front.symbol))
        elif inst.symbol != front.symbol:
            more.append("contract: %s is not the front contract on %s (it is %s): trade the front one"
                        % (inst.symbol, trade_date, front.symbol))
    except (TI.InstrumentError, C.ContractError, ValueError) as e:
        reasons.append("format: %s" % e)
    plan = o.get("plan") if isinstance(o.get("plan"), dict) else {}
    if inst is not None:
        try:
            entry = C.require_on_tick(str(plan.get("entry")), inst.spec, "entry")
            stop = C.require_on_tick(str(o.get("stop_loss_stop_price")), inst.spec, "stop")
            target = C.require_on_tick(str(o.get("take_profit_limit_price")), inst.spec, "target")
        except (C.ContractError, ValueError, TypeError) as e:
            more.append("format: %s" % e)
        if stop is not None:
            try:
                planned = C.dec(str(plan.get("stop")), "plan stop") if plan.get("stop") not in (None, "") else None
            except (C.ContractError, ValueError):
                planned = None
            if planned is None:
                more.append("stop: the plan has no stop, so the order's stop cannot be checked against it")
            elif planned != stop:
                more.append("stop: the order's stop %s is not the plan's %s. Sizing never moves the stop: a "
                            "closer stop to fit more contracts is refused" % (stop, planned))
    if entry is not None and stop is not None and target is not None and side in ("buy", "sell"):
        if side == "buy" and not (stop < entry < target):
            more.append("bracket: a long needs stop < entry < target (got %s / %s / %s)" % (stop, entry, target))
        if side == "sell" and not (target < entry < stop):
            more.append("bracket: a short needs target < entry < stop (got %s / %s / %s)" % (target, entry, stop))
    return reasons, more, inst, side, entry, stop, target, qty


def check_orders(orders, ctx, cfg, now_utc):
    """orders: list of (index, order). Returns a list of result dicts."""
    st = settings(cfg)
    ses = S.session_info(now_utc)
    trade_date = ses["trade_date"]
    et = S.to_eastern(now_utc)
    win = entry_window(et, st)
    states = ctx["ledger"].states()
    now_epoch = _epoch(now_utc)
    results, batch_ids, batch_trades = [], set(), {}
    passed_positions = ledger_positions(states, trade_date) + PC.book_positions(ctx, trade_date)
    closing = {}

    for idx, o in orders:
        kind = "exit" if str(o.get("kind", "")).lower() == "exit" else "entry"
        reasons, warns, info = [], [], []
        fmt, more, inst, side, entry, stop, target, qty = _format(o, ctx, trade_date)
        reasons.extend(fmt)
        if kind == "entry":
            reasons.extend(more)
        aid = o.get("account")
        plan = o.get("plan") if isinstance(o.get("plan"), dict) else {}
        gate = None
        sizing = None
        max_loss = None
        oid = None
        if kind == "exit":
            if not reasons:
                reasons.extend(reduce_only(ctx, aid, inst, side, qty, closing))
            warns.append("exit: getting out is never blocked by a day limit, a window or the gate")
        elif not reasons:
            if plan.get("date") != trade_date:
                reasons.append("plan: the plan is for %s, the CME trade date now is %s" % (plan.get("date"), trade_date))
            sizing = R.size(ctx["rules"][aid], ctx["states"][aid], inst.symbol, side, entry, stop,
                            blocked_by=PC.account_guards(ctx, aid, trade_date), trade_date=trade_date)
            if sizing["verdict"] == "OK" and qty > sizing["qty"]:
                reasons.append("size: %d contracts, but %s allows %d today (%s)"
                               % (qty, aid, sizing["qty"], sizing["bound_by"]))
            rpu = sizing.get("risk_per_unit") or {"total": "0", "stop": "0"}
            per = C.dec(rpu["total"], "risk")
            extra = per - C.dec(rpu["stop"], "stop")
            max_loss = str(R._cents(per * qty))
            lo = F.order_id(ledger_order(o, trade_date))
            oid = lo
            dup = lo in states or lo in batch_ids
            data = plan.get("data") if isinstance(plan.get("data"), dict) else {}
            kind_d = data.get("kind")
            mode = "replay" if kind_d == "historical" else "paper-live"
            as_of = _parse_iso(data.get("as_of"))
            age = int((now_utc - as_of).total_seconds()) if as_of else None
            pos = PC.position_of(inst, aid, side, qty, entry, stop, extra)
            cand = passed_positions + [pos]
            _, viol = P.check_limits(cand, ctx["limits"])
            viol = viol + PC.joint_room_violations(ctx, trade_date, cand)
            n_today = trades_on(states, aid, trade_date) + batch_trades.get(aid, 0)
            size_view = dict(sizing)
            if sizing["verdict"] == "OK" and qty > sizing["qty"]:
                size_view = dict(sizing, verdict="BLOCK", reasons=["qty above the size allowed"])
            gate = G.evaluate(mode, session=ses, entry_window=win, data_report=data.get("check"),
                              data_kind=kind_d, data_age_seconds=age,
                              max_data_age_seconds=st["max_signal_age_seconds"],
                              plan={"side": side, "entry": str(entry), "stop": str(stop), "target": str(target),
                                    "reward_risk_net": plan.get("reward_risk_net")},
                              min_reward_risk_net=st["min_reward_risk_net"], sizing=size_view,
                              guards=PC.account_guards(ctx, aid, trade_date), trades_today=n_today,
                              max_trades_per_day=PC.max_trades(ctx, aid, st["max_trades_per_day"]),
                              portfolio_violations=viol,
                              duplicate=dup)
            for row in gate["criteria"]:
                if not row["ok"]:
                    reasons.append("%s: %s" % (row["id"], row["detail"]))
            policy = st.get("market_checks_without_quotes", "block")
            if policy != "block":
                # Phase 2B: cost_model exists only for EXPLORATORY backtests (prop.py backtest --policy
                # cost_model, results labelled as estimates). A new entry on the simulated route always needs
                # the signal's bid/ask quotes. Exits never reach this check: reducing risk is always allowed.
                reasons.append("spread policy: %s is allowed only in exploratory backtests (estimates); the "
                               "simulated route needs bid/ask quotes (market_checks_without_quotes: block)" % policy)
            sig, sig_warns = SG.evaluate(ctx.get("calendar"), now_utc, trade_date, data.get("market"),
                                         dict(st, market_checks_without_quotes="block"))
            for row in sig:                 # Phase 2A.1: calendar, spread, liquidity, data quality
                if not row["ok"]:
                    reasons.append("%s: %s" % (row["id"], row["detail"]))
            warns.extend(sig_warns)
            gate = dict(gate, signal_checks=sig)
            if kind_d == "synthetic":
                reasons.append("data: synthetic data only tests the software; it never makes a signal")
            info.append("%s %s on %s: %d contracts, $%s at the stop, %s mode"
                        % ("long" if side == "buy" else "short", inst.symbol, aid, qty, max_loss, mode))
        verdict = "BLOCK" if reasons else "PASS"
        if verdict == "PASS" and kind == "entry":
            passed_positions.append(pos)
            batch_ids.add(oid)
            batch_trades[aid] = batch_trades.get(aid, 0) + 1
        results.append({
            "index": idx, "asset": "future", "account": aid, "symbol": str(o.get("symbol", "")).upper(),
            "side": side, "kind": kind, "amount": "%s contracts" % o.get("qty"), "value_usd": None,
            "entry_ref": str(entry) if entry is not None else None, "entry_ref_from": "plan",
            "stop": str(stop) if stop is not None else None, "target": str(target) if target is not None else None,
            "risk_per_share": (sizing or {}).get("risk_per_unit"), "max_loss": max_loss,
            "reward_risk": plan.get("reward_risk_net"), "order_id": oid, "verdict": verdict,
            "reasons": reasons, "warnings": warns, "info": info, "gate": gate,
            "session": ses, "trade_date": trade_date, "checked_epoch": now_epoch,
        })
    return results
