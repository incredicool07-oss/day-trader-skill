"""Phase 2A.1: the daily audit. OK or FAIL, written to trader/state/audits/.

run(accounts_path, trade_date, now_epoch) checks, without changing anything:

  live_mode_off      LIVE_TRADING_ENABLED is False and the config says simulation
  profile_b          the active accounts carry profile B's limits: $75 a trade,
                     $150 a day, $150 a week, 2 entries a day, review $400, the
                     joint $450, MNQ 3 / MES 2 / NQ 0 / ES 0 contracts
  ledger_chain       the order ledger's hash chain is intact
  journal_chain      the positions journal's hash chain is intact
  incident_chain     the incident log's hash chain is intact
  frozen_orders      no order waits for an answer (submitted / unknown)
  reconciliation     replaying the journal changes no account (dry run)
  open_positions     no simulated position is open at the day's close
  account_limits     per account: not breached, no review stop pending,
                     day loss within the daily limit, week loss within the
                     weekly limit, entries within max_trades_per_day
  guards             kill switch off and circuit breaker not tripped
  open_incidents     no error or critical incident left unresolved
  calendar           the economic calendar covers the next trade date
  quarantine         (information only) how many data files are quarantined

FAIL never fixes anything: it says what needs a person. The report is
hash-stamped; a FAIL is also recorded in the incident log (a warning, so the
audit itself never trips the breaker; a broken hash chain is critical).

breaker_reset() resets a tripped circuit breaker only when the integrity
checks pass and every error / critical incident has been resolved with a
written reason: a reset can never hide an open problem.
"""

import datetime
import os

from . import contracts as C
from . import econcal as EC
from . import futcheck as FC
from . import incidents as INC
from . import positions as POS
from . import propctx as PC
from . import risk as R
from . import safety as F

SCHEMA = "tradercore.audit/1"
PROFILE_B = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                         "trader-prop", "profiles", "risk-0.3pct-sim.accounts.json")
LIMIT_KEYS = ("daily_loss_limit", "weekly_loss_limit", "review_stop_usd", "max_trades_per_day", "max_contracts",
              "max_contracts_per_trade", "starting_balance")
REQUIRED = {"max_risk_usd_per_trade": "75", "daily_loss_limit": "150", "weekly_loss_limit": "150",
            "max_trades_per_day": 2, "max_joint_day_loss_usd": "450"}
INTEGRITY = ("live_mode_off", "ledger_chain", "journal_chain", "incident_chain", "frozen_orders", "reconciliation")


def _strip(x):
    if isinstance(x, dict):
        return {k: _strip(v) for k, v in x.items() if not str(k).startswith("_")}
    return x


def _next_trade_date(d):
    n = d + datetime.timedelta(days=1)
    while n.weekday() >= 5:
        n += datetime.timedelta(days=1)
    return n


class _Out(object):
    def __init__(self):
        self.rows = []

    def add(self, cid, ok, detail, info=False):
        self.rows.append({"id": cid, "ok": bool(ok), "detail": detail, "info": bool(info)})


def _profile_b(cfg, ref):
    bad = []
    want = {a["id"]: a for a in ref["accounts"]}
    have = {a["id"]: a for a in cfg.get("accounts", [])}
    if sorted(have) != sorted(want):
        bad.append("accounts %s, profile B has %s" % (sorted(have), sorted(want)))
    for aid in sorted(set(have) & set(want)):
        a, b = have[aid], want[aid]
        for k in LIMIT_KEYS:
            if _strip(a.get(k)) != _strip(b.get(k)):
                bad.append("%s %s is %s, profile B %s" % (aid, k, _strip(a.get(k)), _strip(b.get(k))))
        if _strip(a.get("risk_policy")) != _strip(b.get("risk_policy")):
            bad.append("%s risk_policy differs from profile B" % aid)
        for k, v in REQUIRED.items():
            got = (a.get("risk_policy") or {}).get(k) if k == "max_risk_usd_per_trade" else a.get(k)
            if k != "max_joint_day_loss_usd" and str(got) != str(v):
                bad.append("%s %s is %s, must be %s" % (aid, k, got, v))
    jl = (cfg.get("portfolio_limits") or {}).get("max_joint_day_loss_usd")
    if str(jl) != REQUIRED["max_joint_day_loss_usd"] or _strip(cfg.get("portfolio_limits")) != \
            _strip(ref.get("portfolio_limits")):
        bad.append("portfolio limits differ from profile B (joint day loss %s)" % jl)
    return bad


def checks(accounts_path, trade_date, now_epoch):
    out = _Out()
    p = PC.paths(accounts_path)
    cfg = F.read_json(accounts_path)
    out.add("live_mode_off", F.LIVE_TRADING_ENABLED is False and cfg.get("mode") == "simulation",
            "LIVE_TRADING_ENABLED=%s, mode %s" % (F.LIVE_TRADING_ENABLED, cfg.get("mode")))
    bad = _profile_b(cfg, F.read_json(PROFILE_B))
    out.add("profile_b", not bad, "; ".join(bad) or "profile B: $75 / $150 / $150 / 2 entries, joint $450")
    ledger = F.OrderLedger(p["ledger"])
    try:
        states = ledger.states()
        out.add("ledger_chain", True, "%d orders" % len(states))
    except F.StateError as e:
        states = None
        out.add("ledger_chain", False, str(e))
    try:
        events = POS.Journal(p["positions"]).events()
        out.add("journal_chain", True, "%d events" % len(events))
    except F.StateError as e:
        events = None
        out.add("journal_chain", False, str(e))
    log = INC.IncidentLog.for_state(p["state"])
    try:
        open_inc = log.open()
        out.add("incident_chain", True, "%d incidents" % len(log.rows()))
    except F.StateError as e:
        open_inc = None
        out.add("incident_chain", False, str(e))
    if states is not None:
        frozen = sorted(i for i, r in states.items() if r["state"] in F.FREEZING)
        out.add("frozen_orders", not frozen, "waiting for an answer: %s" % ", ".join(frozen) if frozen
                else "none")
    else:
        out.add("frozen_orders", False, "ledger unreadable")
    rules = {r["id"]: r for r in cfg.get("accounts", [])}
    acct = {}
    for aid in rules:
        sp = os.path.join(p["state_dir"], "%s.json" % aid)
        acct[aid] = F.read_json(sp) if os.path.exists(sp) else None
    missing = [a for a, s in acct.items() if s is None]
    if events is not None and not missing:
        _, done = POS.recover(rules, acct, events)
        out.add("reconciliation", not done, "%d fill(s) not applied to the accounts: run recover" % len(done)
                if done else "accounts match the journal")
        open_pos = POS.open_positions(POS.book(events)[0])
        out.add("open_positions", not open_pos, "%d position(s) open at the close: flat by %s was missed"
                % (len(open_pos), "the flat-by time") if open_pos else "flat")
    else:
        out.add("reconciliation", False, "no state for %s" % ", ".join(missing) if missing else "journal unreadable")
        out.add("open_positions", False, "journal unreadable")
    td = trade_date.isoformat()
    lim = []
    for aid, r in sorted(rules.items()):
        s = acct.get(aid)
        if s is None:
            continue
        v = R.for_trade_date(s, td)
        if s.get("breached"):
            lim.append("%s breached: %s" % (aid, s.get("breach_reason")))
        if s.get("review_required"):
            lim.append("%s review stop: %s" % (aid, s.get("review_reason")))
        if C.dec(v.get("day_pnl", "0")) < -C.dec(r["daily_loss_limit"]):
            lim.append("%s lost %s today, over the daily limit %s" % (aid, v["day_pnl"], r["daily_loss_limit"]))
        if r.get("weekly_loss_limit") and C.dec(v.get("week_pnl", "0")) < -C.dec(r["weekly_loss_limit"]):
            lim.append("%s lost %s this week, over the weekly limit %s" % (aid, v["week_pnl"],
                                                                         r["weekly_loss_limit"]))
        if states is not None and r.get("max_trades_per_day") is not None:
            n = FC.trades_on(states, aid, td)
            if n > int(r["max_trades_per_day"]):
                lim.append("%s took %d entries, over %s" % (aid, n, r["max_trades_per_day"]))
    out.add("account_limits", not lim, "; ".join(lim) or "every account within its limits")
    g = []
    if F.KillSwitch(p["kill"]).active():
        g.append("kill switch on")
    if F.CircuitBreaker(p["breaker"]).tripped():
        g.append("circuit breaker tripped")
    out.add("guards", not g, ", ".join(g) or "kill switch off, breaker not tripped")
    if open_inc is not None:
        serious = [i for i in open_inc if i["severity"] in ("error", "critical")]
        out.add("open_incidents", not serious, "%d open error/critical incident(s): %s" % (
            len(serious), ", ".join("#%d %s" % (i["seq"], i["code"]) for i in serious[:5])) if serious else "none")
    else:
        out.add("open_incidents", False, "incident log unreadable")
    try:
        cal = EC.load(os.path.join(os.path.dirname(os.path.abspath(accounts_path)), "calendar.json"))
        nxt = _next_trade_date(trade_date)
        miss = [t for t in EC.REQUIRED_TYPES if cal is None or t not in EC.covered_types(cal, nxt)]
        out.add("calendar", not miss, "no calendar" if cal is None else
                ("%s not covered for %s" % (", ".join(miss), nxt) if miss else "covers %s" % nxt))
    except EC.CalendarError as e:
        out.add("calendar", False, str(e))
    qdir = os.path.join(os.path.dirname(os.path.abspath(accounts_path)), "data")
    from . import datastore as DS
    q = DS.quarantined(qdir) if os.path.isdir(qdir) else []
    out.add("quarantine", True, "%d file(s) in quarantine" % len(q), info=True)
    return out.rows


def run(accounts_path, trade_date, now_epoch, write=True, record=True):
    rows = checks(accounts_path, trade_date, now_epoch)
    failed = [r["id"] for r in rows if not r["ok"]]
    rep = {"schema": SCHEMA, "trade_date": trade_date.isoformat(), "at_epoch": int(now_epoch),
           "result": "FAIL" if failed else "OK", "failed": failed, "checks": rows, "simulation": True}
    rep["sha256"] = F.sha256_of(rep)
    st = PC.paths(accounts_path)["state"]
    if write:
        path = os.path.join(st, "audits", "%s.json" % trade_date.isoformat())
        os.makedirs(os.path.dirname(path), exist_ok=True)
        F.atomic_write_json(path, rep)
        rep["path"] = path
    if failed and record:
        chain = [c for c in failed if c.endswith("_chain")]
        INC.safe_record(st, "audit", "audit_fail", "critical" if chain else "warning",
                        "daily audit %s FAIL: %s" % (trade_date, ", ".join(failed)), now_epoch,
                        {"failed": failed})
    return rep


def breaker_reset(accounts_path, reason, now_epoch):
    """Reset a tripped breaker only when nothing is left open."""
    if not (reason or "").strip():
        raise F.SafetyError("say why it is safe to reset the breaker")
    p = PC.paths(accounts_path)
    br = F.CircuitBreaker(p["breaker"])
    if not br.tripped():
        raise F.SafetyError("the circuit breaker is not tripped")
    rows = {r["id"]: r for r in checks(accounts_path, datetime.date(1970, 1, 1), now_epoch)}
    block = ["%s: %s" % (c, rows[c]["detail"]) for c in INTEGRITY + ("open_incidents",) if not rows[c]["ok"]]
    if block:
        raise F.SafetyError("breaker NOT reset: " + "; ".join(block))
    br.reset(reason, now_epoch)
    INC.safe_record(p["state"], "safety", "breaker_reset", "info", "circuit breaker reset: %s" % reason,
                    now_epoch)
    return br.state()
