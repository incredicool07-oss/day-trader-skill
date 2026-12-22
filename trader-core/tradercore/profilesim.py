"""Phase 1.1: compare risk profiles on the same trades, by backtest and Monte Carlo.

Input: a trades file (schema tradercore.trades/1) produced by running ONE fixed
rule on verifiable historical bars:

  {"schema": "tradercore.trades/1",
   "provenance": {"kind": "historical", "source": "databento GLBX.MDP3 ohlcv-1m MNQ.c.0 ...",
                  "rule": "orb-15 or-mid 2R flat 15:55"},
   "trades": [{"trade_date": "2027-01-04", "root": "MNQ", "side": "buy",
               "entry": "21000.00", "stop": "20990.00", "exit": "21015.25"}, ...]}

Each profile sizes every trade with tradercore.risk exactly as the simulated
route does (stop + commissions + fees + spread + slippage inside the budget,
the 50 % rule, contract caps, daily / weekly limits, the review stop, two
entries a day). The stop and the exit come from the data: a profile can take
fewer contracts or skip a trade, never move the stop. P&L per trade:
(exit - entry) x side x point value x qty - round-turn costs x qty.

Refused, never "analysed":
  * synthetic, simulated or unlabeled data, or data without a source:
    synthetic data only tests the software (allow_synthetic=True, and every
    result then says evidence: false);
  * fewer than MIN_TRADES trades or MIN_DAYS trading days: status
    "insufficient_data", no statistics at all.

Phase 2A adds, per profile: net expectancy, profit factor, Sharpe and Sortino
(tradercore.stats), every losing streak, a chronological out-of-sample split,
and in the Monte Carlo (10,000 paths by default) the share of paths where a
payout becomes possible and the expected cost of replacing lost accounts;
both need a verified firm profile (tradercore.firms), else they say pending.

Monte Carlo resamples whole trading DAYS (a day's trades keep their order)
with a seeded generator, so a run is repeatable. "Account lost" means the
balance reached the liquidation level; a review stop pauses the account (the
path stops there, waiting for a person).

The three accounts take the same signal, so they win and lose together:
the probability of losing all three is the probability of losing one, not
its cube. The joint daily limit equals 3 x the daily limit in both profiles
shipped, so it never binds before the account limits on the same signal.
"""

import copy
import datetime
import random
from decimal import Decimal

from . import contracts as C
from . import costs as CO
from . import risk as R
from . import stats as ST

SCHEMA = "tradercore.trades/1"
MIN_TRADES = 100
MIN_DAYS = 40
ACCEPTED = ("historical", "recorded")
PATHS = 10000
OOS_FRACTION = "0.3"
ACCOUNTS = 3


class CompareError(ValueError):
    pass


def _d(v, what):
    return C.dec(v, what)


def check_data(doc, allow_synthetic=False, min_trades=MIN_TRADES, min_days=MIN_DAYS):
    """-> (status, evidence, note). status: ok | insufficient_data."""
    if doc.get("schema") != SCHEMA:
        raise CompareError("not a %s file" % SCHEMA)
    prov = doc.get("provenance") or {}
    kind = prov.get("kind")
    if kind == "synthetic":
        if not allow_synthetic:
            raise CompareError("synthetic trades only test the software; they are never evidence of a profile's "
                               "results")
        evidence = False
    elif kind in ACCEPTED:
        if not prov.get("source"):
            raise CompareError("the trades have no source: a comparison must be verifiable")
        evidence = True
    else:
        raise CompareError("data kind %r is not accepted (historical or recorded only)" % kind)
    trades = doc.get("trades") or []
    days = len({t["trade_date"] for t in trades})
    if len(trades) < int(min_trades) or days < int(min_days):
        return ("insufficient_data", evidence,
                "%d trades over %d days; at least %d trades and %d days are needed" % (len(trades), days,
                                                                                      int(min_trades), int(min_days)))
    return "ok", evidence, None


def _days(trades):
    out = {}
    for t in trades:
        out.setdefault(t["trade_date"], []).append(t)
    return [out[k] for k in sorted(out)]


def run(rules, days, stop_at_review=True, payout=None, with_stats=True):
    """One account through a sequence of trading days. Returns the metrics.
    payout: verified payout rules (tradercore.firms.payout_rules) or None."""
    rules = copy.deepcopy(rules)
    state = R.new_state(rules)
    start = _d(rules["starting_balance"], "start")
    peak, max_dd = start, Decimal(0)
    streak = worst_streak = 0
    taken = wins = 0
    skipped = {}
    gross = costs = Decimal(0)
    locked_days = set()
    locked_weeks = set()
    lost = review = None
    cap_entries = rules.get("max_trades_per_day")
    risks = []
    trade_pnls, day_pnls = [], []
    tracker = ST.PayoutTracker(payout, start) if payout else None
    n = 0
    for day_trades in days:
        td = day_trades[0]["trade_date"]
        entries = 0
        day_pnl = Decimal(0)
        for t in day_trades:
            n += 1
            if cap_entries is not None and entries >= int(cap_entries):
                skipped["2 entries a day"] = skipped.get("2 entries a day", 0) + 1
                continue
            d = R.size(rules, state, t["root"], t["side"], t["entry"], t["stop"], trade_date=td)
            if d["verdict"] != "OK" or d["qty"] < 1:
                why = (d["reasons"] or ["no size"])[0].split(":")[0][:48]
                skipped[why] = skipped.get(why, 0) + 1
                if R.for_trade_date(state, td).get("day_locked"):
                    locked_days.add(td)
                if state.get("week_locked"):
                    locked_weeks.add(state.get("week"))
                continue
            spec = C.get_spec(t["root"])
            qty = d["qty"]
            sign = 1 if C.side_of(t["side"]) == "buy" else -1
            g = (_d(t["exit"], "exit") - _d(t["entry"], "entry")) * sign * spec.point_value * qty
            cm = CO.model(CO.for_root(rules.get("costs"), spec.root), spec)
            c = _d(cm["round_turn_usd"], "rt") * qty
            pnl = g - c
            gross += g
            costs += c
            trade_pnls.append(pnl)
            day_pnl += pnl
            risks.append(_d(d["max_loss_usd"], "risk"))
            state = R.record_pnl(rules, state, str(pnl), td)
            entries += 1
            taken += 1
            if pnl > 0:
                wins += 1
                streak = 0
            else:
                streak += 1
                worst_streak = max(worst_streak, streak)
            bal = _d(state["balance"], "bal")
            peak = max(peak, bal)
            max_dd = max(max_dd, peak - bal)
            if state.get("breached"):
                lost = n
                break
            if state.get("review_required") and review is None:
                review = n
                if stop_at_review:
                    break
        day_pnls.append(day_pnl)
        if lost or (review and stop_at_review):
            break
        state = R.close_day(rules, state, td)
        if state.get("breached"):
            lost = n
            break
        if tracker is not None:
            tracker.close_day(day_pnl, state["balance"], traded=entries > 0)
    bal = _d(state["balance"], "bal")
    out = {"trades_seen": n, "trades_taken": taken, "wins": wins, "skipped": skipped,
           "gross_usd": str(gross), "costs_usd": str(costs), "net_usd": str(bal - start),
           "max_drawdown_usd": str(max_dd), "worst_losing_streak": worst_streak,
           "days_locked": len(locked_days), "weeks_locked": len(locked_weeks),
           "account_lost_at_trade": lost, "review_stop_at_trade": review,
           "avg_risk_usd": str((sum(risks, Decimal(0)) / len(risks)).quantize(Decimal("0.01"))) if risks else None,
           "max_risk_usd": str(max(risks)) if risks else None,
           "payout_possible_on_day": tracker.reached_on_day if tracker is not None else None}
    if with_stats:
        out["stats"] = ST.summary(trade_pnls, day_pnls, start)
    return out


def out_of_sample(rules, days, fraction=OOS_FRACTION, payout=None):
    """Chronological split: the first (1 - fraction) of the days is in-sample,
    the rest out-of-sample, each on a fresh account. The trading rule must have
    been fixed before the out-of-sample days were looked at; this only reports."""
    f = Decimal(str(fraction))
    if not Decimal(0) < f < Decimal(1):
        raise CompareError("the out-of-sample fraction must be between 0 and 1")
    cut = int(len(days) * (1 - f))
    if cut < 1 or cut >= len(days):
        raise CompareError("too few days to split")
    ins, oos = run(rules, days[:cut], payout=payout), run(rules, days[cut:], payout=payout)
    e_in, e_out = ins["stats"]["expectancy_usd"], oos["stats"]["expectancy_usd"]
    return {"split": "chronological", "in_sample_days": cut, "out_of_sample_days": len(days) - cut,
            "first_out_of_sample_day": days[cut][0]["trade_date"], "in_sample": ins, "out_of_sample": oos,
            "expectancy_in_usd": e_in, "expectancy_out_usd": e_out,
            "out_of_sample_negative": e_out is not None and Decimal(e_out) <= 0,
            "note": "a rule tuned on the in-sample part that loses out of sample is not an edge"}


def _pct(values, q):
    v = sorted(values)
    if not v:
        return None
    k = min(len(v) - 1, max(0, int(round((len(v) - 1) * q))))
    return v[k]


def monte_carlo(rules, days, paths=PATHS, horizon_days=None, seed=1, stop_at_review=True, payout=None,
                replacement_fee_usd=None, accounts=ACCOUNTS):
    rng = random.Random(seed)
    h = int(horizon_days or len(days))
    nets, dds, streaks, pay_days = [], [], [], []
    lost = review = negative = paid = 0
    base = datetime.date(2001, 1, 1)
    for _ in range(int(paths)):
        seq = []
        for k in range(h):
            day = rng.choice(days)
            td = (base + datetime.timedelta(days=7 * (k // 5) + (k % 5))).isoformat()   # Mon..Fri weeks
            seq.append([dict(t, trade_date=td) for t in day])
        m = run(rules, seq, stop_at_review, payout=payout, with_stats=False)
        net = _d(m["net_usd"], "net")
        nets.append(net)
        dds.append(_d(m["max_drawdown_usd"], "dd"))
        streaks.append(m["worst_losing_streak"])
        lost += 1 if m["account_lost_at_trade"] else 0
        review += 1 if m["review_stop_at_trade"] else 0
        negative += 1 if net < 0 else 0
        if m["payout_possible_on_day"] is not None:
            paid += 1
            pay_days.append(m["payout_possible_on_day"])
    P = Decimal(int(paths))

    def pr(x):
        return str((Decimal(x) * 100 / P).quantize(Decimal("0.1")))
    out = {"paths": int(paths), "horizon_days": h, "seed": seed,
           "net_usd": {"p5": str(_pct(nets, 0.05)), "p50": str(_pct(nets, 0.5)), "p95": str(_pct(nets, 0.95))},
           "max_drawdown_usd": {"p50": str(_pct(dds, 0.5)), "p95": str(_pct(dds, 0.95)), "max": str(max(dds))},
           "worst_losing_streak": {"p50": _pct(streaks, 0.5), "p95": _pct(streaks, 0.95), "max": max(streaks)},
           "pct_paths_account_lost": pr(lost), "pct_paths_review_stop": pr(review),
           "pct_paths_net_negative": pr(negative),
           "risk_of_ruin_pct": pr(lost),
           "accounts": int(accounts), "independent_accounts": False,
           "note": "ruin = liquidation level reached within the horizon; same signal on three accounts: "
                   "the chance of losing all three equals the chance of losing one"}
    if payout:
        out["pct_paths_payout_possible"] = pr(paid)
        out["payout_day"] = {"p50": _pct(pay_days, 0.5), "p95": _pct(pay_days, 0.95)} if pay_days else None
    else:
        out["pct_paths_payout_possible"] = None
        out["payout_note"] = "pending: needs the firm's verified payout rules"
    if replacement_fee_usd is not None:
        fee = _d(replacement_fee_usd, "fee")
        # replicated accounts are lost together: one loss replaces all of them
        exp = (fee * int(accounts) * Decimal(lost) / P).quantize(Decimal("0.01"))
        out["replacement_cost_usd"] = {"fee_per_account": str(fee), "if_lost_all_accounts": str(fee * int(accounts)),
                                       "expected_over_horizon": str(exp)}
    else:
        out["replacement_cost_usd"] = None
        out["replacement_note"] = "pending: needs the firm's verified evaluation and activation fees"
    return out


def compare(doc, profiles, paths=PATHS, seed=1, horizon_days=None, allow_synthetic=False,
            min_trades=MIN_TRADES, min_days=MIN_DAYS, payout=None, replacement_fee_usd=None,
            oos_fraction=OOS_FRACTION, independent_accounts=False):
    """profiles: {name: accounts document}. Uses each profile's first account
    (the three are identical on the same signal)."""
    if independent_accounts:
        raise CompareError("the three accounts replicate ONE signal: they are one strategy, never three "
                           "independent ones")
    status, evidence, note = check_data(doc, allow_synthetic, min_trades, min_days)
    out = {"status": status, "evidence": evidence, "note": note, "simulation": True,
           "provenance": doc.get("provenance"), "profiles": {}}
    if not evidence:
        out["label"] = "SYNTHETIC: software test only, NOT evidence of any result"
    if status != "ok":
        return out
    for t in doc["trades"]:
        spec = C.get_spec(t["root"])
        for k in ("entry", "stop", "exit"):
            C.require_on_tick(str(t[k]), spec, k)
    days = _days(doc["trades"])
    for name, pdoc in sorted(profiles.items()):
        rules = pdoc["accounts"][0]
        R.validate_rules(rules)
        out["profiles"][name] = {"backtest": run(rules, days, payout=payout),
                                 "out_of_sample": out_of_sample(rules, days, oos_fraction, payout),
                                 "monte_carlo": monte_carlo(rules, days, paths, horizon_days, seed, payout=payout,
                                                            replacement_fee_usd=replacement_fee_usd,
                                                            accounts=len(pdoc["accounts"]))}
    return out
