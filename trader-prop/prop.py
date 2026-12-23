#!/usr/bin/env python3
"""Three independent simulated funded accounts for trader-prop. Standard library only.

    python3 prop.py init                                   # trader/state/prop/sim-*.json
    python3 prop.py status                                 # drawdown left, buffer, budget
    python3 prop.py size MNQ --side buy --entry 21000.25 --stop 20990.25
    python3 prop.py size MES --side sell --entry 6000.00 --stop 6006.00 --account sim-2
    python3 prop.py record --account sim-1 --pnl -52.50 --note "stop hit"
    python3 prop.py close-day --date 2026-12-08
    python3 prop.py kill on --reason "feed down"           # blocks every new entry
    python3 prop.py kill off --reason "feed back, checked"

Rules come from trader/accounts.json (copied from accounts.example.json by
init). State lives in trader/state/prop/<id>.json, one file per account,
written atomically under a lock. Sizing is from the drawdown that is left, in
exact decimals, and every decision prints its inputs_sha256 so it can be
repeated. SIMULATION ONLY: this tool never talks to a broker.
"""

import argparse
import datetime
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "trader-core"))

from tradercore import contracts as C  # noqa: E402
from tradercore import futcheck as FC  # noqa: E402
from tradercore import portfolio as P  # noqa: E402
from tradercore import positions as POS  # noqa: E402
from tradercore import propctx as PC  # noqa: E402
from tradercore import risk as R       # noqa: E402
from tradercore import safety as F     # noqa: E402
from tradercore import session as S    # noqa: E402
from tradercore import simrun as SR    # noqa: E402
from tradercore import profilesim as PS  # noqa: E402
from tradercore import firms as FI       # noqa: E402
from tradercore import incidents as INC  # noqa: E402
from tradercore import backtest as BT    # noqa: E402
from tradercore import audit as AU       # noqa: E402
from tradercore import officialcal as OC  # noqa: E402
from tradercore import econcal as EC     # noqa: E402
from tradercore import strategy as STG   # noqa: E402

EXAMPLE = os.path.join(HERE, "accounts.example.json")


class PropError(Exception):
    pass


def paths(root):
    st = os.path.join(root, "state")
    return {"config": os.path.join(root, "accounts.json"), "state_dir": os.path.join(st, "prop"),
            "lock": os.path.join(st, "prop.lock"), "kill": os.path.join(st, "killswitch.json"),
            "breaker": os.path.join(st, "breaker.json"), "ledger": os.path.join(st, "orders.ledger.jsonl"),
            "positions": os.path.join(st, "positions.journal.jsonl"), "state": st,
            "incidents": os.path.join(st, "incidents.jsonl")}


def now_utc(a):
    if getattr(a, "now", None):
        return S.parse_eastern(a.now)
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def epoch(utc):
    return int((utc - datetime.datetime(1970, 1, 1)).total_seconds())


def load_config(p):
    cfg = F.read_json(p["config"])
    if cfg.get("mode") != "simulation":
        raise PropError("trader/accounts.json must say \"mode\": \"simulation\"; this tool is simulation only")
    if cfg.get("use") == "comparison_only":
        raise PropError("trader/accounts.json is a comparison-only profile (experiment %s): it can be compared with "
                        "prop.py compare, never used as the active config" % cfg.get("experiment"))
    ids = [x["id"] for x in cfg.get("accounts", [])]
    if len(ids) != len(set(ids)) or not ids:
        raise PropError("account ids must be present and unique")
    for r in cfg["accounts"]:
        R.validate_rules(r)
    return cfg


def pick(cfg, which):
    if not which or which == "all":
        return cfg["accounts"]
    out = [r for r in cfg["accounts"] if r["id"] == which]
    if not out:
        raise PropError("no account %r (have: %s)" % (which, ", ".join(r["id"] for r in cfg["accounts"])))
    return out


def state_path(p, rid):
    return os.path.join(p["state_dir"], "%s.json" % rid)


def load_state(p, rules):
    return F.read_json(state_path(p, rules["id"]))


def guards(p):
    out = []
    ks = F.KillSwitch(p["kill"]).state()
    if ks["engaged"]:
        out.append("kill switch on: %s" % ks["reason"])
    if F.CircuitBreaker(p["breaker"]).tripped():
        out.append("circuit breaker tripped after repeated errors: resolve the incidents, then prop.py breaker reset --reason")
    return out


# ---------------------------------------------------------------- commands

def cmd_init(a, p):
    if not os.path.exists(p["config"]):
        os.makedirs(os.path.dirname(os.path.abspath(p["config"])), exist_ok=True)
        shutil.copyfile(EXAMPLE, p["config"])
        print("Wrote %s from the template. Replace the placeholder rules with a firm's published ones." % p["config"])
    cfg = load_config(p)
    with F.FileLock(p["lock"], epoch(now_utc(a))):
        for r in cfg["accounts"]:
            sp = state_path(p, r["id"])
            if os.path.exists(sp) and not a.force:
                print("%s: state exists, kept (use --force to start it over)" % r["id"])
                continue
            F.atomic_write_json(sp, R.new_state(r))
            print("%s: new simulated account, balance $%s" % (r["id"], r["starting_balance"]))
    return 0


def _status_row(r, st):
    b = R.trade_budget(r, st)
    return {"account": r["id"], "model": r["model"], "drawdown_type": r["drawdown"]["type"],
            "balance": st["balance"], "breached": st["breached"], "day_locked": bool(st.get("day_locked")), **b}


def cmd_status(a, p):
    cfg = load_config(p)
    rows = [_status_row(r, load_state(p, r)) for r in pick(cfg, a.account)]
    g = guards(p)
    if a.json:
        print(json.dumps({"guards": g, "accounts": rows}, indent=2))
        return 0
    print("SIMULATION. Risk is measured on the drawdown left, not on the $50,000.")
    for x in rows:
        flag = "  BREACHED" if x["breached"] else ("  DAY LOCKED" if x["day_locked"] else "")
        print("%-6s balance $%s  liquidation $%s  drawdown left $%s  daily left %s  buffer $%s  "
              "per-trade budget $%s (%s)%s"
              % (x["account"], x["balance"], x["liquidation_level"], x["drawdown_left"],
                 ("$" + x["daily_left"]) if x["daily_left"] is not None else "none", x["buffer"],
                 x["budget"], x["budget_bound_by"], flag))
    for line in g:
        print("BLOCKED: " + line)
    return 0


def cmd_size(a, p):
    cfg = load_config(p)
    utc = now_utc(a)
    info = S.session_info(utc)
    blocked = guards(p)
    if not info["tradable"] and not a.plan_ahead:
        blocked.append("market not tradable now (%s); pass --plan-ahead to size for later" % info["reason"])
    ledger = F.OrderLedger(p["ledger"])
    decisions = []
    for r in pick(cfg, a.account):
        st = load_state(p, r)
        extra = list(blocked)
        frozen = ledger.frozen(r["id"])
        if frozen:
            extra.append("orders without a final answer (%s): reconcile first" % ", ".join(frozen))
        decisions.append(R.size(r, st, a.symbol, a.side, a.entry, a.stop, blocked_by=extra,
                                trade_date=info["trade_date"]))
    if a.json:
        print(json.dumps({"session": info, "decisions": decisions}, indent=2))
        return 0
    print("SIMULATION, %s New York, %s. Same inputs give the same answer (inputs_sha256)." % (info["et"], info["segment"]))
    for d in decisions:
        print()
        print("%s  %s  %s %s  entry %s stop %s" % (d["account"], d["verdict"], d["side"], d["symbol"],
                                                    d.get("entry", a.entry), d.get("stop", a.stop)))
        if "risk_per_unit" in d:
            u = d["risk_per_unit"]
            print("  per %s: stop $%s + slippage $%s + commission $%s = $%s"
                  % (d["unit"][:-1], u["stop"], u["slippage"], u["commission"], u["total"]))
            b = d["budget"]
            print("  drawdown left $%s, daily left %s, buffer $%s, budget $%s (%s)"
                  % (b["drawdown_left"], ("$" + b["daily_left"]) if b["daily_left"] else "none",
                     b["buffer"], b["budget"], b["budget_bound_by"]))
            print("  size %d %s, bound by %s; max loss at the stop $%s = %s %% of the drawdown left "
                  "(%s %% of the nominal balance)"
                  % (d["qty"], d["unit"], d["bound_by"], d["max_loss_usd"], d["pct_of_drawdown_left"],
                     d["pct_of_nominal"]))
        for reason in d["reasons"]:
            print("  BLOCK: " + reason)
        print("  inputs_sha256 %s" % d["inputs_sha256"])
    print("\nNothing was placed. Simulation only. Not financial advice.")
    return 0


def cmd_record(a, p):
    cfg = load_config(p)
    utc = now_utc(a)
    td = a.trade_date or S.session_info(utc)["trade_date"]
    (r,) = pick(cfg, a.account)
    with F.FileLock(p["lock"], epoch(utc)):
        st = load_state(p, r)
        new = R.record_pnl(r, st, a.pnl, td, note=a.note, peak_equity=a.peak_equity)
        F.atomic_write_json(state_path(p, r["id"]), new)
    b = R.buffer(r, new)
    print("%s: simulated P&L %s on %s -> balance $%s, liquidation $%s, drawdown left $%s%s"
          % (r["id"], a.pnl, td, new["balance"], b["liquidation_level"], b["drawdown_left"],
             "  BREACHED: " + new["breach_reason"] if new["breached"] else ""))
    return 0


def cmd_close_day(a, p):
    cfg = load_config(p)
    utc = now_utc(a)
    td = a.date or S.session_info(utc)["trade_date"]
    with F.FileLock(p["lock"], epoch(utc)):
        for r in pick(cfg, a.account):
            st = load_state(p, r)
            new = R.close_day(r, st, td)
            F.atomic_write_json(state_path(p, r["id"]), new)
            b = R.buffer(r, new)
            print("%s: day %s closed, balance $%s, high water $%s, liquidation $%s"
                  % (r["id"], td, new["balance"], new["high_water"], b["liquidation_level"]))
    if not a.no_audit:                       # Phase 2A.1: the daily audit runs by itself at the close
        try:
            rep = AU.run(p["config"], datetime.date.fromisoformat(td), epoch(utc))
            print("daily audit %s: %s%s" % (td, rep["result"], " (%s)" % ", ".join(rep["failed"])
                                            if rep["failed"] else ""))
        except Exception as e:  # noqa: BLE001 - the day is closed; the audit failing must be said, not hidden
            INC.safe_record(p["state"], "audit", "audit_crashed", "error", "daily audit could not run: %s" % e,
                            epoch(utc))
            print("daily audit %s: FAIL (it could not run: %s)" % (td, e))
    return 0


def cmd_calendar(a, p):
    """Build the economic calendar from official pages saved to disk (no network here)."""
    if a.action == "verify":
        cal = EC.load(os.path.join(a.root, "calendar.json"))
        if cal is None:
            print("no trader/calendar.json: every new entry is blocked")
            return 1
        rep = EC.verify(cal)
        known = EC.as_known(cal)
        extra = [e for e in known["events"] if e.get("as_originally_scheduled")]
        print("calendar %s" % ("OK" if rep["ok"] else "FAILED"))
        print("  every type covered: %s" % (" .. ".join(rep["full_coverage"]) if rep["full_coverage"] else "NONE"))
        print("  outside that range: new entries blocked")
        print("  %d releases each blocked at their own time (live and backtest views); %d quiet days allowed at "
              "10:00" % (rep["counts"]["events_checked"], rep["counts"].get("quiet_days_checked", 0)))
        print("  backtest view (no look-ahead from revisions): %d originally scheduled dates/times also block:"
              % len(extra))
        for e in extra:
            print("    %s %-18s %s" % (e["date"], e["type"], e["time_et"] or "whole day (time not stated)"))
        for f in rep["failures"]:
            print("  FAIL: " + f)
        return 0 if rep["ok"] else 1
    if a.action == "status":
        cal = EC.load(os.path.join(a.root, "calendar.json"))
        if cal is None:
            print("no trader/calendar.json")
            return 1
        by = {}
        for e in cal.get("events") or []:
            by.setdefault(e["type"], {"verified": 0, "unverified": 0})[e["status"]] += 1
        for t in EC.TYPES:
            cov = [c for c in cal.get("coverage") or [] if t in c["types"]]
            print("%-19s events %s; coverage %s" % (t, by.get(t, {}), ", ".join("%s..%s" % (c["from"], c["to"])
                                                                         for c in cov) or "NONE"))
        for x in cal.get("pending") or []:
            print("pending: " + x)
        return 0
    man = F.read_json(a.manifest)
    base = os.path.dirname(os.path.abspath(a.manifest))
    pages = []
    for row in man["pages"]:
        path = os.path.join(base, row["file"])
        with open(path, "rb") as fh:
            raw = fh.read()
        pages.append(dict(row, text=raw.decode("utf-8", "replace"), sha256=OC.sha256(raw)))
    body = OC.build(pages, start=a.start)
    gen = datetime.datetime.now(datetime.timezone.utc).isoformat()[:19] + "Z"
    doc = OC.calendar_doc(body, gen)
    doc["sources"] = [{"url": x["url"], "role": x["role"], "sha256": x["sha256"], "retrieved_at": x["retrieved_at"]}
                      for x in pages]
    F.atomic_write_json(a.out, doc)
    n = {}
    for e in doc["events"]:
        n[e["type"]] = n.get(e["type"], 0) + 1
    print("written %s: %s events %s; %d coverage blocks; %d schedule changes; %d pending" % (
        a.out, len(doc["events"]), n, len(doc["coverage"]), len(doc["schedule_changes"]), len(doc["pending"])))
    return 0


def cmd_audit(a, p):
    utc = now_utc(a)
    td = datetime.date.fromisoformat(a.date or S.session_info(utc)["trade_date"])
    rep = AU.run(p["config"], td, epoch(utc), write=not a.dry_run, record=not a.dry_run)
    if a.json:
        print(json.dumps(rep, indent=2))
    else:
        print("SIMULATION. Daily audit %s: %s" % (td, rep["result"]))
        for r in rep["checks"]:
            print("  %-4s %-16s %s" % ("info" if r["info"] else ("ok" if r["ok"] else "FAIL"), r["id"], r["detail"]))
        if rep.get("path"):
            print("written: %s" % rep["path"])
    return 0 if rep["result"] == "OK" else 1


def cmd_breaker(a, p):
    br = F.CircuitBreaker(p["breaker"])
    if a.action == "reset":
        AU.breaker_reset(p["config"], a.reason, epoch(now_utc(a)))
    s = br.state()
    print("circuit breaker %s: %d error(s); last: %s" % ("TRIPPED" if s["tripped"] else "not tripped", s["errors"],
                                                         (s.get("last") or {}).get("what")))
    return 0


def cmd_kill(a, p):
    ks = F.KillSwitch(p["kill"])
    t = epoch(now_utc(a))
    if a.action == "on":
        ks.engage(a.reason, t)
    elif a.action == "off":
        ks.release(a.reason, t)
    s = ks.state()
    print("kill switch %s (%s)" % ("ON: no new entries" if s["engaged"] else "off", s["reason"]))
    return 0


def _positions(a, p, ctx, td):
    """Today's ledger orders, plus (with --orders) every order in a budget file
    as if it had filled at its entry."""
    states = ctx["ledger"].states()
    pos = FC.ledger_positions(states, td) + PC.book_positions(ctx, td)
    if getattr(a, "orders", None):
        doc = F.read_json(a.orders)
        orders = doc.get("orders", doc) if isinstance(doc, dict) else doc
        for o in orders or []:
            if not isinstance(o, dict) or o.get("asset") != "future":
                continue
            if F.order_id(FC.ledger_order(o, td)) in states:
                continue        # already counted from the ledger
            inst = PC.resolve_future(o["symbol"], datetime.date.fromisoformat(td))
            plan = o.get("plan") or {}
            rpu = plan.get("risk_per_unit") or {}
            extra = C.dec(rpu.get("total", "0"), "total") - C.dec(rpu.get("stop", "0"), "stop")
            pos.append(PC.position_of(inst, o["account"], o["side"], o["qty"], plan["entry"],
                                      o["stop_loss_stop_price"], extra))
    return pos


def cmd_stress(a, p):
    """Extreme moves against the open and proposed futures, per account and together."""
    ctx = PC.load(p["config"])
    utc = now_utc(a)
    td = a.trade_date or S.session_info(utc)["trade_date"]
    pos = _positions(a, p, ctx, td)
    accounts = {aid: {"rules": ctx["rules"][aid], "state": R.for_trade_date(ctx["states"][aid], td)}
                for aid in ctx["rules"]}
    rep, viol = P.check_limits(pos, ctx["limits"])
    runs = [P.stress(pos, accounts, sc) for sc in P.DEFAULT_SCENARIOS]
    if a.json:
        print(json.dumps({"trade_date": td, "positions": pos, "exposure": rep, "violations": viol,
                          "scenarios": runs, "simulation": True}, indent=2))
        return 1 if any(r["breached"] for r in runs) or viol else 0
    print("SIMULATION stress test, trade date %s: %d position(s) across the accounts." % (td, len(pos)))
    print("  together: risk $%s at the stops (correlated $%s)%s" % (
        rep["combined_risk"], rep["correlated_risk"], ("; LIMITS BROKEN: " + "; ".join(viol)) if viol else ""))
    for r in runs:
        print("  %s" % r["scenario"])
        for aid, x in sorted(r["accounts"].items()):
            print("    %s  P&L $%s  balance $%s  liquidation $%s%s" % (
                aid, x["pnl"], x["balance"], x["liquidation_level"], "  BREACHED" if x["breached"] else ""))
    bad = sorted({aid for r in runs for aid in r["breached"]})
    print("Accounts that would be breached in at least one scenario: %s." % (", ".join(bad) or "none"))
    print("A gap through the stop is what a stop cannot protect against. Simulation only.")
    return 1 if bad or viol else 0


def cmd_ledger(a, p):
    """List the order ledger; --expire N marks orders sent N seconds ago with no
    answer as unknown (a lost connection), which freezes their account."""
    led = F.OrderLedger(p["ledger"])
    utc = now_utc(a)
    if a.expire is not None:
        with F.FileLock(p["lock"], epoch(utc)):
            changed = led.expire_submitted(epoch(utc), a.expire)
        for oid in changed:
            print("%s: no answer within %d s -> unknown. Its account is frozen until reconciled." % (oid, a.expire))
            INC.safe_record(p["state"], "execution", "order_lost", "error",
                            "no answer within %d s; the order is unknown" % a.expire, epoch(utc), {"order_id": oid})
    rows = led.states()
    if not rows:
        print("The order ledger is empty.")
        return 0
    for oid, r in sorted(rows.items()):
        o = r["order"]
        print("%s  %-8s %-6s %s %s %s x%s  stop %s  target %s" % (
            oid, r["state"], r["account"], o.get("trade_date"), o.get("side"), o.get("symbol"), o.get("qty"),
            o.get("stop"), o.get("target")))
    frozen = sorted({r["account"] for r in rows.values() if r["state"] in F.FREEZING})
    if frozen:
        print("FROZEN: %s (orders without a final answer)." % ", ".join(frozen))
    return 1 if frozen else 0


def cmd_positions(a, p):
    """Open simulated positions, unrealized and realized P&L, costs."""
    b, marks = POS.Book(p["positions"]).state()
    summ = POS.summary(b, marks)
    if a.json:
        print(json.dumps({"positions": summ, "marks": marks, "simulation": True}, indent=2))
        return 0
    if not summ:
        print("No simulated positions recorded.")
        return 0
    for aid, s in sorted(summ.items()):
        print("%s: unrealized $%s, open risk $%s, realized (closed) $%s, costs (closed) $%s, %d closed trade(s)"
              % (aid, s["unrealized_usd"], s["open_risk_usd"], s["realized_closed_usd"], s["costs_closed_usd"],
                 s["closed_trades"]))
        for r in s["open"]:
            print("  %s %s %d @ %s  stop %s  mark %s  unrealized %s  realized %s  costs %s" % (
                r["symbol"], "long" if r["side"] == "buy" else "short", r["qty"], r["avg_price"], r["stop"],
                r["mark"], r["unrealized_usd"], r["realized_usd"], r["costs_usd"]))
        if s["unpriced"]:
            print("  NOT PRICED: %s (mark them: prop.py mark SYMBOL --price P)" % ", ".join(s["unpriced"]))
    print("Simulation only.")
    return 0


def cmd_mark(a, p):
    rep = SR.mark(p["config"], a.symbol, a.price, epoch(now_utc(a)))
    for aid, x in sorted(rep["accounts"].items()):
        print("%s: equity $%s, peak $%s, open P&L $%s, liquidation $%s%s" % (
            aid, x["equity"], x["peak_equity"], x["open_pnl"], x["liquidation_level"],
            "  BREACHED" if x["breached"] else ""))
    return 1 if any(x["breached"] for x in rep["accounts"].values()) else 0


def cmd_recover(a, p):
    rep = SR.recover(p["config"], epoch(now_utc(a)))
    print("Recovery: %d fill(s) re-applied to the account states, %d ledger order(s) settled from the journal."
          % (len(rep["reapplied"]), len(rep["ledger_settled"])))
    for aid, ids in sorted(rep["still_frozen"].items()):
        print("  %s still FROZEN by %s: no fill in the journal. Decide with prop.py cancel-lost ORDER_ID "
              "--reason \"...\"" % (aid, ", ".join(ids)))
    return 1 if rep["still_frozen"] else 0


def cmd_cancel_lost(a, p):
    SR.cancel_lost(p["config"], a.order_id, epoch(now_utc(a)), a.reason)
    print("%s cancelled (%s)." % (a.order_id, a.reason))
    return 0


def cmd_review_done(a, p):
    """The user's decision after a review stop (the account lost review_stop_usd)."""
    cfg = load_config(p)
    utc = now_utc(a)
    (r,) = pick(cfg, a.account)
    with F.FileLock(p["lock"], epoch(utc)):
        st = load_state(p, r)
        if not st.get("review_required"):
            raise PropError("%s has no review stop to clear" % r["id"])
        new = R.review_done(r, st, a.reason)
        F.atomic_write_json(state_path(p, r["id"]), new)
    print("%s: review recorded (%s). The review stop now measures from $%s." % (r["id"], a.reason, new["best_balance"]))
    return 0


def _load_bars(a):
    """Bars from tradercore.records/1 files (data.py import-nt) or Databento CSV (--kind/--source)."""
    from tradercore import databento as DB
    bars, provs = [], []
    a._quotes = {}
    for path in a.bars:
        if path.endswith(".json"):
            doc = F.read_json(path)
            if doc.get("schema") != "tradercore.records/1":
                raise PropError("%s is not a tradercore.records/1 file" % path)
            provs.append(doc.get("provenance") or {})
            for k, v in (doc.get("spread_by_minute") or {}).items():
                a._quotes.setdefault(BT._et_date(int(k)), {})[int(k)] = v
            for b in doc["bars"]:
                bars.append(dict(b, ts_event=int(b["ts_event"]),
                                 **{k: C.dec(str(b[k]), k) for k in ("open", "high", "low", "close")}))
        else:
            if not (a.kind and a.source):
                raise PropError("a CSV needs its data label and source: --kind historical --source '...'")
            with open(path, encoding="utf-8") as fh:
                bars.extend(DB.parse_csv(fh.read()))
            provs.append({"kind": a.kind, "source": "%s (%s)" % (a.source, os.path.basename(path))})
    kinds = set(x.get("kind") for x in provs)
    if len(kinds) != 1 or None in kinds:
        raise PropError("every input needs the same data label (historical, recorded or synthetic), got %s"
                        % sorted(str(k) for k in kinds))
    prov = {"kind": kinds.pop(), "source": "; ".join(str(x.get("source")) for x in provs)}
    if any(x.get("format_verified") is False for x in provs):
        prov["format_verified"] = False
    return bars, prov


def cmd_backtest(a, p):
    """ORB v1 (or a spec file) over historical one-minute bars: development days,
    walk-forward folds, the final holdout (once), the variant registry, a
    sensitivity grid, and the profile backtest + Monte Carlo on its trades."""
    spec = STG.load(a.spec)
    bars, prov = _load_bars(a)
    if prov["kind"] == "synthetic" and not a.allow_synthetic:
        raise PropError("synthetic bars only test the software: add --allow-synthetic (never evidence)")
    bars, roll = BT.front_only(bars, a.root_symbol)
    cal = EC.load(os.path.join(a.root, "calendar.json"))
    if cal is None:
        raise PropError("no economic calendar (trader/calendar.json) covering the backtest dates: every day "
                        "would be blocked; fill it from the official schedules first")
    cal = EC.as_known(cal)                 # no look-ahead from later revisions of the calendar
    exploratory = a.policy == "cost_model"
    if exploratory and a.holdout and prov["kind"] != "synthetic":       # synthetic: a software test only
        raise PropError("the final holdout is never run with policy cost_model: the spread must be checked "
                        "from bid/ask quotes (cost_model is for exploratory backtests only)")
    dsha = BT.data_hash(bars)
    days = sorted(BT.by_day(bars))
    dev, hold = BT.split(days, a.holdout_fraction)
    reg = BT.Registry(os.path.join(p["state"], "variants.jsonl"))
    costs = _costs(a, p)
    seg_days = hold if a.holdout else dev
    if a.holdout:
        used = reg.holdout_uses(dsha)
        if used and not a.reuse_holdout:
            raise PropError("the final holdout of this data was already used (%s, %s): it is no longer independent. "
                            "--reuse-holdout runs it anyway, labelled NOT INDEPENDENT" % (used[0]["at"],
                                                                                         used[0]["version"]))
    quotes = a._quotes or None                 # spread per minute, when the bars came with bid/ask quotes
    res = BT.run(spec, a.root_symbol, bars, cal, quotes, a.policy, seg_days)
    m = BT.metrics(res["trades"], costs)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()[:19] + "Z"
    seg = "holdout" if a.holdout else "development"
    reg.record(spec, dsha, seg, m, now, "%s..%s" % (seg_days[0], seg_days[-1]), policy=a.policy)
    out = {"simulation": True, "evidence": prov["kind"] != "synthetic", "strategy": res["strategy"],
           "policy": a.policy, "calendar_view": cal["view"],
           "cost_sensitivity": BT.cost_sensitivity(res["trades"], costs, [a.root_symbol]),
           "spec_sha256": res["spec_sha256"], "data_sha256": dsha, "segment": seg,
           "days": len(seg_days), "development_days": len(dev), "holdout_days": len(hold),
           "metrics": m, "no_trade": res["no_trade"], "overfitting": BT.overfit_report(reg, dsha, m),
           "front_contract": roll}
    if a.holdout and reg.holdout_uses(dsha)[:-1]:
        out["holdout_note"] = "NOT INDEPENDENT: this holdout was looked at before"
    if not a.holdout:
        try:
            out["walk_forward"] = BT.fold_report(res, BT.walk_forward(dev, a.folds), costs)
        except BT.BacktestError as e:
            out["walk_forward"] = {"status": "not run", "why": str(e)}
    if a.vary:
        grid = {}
        for item in a.vary:
            k, vals = item.split("=", 1)
            grid[k] = [_value(v) for v in vals.split(",")]
        sens = BT.sensitivity(spec, a.root_symbol, bars, grid, cal, costs, quotes, a.policy, dev)
        for var, vm in sens.pop("variants"):
            reg.record(var, dsha, "development", vm, now, "%s..%s" % (dev[0], dev[-1]), policy=a.policy)
        out["sensitivity"] = sens
        out["overfitting"] = BT.overfit_report(reg, dsha, m)
    doc = BT.trades_doc(res, prov)
    if exploratory:
        doc["estimate"] = True                 # follows the trades into compare / profilesim
        doc["exploratory"] = EXPLORATORY_LABEL
    if a.out:
        F.atomic_write_json(a.out, doc)
    if a.profile:
        profiles = dict((os.path.splitext(os.path.basename(x))[0], F.read_json(x)) for x in a.profile)
        try:
            out["profiles"] = PS.compare(doc, profiles, paths=a.paths, seed=a.seed,
                                         allow_synthetic=prov["kind"] == "synthetic")
        except PS.CompareError as e:
            raise PropError("profiles not compared: %s" % e)
    if not out["evidence"]:
        out["label"] = "SYNTHETIC: software test only, NOT evidence of any result"
    if exploratory:
        out["exploratory"] = EXPLORATORY_LABEL
    if a.json:
        print(json.dumps(out, indent=2, default=str))
        return 0
    print("SIMULATION. %s on %s days (%s), %s" % (out["strategy"], out["days"], seg, prov["source"]))
    if not out["evidence"]:
        print(out["label"])
    if exploratory:
        print(out["exploratory"])
    print("  trades %d, mean net R %s, win rate %s, Sharpe per trade %s" % (
        m["trades"], m["mean_r"], m["win_rate"], m["sharpe_per_trade"]))
    cs = out["cost_sensitivity"]
    print("  costs (%s):" % cs["label"])
    for r in cs["scenarios"]:
        c = r["costs_per_contract"][a.root_symbol]
        print("    %-42s round turn $%s/contract, mean net R %s" % (r["scenario"], c["round_turn_usd"],
                                                                    r["metrics"]["mean_r"]))
    if cs["breakeven_extra_ticks_per_side"]:
        print("    the edge is gone with %d extra ticks a side" % cs["breakeven_extra_ticks_per_side"])
    if cs["fragile"]:
        print("  COST-FRAGILE: " + cs["fragile_means"])
    o = out["overfitting"]
    print("  variants tried on this data: %d; deflated Sharpe probability %s" % (
        o["variants_tried_on_this_data"], o["deflated_sharpe_probability"]))
    if o.get("warning"):
        print("  WARNING: " + o["warning"])
    wf = out.get("walk_forward") or {}
    if wf.get("folds"):
        print("  walk-forward: %d of %d folds with trades were positive" % (wf["positive_folds"],
                                                                         wf["folds_with_trades"]))
    if out.get("sensitivity", {}).get("fragile"):
        print("  FRAGILE: a small parameter change flips or halves the result")
    if out.get("holdout_note"):
        print("  " + out["holdout_note"])
    return 0


EXPLORATORY_LABEL = ("EXPLORATORY ESTIMATE: policy cost_model, the spread was NOT checked (no bid/ask quotes); the "
                     "cost model's estimated spread was charged instead. These are estimates, not a final result.")


def _value(text):
    """A --vary value: a whole number or true/false as JSON, anything else (10:30) as text."""
    try:
        v = json.loads(text)
        return v if isinstance(v, (int, bool)) else text
    except ValueError:
        return text


def _costs(a, p):
    """The cost model of the active accounts file (the same costs profilesim charges)."""
    path = a.costs_from or p["config"]
    if not os.path.exists(path):
        raise PropError("no accounts file for the cost model (%s): run init or give --costs-from" % path)
    doc = F.read_json(path)
    return (doc.get("accounts") or [{}])[0].get("costs") or {}


def cmd_compare(a, p):
    """Backtest and Monte Carlo of two or more profiles on the same historical trades."""
    doc = F.read_json(a.trades)
    profiles = {}
    for path in a.profile:
        profiles[os.path.splitext(os.path.basename(path))[0]] = F.read_json(path)
    payout = fee = None
    if a.firm:
        try:
            firm = FI.validate(F.read_json(a.firm))
        except FI.FirmError as e:
            raise PropError("firm profile refused: %s" % e)
        payout, fee = FI.payout_rules(firm), FI.replacement_fee(firm)
    try:
        rep = PS.compare(doc, profiles, paths=a.paths, seed=a.seed, horizon_days=a.horizon_days, payout=payout,
                         replacement_fee_usd=fee, oos_fraction=a.oos_fraction)
    except PS.CompareError as e:
        raise PropError("not compared: %s" % e)
    if doc.get("estimate"):
        rep = dict(rep, estimate=True, exploratory=doc.get("exploratory") or EXPLORATORY_LABEL)
    if a.json:
        print(json.dumps(rep, indent=2))
        return 0 if rep["status"] == "ok" else 1
    if rep["status"] != "ok":
        print("NOT COMPARED: insufficient data (%s). No statistics are shown from too few trades." % rep["note"])
        return 1
    print("SIMULATION. Trades from: %s" % (rep["provenance"] or {}).get("source"))
    if doc.get("estimate"):
        print(doc.get("exploratory") or EXPLORATORY_LABEL)
    for name, x in sorted(rep["profiles"].items()):
        b, m = x["backtest"], x["monte_carlo"]
        print("\n%s" % name)
        print("  backtest   net $%s (gross $%s, costs $%s), max drawdown $%s, worst streak %d, %d of %d trades taken"
              % (b["net_usd"], b["gross_usd"], b["costs_usd"], b["max_drawdown_usd"], b["worst_losing_streak"],
                 b["trades_taken"], b["trades_seen"]))
        print("  monte carlo %d paths x %d days: net p5 $%s / p50 $%s / p95 $%s; max drawdown p95 $%s; "
              "streak p95 %s" % (m["paths"], m["horizon_days"], m["net_usd"]["p5"], m["net_usd"]["p50"],
                                 m["net_usd"]["p95"], m["max_drawdown_usd"]["p95"], m["worst_losing_streak"]["p95"]))
        print("  account lost in %s %% of paths (risk of ruin), review stop in %s %%, net negative in %s %%"
              % (m["pct_paths_account_lost"], m["pct_paths_review_stop"], m["pct_paths_net_negative"]))
        st, o = b["stats"], x["out_of_sample"]
        print("  per trade  expectancy $%s, profit factor %s, win rate %s %%, Sharpe %s, Sortino %s"
              % (st["expectancy_usd"], st["profit_factor"], st["win_rate_pct"], st["sharpe_annual"],
                 st["sortino_annual"]))
        print("  out of sample (from %s, %d days): expectancy $%s vs $%s in sample%s"
              % (o["first_out_of_sample_day"], o["out_of_sample_days"], o["expectancy_out_usd"],
                 o["expectancy_in_usd"], "  NEGATIVE OUT OF SAMPLE" if o["out_of_sample_negative"] else ""))
        print("  payout possible in %s; replacement cost %s"
              % ("%s %% of paths" % m["pct_paths_payout_possible"] if m["pct_paths_payout_possible"] is not None
                 else m["payout_note"],
                 "$%s expected" % m["replacement_cost_usd"]["expected_over_horizon"] if m["replacement_cost_usd"]
                 else m["replacement_note"]))
    print("\nPast trades resampled are not a forecast. Simulation only.")
    return 0


def cmd_firms(a, p):
    """Firm profiles: pending fields and the ranking on verified values only."""
    try:
        docs = FI.load_dir(a.dir)
    except FI.FirmError as e:
        raise PropError("firm profile refused: %s" % e)
    rep = FI.rank(docs)
    rep["pending"] = dict((d["plan"], len(FI.pending(d))) for d in docs)
    if a.json:
        print(json.dumps(rep, indent=2))
        return 0
    print("Funded-account firms (simulation: nothing is bought or connected). Criteria: %s." % rep["criteria"])
    for d in docs:
        n = len(FI.pending(d))
        print("  %-22s %s, %d of %d fields pending" % (d["plan"], d["status"], n, len(FI.FIELD_NAMES)))
    if rep["ranked"]:
        print("Ranking:")
        for i, r in enumerate(rep["ranked"], 1):
            print("  %d. %s: $%s to start 3 accounts + $%s a month, %d restrictions"
                  % (i, r["plan"], r["to_start_usd"], r["monthly_usd"], r["restrictions"]))
    for x in rep["excluded"]:
        print("  excluded %s: %s" % (x["plan"], "; ".join(x["why"])))
    if not rep["ranked"]:
        print("No ranking: no plan has its conditions verified. Fill the fields from each firm's own pages.")
    return 0


def cmd_incidents(a, p):
    """The incident log: open errors and critical faults; --resolve SEQ --reason."""
    log = INC.IncidentLog(p["incidents"], p["breaker"])
    utc = now_utc(a)
    if a.resolve is not None:
        if not (a.reason or "").strip():
            raise PropError("say why the incident is resolved (--reason)")
        with F.FileLock(p["lock"], epoch(utc)):
            log.resolve(a.resolve, a.reason, epoch(utc))
        print("incident %d resolved: %s" % (a.resolve, a.reason))
    rows = log.rows()
    opened = log.open()
    br = F.CircuitBreaker(p["breaker"]).state()
    if a.json:
        print(json.dumps({"incidents": rows, "open": opened, "breaker": br}, indent=2))
        return 1 if opened else 0
    print("circuit breaker: %s (%s errors)%s" % ("TRIPPED: new entries blocked, exits allowed" if br["tripped"]
                                                 else "ok", br["errors"],
                                                 "; last: %s" % br["last"]["what"] if br.get("last") else ""))
    done = log.resolved()
    for r in rows[-a.last:]:
        if r["type"] == "incident":
            at = (datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=r["at"])).strftime("%Y-%m-%d %H:%M UTC")
            print("  #%d %s %-8s %s/%s: %s%s" % (r["seq"], at, r["severity"], r["component"], r["code"],
                                                 r["message"], "  (resolved)" if r["seq"] in done else ""))
    print("%d open error/critical incident(s)." % len(opened))
    return 1 if opened else 0


def build():
    ap = argparse.ArgumentParser(description="Simulated funded accounts, sized on drawdown (simulation only).")
    ap.add_argument("--root", default="trader", help="state folder (default trader)")
    ap.add_argument("--now", help='pin the clock, New York time: "2026-12-08 10:00"')
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("init")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("status")
    p.add_argument("--account", default="all")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("size")
    p.add_argument("symbol")
    p.add_argument("--side", required=True)
    p.add_argument("--entry", required=True)
    p.add_argument("--stop", required=True)
    p.add_argument("--account", default="all")
    p.add_argument("--plan-ahead", action="store_true")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("record")
    p.add_argument("--account", required=True)
    p.add_argument("--pnl", required=True)
    p.add_argument("--trade-date")
    p.add_argument("--peak-equity")
    p.add_argument("--note")
    p = sub.add_parser("close-day")
    p.add_argument("--account", default="all")
    p.add_argument("--date")
    p.add_argument("--no-audit", action="store_true", help="skip the automatic daily audit")
    p = sub.add_parser("audit", help="the daily audit: OK or FAIL (written to trader/state/audits/)")
    p.add_argument("--date")
    p.add_argument("--dry-run", action="store_true", help="check only: write no report, log no incident")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("calendar", help="build the economic calendar from saved official pages; status")
    p.add_argument("action", choices=["build", "status", "verify"])
    p.add_argument("--manifest", help="JSON list of saved pages: file, url, role, retrieved_at")
    p.add_argument("--start", default="2022-01-01")
    p.add_argument("--out", help="calendar file to write (e.g. trader/calendar.json)")
    p = sub.add_parser("breaker", help="the circuit breaker; reset only after the checks pass")
    p.add_argument("action", choices=["status", "reset"])
    p.add_argument("--reason", default="")
    p = sub.add_parser("stress", help="extreme moves and gaps against today's futures orders")
    p.add_argument("--orders", help="also count every futures order in this budget file as filled")
    p.add_argument("--trade-date")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("ledger", help="the order ledger; --expire N marks lost orders unknown")
    p.add_argument("--expire", type=int, metavar="SECONDS")
    p = sub.add_parser("positions", help="open simulated positions and their P&L")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("mark", help="mark a contract's price: open P&L, peak equity, intraday trailing")
    p.add_argument("symbol")
    p.add_argument("--price", required=True)
    p = sub.add_parser("recover", help="after a crash or disconnection: rebuild the accounts from the journal")
    p = sub.add_parser("cancel-lost", help="cancel a frozen order that never filled")
    p.add_argument("order_id")
    p.add_argument("--reason", required=True)
    p = sub.add_parser("compare", help="backtest + Monte Carlo of risk profiles on the same historical trades")
    p.add_argument("--trades", required=True, help="a tradercore.trades/1 file from verifiable historical data")
    p.add_argument("--profile", action="append", required=True, help="an accounts file; give two or more")
    p.add_argument("--paths", type=int, default=PS.PATHS)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--horizon-days", type=int)
    p.add_argument("--firm", help="a firm profile (profiles/firms/*.firm.json) for payouts and replacement cost")
    p.add_argument("--oos-fraction", default=PS.OOS_FRACTION, help="last share of days kept out of sample")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("backtest", help="ORB v1 or v2 over historical one-minute bars (development, walk-forward, "
                                        "holdout)")
    p.add_argument("--bars", action="append", required=True, help="records/1 JSON (data.py import-nt) or CSV")
    p.add_argument("--root-symbol", dest="root_symbol", required=True, choices=["MNQ", "MES", "NQ", "ES"])
    p.add_argument("--spec", default="orb-v1", help="a strategy spec name or file: orb-v1 (default) or orb-v2")
    p.add_argument("--kind", choices=["historical", "recorded", "synthetic"], help="data label of CSV inputs")
    p.add_argument("--source", help="where CSV inputs come from")
    p.add_argument("--policy", default="block", choices=["block", "cost_model"],
                   help="signals without bid/ask quotes: block (default) or cost_model (EXPLORATORY only: "
                        "the estimated spread is charged; never with --holdout)")
    p.add_argument("--holdout-fraction", default=BT.HOLDOUT_FRACTION)
    p.add_argument("--folds", type=int, default=BT.FOLDS)
    p.add_argument("--holdout", action="store_true", help="run the FINAL holdout (once per data set)")
    p.add_argument("--reuse-holdout", action="store_true")
    p.add_argument("--vary", action="append", help="sensitivity: param=v1,v2 (e.g. entry.window_to_et=10:30,11:30)")
    p.add_argument("--costs-from", help="accounts file whose cost model is used (default trader/accounts.json)")
    p.add_argument("--profile", action="append", help="also run these accounts files: backtest + Monte Carlo")
    p.add_argument("--paths", type=int, default=PS.PATHS)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--out", help="write the trades (tradercore.trades/1)")
    p.add_argument("--allow-synthetic", action="store_true")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("firms", help="funded-account firm profiles: what is pending, and the ranking")
    p.add_argument("--dir", default=os.path.join(HERE, "profiles", "firms"))
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("review-done", help="after a review stop: the user reviewed the account")
    p.add_argument("--account", required=True)
    p.add_argument("--reason", required=True)
    p = sub.add_parser("incidents", help="the incident log and the circuit breaker")
    p.add_argument("--resolve", type=int, help="mark incident SEQ resolved")
    p.add_argument("--reason")
    p.add_argument("--last", type=int, default=20)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("kill")
    p.add_argument("action", choices=["on", "off", "status"])
    p.add_argument("--reason", default="")
    return ap


def main(argv=None):
    ap = build()
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 2
    p = paths(a.root)
    fn = {"init": cmd_init, "status": cmd_status, "size": cmd_size, "record": cmd_record,
          "close-day": cmd_close_day, "kill": cmd_kill, "stress": cmd_stress, "ledger": cmd_ledger,
          "positions": cmd_positions, "mark": cmd_mark, "recover": cmd_recover, "cancel-lost": cmd_cancel_lost, "review-done": cmd_review_done, "compare": cmd_compare, "firms": cmd_firms, "incidents": cmd_incidents,
          "backtest": cmd_backtest, "audit": cmd_audit, "breaker": cmd_breaker,
          "calendar": cmd_calendar}[a.cmd]
    try:
        return fn(a, p)
    except (PropError, R.RiskError, C.ContractError, S.SessionError, F.SafetyError, PC.PropContextError,
            FC.FutCheckError, KeyError, ValueError, BT.BacktestError, STG.StrategyError, EC.CalendarError, OC.OfficialPageError) as exc:
        print("prop.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
