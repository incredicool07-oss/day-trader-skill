"""Objective criteria to trade or not to trade.

evaluate() takes every fact as an argument (no clock, no files) and checks a
fixed list of criteria. The decision is GO only when EVERY criterion passes;
anything missing counts as a failure. The report lists each criterion with
its detail and an inputs hash, so the same facts always give the same answer
and anyone can check it.

Modes:
  replay      practice on recorded (historical) data: freshness is not checked
  paper-live  paper trading on a live feed: data must be delayed or realtime
              and fresh

Synthetic data is NO-GO in every mode: it tests the software, nothing else.
"""

from . import contracts as C
from .safety import sha256_of

MODES = ("replay", "paper-live")
CRITERIA = ("session", "entry_window", "data_valid", "data_provenance", "data_fresh", "plan",
            "reward_risk", "size", "account_guards", "trades_today", "portfolio", "duplicate")


def evaluate(mode, session=None, entry_window=None, data_report=None, data_kind=None,
             data_age_seconds=None, max_data_age_seconds=120, plan=None, min_reward_risk_net="1",
             sizing=None, guards=None, trades_today=None, max_trades_per_day=None,
             portfolio_violations=None, duplicate=None):
    if mode not in MODES:
        raise ValueError("mode must be replay or paper-live")
    rows = []

    def add(cid, ok, detail):
        rows.append({"id": cid, "ok": bool(ok), "detail": detail})

    if session is None:
        add("session", False, "no session information")
    else:
        add("session", session.get("tradable"), "%s: %s" % (session.get("segment"), session.get("reason")))
    if entry_window is None:
        add("entry_window", False, "no entry window given")
    else:
        add("entry_window", entry_window[0], entry_window[1] or "inside the entry window")
    if data_report is None:
        add("data_valid", False, "data was not checked")
    else:
        add("data_valid", data_report.get("ok"), "; ".join(data_report.get("errors", [])[:3]) or
            "%d bars, no errors" % data_report.get("stats", {}).get("bars", 0))
    allowed = ("historical", "delayed", "realtime") if mode == "replay" else ("delayed", "realtime")
    add("data_provenance", data_kind in allowed,
        "data is %s; %s needs %s" % (data_kind or "unlabelled", mode, " or ".join(allowed)))
    if mode == "replay":
        add("data_fresh", True, "not checked in replay mode")
    elif data_age_seconds is None:
        add("data_fresh", False, "data age unknown")
    else:
        add("data_fresh", 0 <= int(data_age_seconds) <= int(max_data_age_seconds),
            "newest data is %s s old (limit %s s)" % (data_age_seconds, max_data_age_seconds))
    if not plan:
        add("plan", False, "no stop/target plan")
        add("reward_risk", False, "no plan")
    else:
        add("plan", bool(plan.get("stop")) and bool(plan.get("target")),
            "%s entry %s, stop %s, target %s" % (plan.get("side"), plan.get("entry"), plan.get("stop"), plan.get("target")))
        rr = plan.get("reward_risk_net")
        ok = rr is not None and C.dec(rr, "reward_risk_net") >= C.dec(min_reward_risk_net, "min_reward_risk_net")
        add("reward_risk", ok, "net reward:risk %s, minimum %s" % (rr, min_reward_risk_net))
    if sizing is None:
        add("size", False, "not sized")
    else:
        add("size", sizing.get("verdict") == "OK" and int(sizing.get("qty", 0)) >= 1,
            "; ".join(sizing.get("reasons", [])) or
            "%s %s, bound by %s" % (sizing.get("qty"), sizing.get("unit", "units"), sizing.get("bound_by")))
    add("account_guards", not guards, "; ".join(guards or []) or "no kill switch, breaker or frozen orders")
    if trades_today is None or max_trades_per_day is None:
        add("trades_today", False, "trade count unknown")
    else:
        add("trades_today", int(trades_today) < int(max_trades_per_day),
            "%s of %s trades today" % (trades_today, max_trades_per_day))
    if portfolio_violations is None:
        add("portfolio", False, "exposure across the accounts was not checked")
    else:
        add("portfolio", not portfolio_violations, "; ".join(portfolio_violations) or "inside every limit")
    if duplicate is None:
        add("duplicate", False, "duplicate check not done")
    else:
        add("duplicate", not duplicate, "the same order already exists" if duplicate else "new order")

    inputs = {"mode": mode, "session": session, "entry_window": list(entry_window) if entry_window else None,
              "data_report": data_report, "data_kind": data_kind, "data_age_seconds": data_age_seconds,
              "max_data_age_seconds": max_data_age_seconds, "plan": plan,
              "min_reward_risk_net": str(min_reward_risk_net), "sizing_qty": (sizing or {}).get("qty"),
              "guards": guards, "trades_today": trades_today, "max_trades_per_day": max_trades_per_day,
              "portfolio_violations": portfolio_violations, "duplicate": duplicate}
    failed = [r["id"] for r in rows if not r["ok"]]
    return {"decision": "GO" if not failed else "NO-GO", "failed": failed, "criteria": rows,
            "mode": mode, "inputs_sha256": sha256_of(inputs)}


def render(report):
    lines = ["%s (%s mode)" % (report["decision"], report["mode"])]
    for r in report["criteria"]:
        lines.append("  [%s] %-16s %s" % ("x" if r["ok"] else " ", r["id"], r["detail"]))
    lines.append("  inputs_sha256 %s" % report["inputs_sha256"])
    return "\n".join(lines)

