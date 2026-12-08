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
from tradercore import risk as R       # noqa: E402
from tradercore import safety as F     # noqa: E402
from tradercore import session as S    # noqa: E402

EXAMPLE = os.path.join(HERE, "accounts.example.json")


class PropError(Exception):
    pass


def paths(root):
    st = os.path.join(root, "state")
    return {"config": os.path.join(root, "accounts.json"), "state_dir": os.path.join(st, "prop"),
            "lock": os.path.join(st, "prop.lock"), "kill": os.path.join(st, "killswitch.json"),
            "breaker": os.path.join(st, "breaker.json"), "ledger": os.path.join(st, "orders.ledger.jsonl")}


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
        out.append("circuit breaker tripped after repeated errors: reset it by hand after checking")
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
          "close-day": cmd_close_day, "kill": cmd_kill}[a.cmd]
    try:
        return fn(a, p)
    except (PropError, R.RiskError, C.ContractError, S.SessionError, F.SafetyError, ValueError) as exc:
        print("prop.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
