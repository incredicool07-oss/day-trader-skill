#!/usr/bin/env python3
"""Futures contract facts for trader-contracts. Standard library only.

    python3 contracts.py spec                       # MNQ and MES first, then ES and NQ
    python3 contracts.py spec MNQ --json
    python3 contracts.py front MES --date 2026-12-08  # the contract to trade that day
    python3 contracts.py session --now "2026-12-08 10:00"
    python3 contracts.py risk MNQ --side buy --entry 21000.25 --stop 20980.25 --qty 2

Exact decimal arithmetic. Prices must be on the tick grid (0.25 for all four).
Nothing here places, sends or simulates an order.
"""

import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "trader-core"))

from tradercore import contracts as C  # noqa: E402
from tradercore import session as S    # noqa: E402
from tradercore import verification as V  # noqa: E402


def now_utc(text):
    if text:
        return S.parse_eastern(text)
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def cmd_spec(a):
    roots = [a.symbol.upper()] if a.symbol else list(C.PRIORITY) + [r for r in sorted(C.SPECS) if r not in C.PRIORITY]
    specs = [C.get_spec(r) for r in roots]
    if a.json:
        print(json.dumps([s.as_dict() for s in specs], indent=2))
        return 0
    for s in specs:
        extra = " (micro: 1/%d of %s)" % (s.micro_ratio, s.micro_of) if s.micro_of else ""
        star = "  priority" if s.priority else ""
        print("%-4s %-26s tick %s = $%s   1 point = $%s   months %s%s%s"
              % (s.root, s.name, s.tick_size, s.tick_value, s.point_value, s.months, extra, star))
    print("PENDING verification against CME's official pages (contracts.py verify).")
    return 0


def cmd_verify(a):
    """What is checked against official documents and what is not."""
    if a.json:
        print(json.dumps({"facts": V.FACTS, "pending": V.pending()}, indent=2))
    else:
        for row in V.report():
            print(row)
        print("%d fact(s) pending. Nothing here was verified from memory." % len(V.pending()))
        rows = V.compare_reference(C.SPECS)
        bad = [r for r in rows if not r["match"]]
        print("Cross-check against the reference values given on %s (%s): %d of %d match%s."
              % (V.USER_REFERENCE["date"], V.USER_REFERENCE["source"], len(rows) - len(bad), len(rows),
                 "" if not bad else "; DIFFERENT: " + ", ".join("%s %s system %s vs %s" % (
                     r["root"], r["field"], r["system"], r["reference"]) for r in bad)))
        print("A match is not a verification: the specs stay PENDING until CME's own pages are read.")
    return 1 if V.pending() else 0


def cmd_front(a):
    day = datetime.date.fromisoformat(a.date) if a.date else S.to_eastern(datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)).date()
    c = C.front_contract(a.symbol, day)
    if a.json:
        out = c.as_dict()
        out["on"] = day.isoformat()
        print(json.dumps(out, indent=2))
        return 0
    print("%s on %s: trade %s (expires %s; the next contract takes over on %s)"
          % (a.symbol.upper(), day, c.code, c.expiry, c.roll_date))
    return 0


def cmd_session(a):
    info = S.session_info(now_utc(a.now), allow_unverified_holidays=a.allow_unverified_holidays)
    if a.json:
        print(json.dumps(info, indent=2))
        return 0
    state = "OPEN" if info["open"] else "CLOSED"
    trade = "tradable" if info["tradable"] else "NOT tradable"
    print("%s %s New York: CME equity futures %s (%s), %s. Trade date %s. %s"
          % (info["weekday"], info["et"], state, info["segment"], trade, info["trade_date"], info["reason"]))
    return 0


def cmd_risk(a):
    spec = C.get_spec(a.symbol)
    ticks, per = C.stop_risk(spec, a.side, a.entry, a.stop)
    qty = int(a.qty)
    out = {"symbol": a.symbol.upper(), "side": C.side_of(a.side), "entry": a.entry, "stop": a.stop,
           "ticks": ticks, "tick_value": str(spec.tick_value), "risk_per_contract": str(per),
           "qty": qty, "risk_total": str(per * qty),
           "note": "before commissions and slippage; trader-prop adds both"}
    if a.json:
        print(json.dumps(out, indent=2))
        return 0
    print("%s %s %d @ %s, stop %s: %d ticks x $%s = $%s a contract, $%s for %d (before costs)"
          % (out["side"], out["symbol"], qty, a.entry, a.stop, ticks, spec.tick_value, per, per * qty, qty))
    return 0


def build():
    ap = argparse.ArgumentParser(description="Futures contract facts (simulation only).")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("spec", help="contract specs")
    p.add_argument("symbol", nargs="?")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("front", help="the front contract on a date")
    p.add_argument("symbol")
    p.add_argument("--date", help="YYYY-MM-DD (default: today in New York)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("session", help="is CME open, and is it tradable")
    p.add_argument("--now", help='New York time, e.g. "2026-12-08 10:00"')
    p.add_argument("--allow-unverified-holidays", action="store_true")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("verify", help="which facts are checked against CME and which are pending")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("risk", help="ticks and dollars from entry to stop")
    p.add_argument("symbol")
    p.add_argument("--side", required=True)
    p.add_argument("--entry", required=True)
    p.add_argument("--stop", required=True)
    p.add_argument("--qty", default="1")
    p.add_argument("--json", action="store_true")
    return ap


def main(argv=None):
    ap = build()
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 2
    try:
        return {"spec": cmd_spec, "front": cmd_front, "session": cmd_session, "risk": cmd_risk,
                "verify": cmd_verify}[a.cmd](a)
    except (C.ContractError, S.SessionError, ValueError) as exc:
        print("contracts.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
