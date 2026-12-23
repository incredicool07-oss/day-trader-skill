"""Phase 2A.1: the backtest engine, from historical one-minute bars to trades.

  run(spec, root, bars, calendar, ...)      every day through tradercore.strategy
                                            (the SAME engine as the simulated route)
  trades_doc(result, provenance)            -> tradercore.trades/1 for
                                            tradercore.profilesim (backtest of the
                                            risk profiles + Monte Carlo, 10,000 paths)
  split(days, holdout_fraction)             development days / final holdout
  walk_forward(days, folds)                 anchored folds over the development days
  Registry(path)                            every variant tried, per data set:
                                            trial count, deflated Sharpe, holdout use
  sensitivity(spec, root, bars, grid, ...)  one parameter at a time, flags fragility
  cost_sensitivity(trades, cost_block)      the same trades under HIGHER costs
                                            (spread, slippage, fees), and the
                                            extra ticks per side that erase the edge

No look-ahead: each day is decided bar by bar (see tradercore.strategy). Days
are kept apart: a day's decisions never see another day's bars.

Costs: fills here are the reference prices (the next bar's open, the stop, a
gap's open, the target, the flat-by close). Commission, exchange and NFA fees,
spread and slippage come ONCE from the cost model: in net_r below and in
tradercore.profilesim, never twice.

Rejected data: a day whose bars the data-quality check rejects is SKIPPED
(listed with the reason), never repaired.

Evidence: only bars labeled historical or recorded with a source. Synthetic
bars run (to test the code) and every output then says evidence: false.
"""

import datetime
import hashlib
import json
import math
import os
from decimal import Decimal
from statistics import NormalDist

from . import contracts as C
from . import costs as CO
from . import dataquality as Q
from . import holidays as HOL
from . import session as S
from . import strategy as STG

NS = 10 ** 9
HOLDOUT_FRACTION = "0.2"
FOLDS = 4
EULER = 0.5772156649015329
FRAGILE_DROP = Decimal("0.5")


class BacktestError(ValueError):
    pass


def _et_date(ns):
    return S.to_eastern(datetime.datetime(1970, 1, 1) + datetime.timedelta(microseconds=int(ns) // 1000)).date()


def by_day(bars):
    out = {}
    for b in sorted(bars, key=lambda x: int(x["ts_event"])):
        out.setdefault(_et_date(b["ts_event"]), []).append(b)
    return out


def front_only(bars, root):
    """Keep, each day, only the bars of the front contract (tradercore.contracts
    roll rule). Bars without a contract symbol are kept as they are (a single
    continuous series). -> (kept, {"dropped": n, "days_without_front": [...]})."""
    if not any(b.get("symbol") for b in bars):
        return list(bars), {"dropped": 0, "days_without_front": []}
    keep, dropped, seen, days = [], 0, {}, set()
    for b in bars:
        d = _et_date(b["ts_event"])
        days.add(d)
        if d not in seen:
            seen[d] = C.front_contract(root, d).code
        if str(b.get("symbol", "")).upper() == seen[d]:
            keep.append(b)
        else:
            dropped += 1
    have = set(_et_date(b["ts_event"]) for b in keep)
    return keep, {"dropped": dropped, "days_without_front": sorted(d.isoformat() for d in days - have)}


def data_hash(bars):
    h = hashlib.sha256()
    for b in sorted(bars, key=lambda x: int(x["ts_event"])):
        h.update(("%d,%s,%s,%s,%s,%s\n" % (int(b["ts_event"]), b["open"], b["high"], b["low"], b["close"],
                                            int(b.get("volume") or 0))).encode())
    return h.hexdigest()


def run(spec, root, bars, calendar, quotes_by_day=None, policy="block", days=None):
    """-> {"days": [...], "trades": [...], "skipped": {...}}"""
    grouped = by_day(bars)
    keep = sorted(grouped) if days is None else sorted(d for d in grouped if d in set(days))
    out_days, trades, skipped = [], [], {}
    for d in keep:
        rows = grouped[d]
        hol = HOL.flag(d)
        if hol:
            why = "skipped: %s" % hol[1]
            skipped[why] = skipped.get(why, 0) + 1
            out_days.append({"trade_date": d.isoformat(), "status": "skipped", "reason": why})
            continue
        rep = Q.check_bars(rows, root=C.get_spec(root).root)
        if rep["verdict"] == "rejected":
            why = "rejected data: " + ", ".join(sorted(set(e["code"] for e in rep["errors"])) or ["see report"])
            skipped[why] = skipped.get(why, 0) + 1
            out_days.append({"trade_date": d.isoformat(), "status": "skipped", "reason": why})
            continue
        r = STG.run_day(spec, root, d, rows, calendar, (quotes_by_day or {}).get(d), policy, rep["verdict"])
        out_days.append(r)
        if r["status"] == "trade":
            t = r["trade"]
            trades.append({"trade_date": r["trade_date"], "root": r["root"], "contract": r["contract"],
                           "side": t["side"], "entry": t["entry"], "stop": t["stop"], "target": t["target"],
                           "exit": t["exit"], "why": t["why"], "risk_ticks": t["risk_ticks"],
                           "pnl_ticks": t["pnl_ticks"], "flags": r["flags"]})
        else:
            key = (r["reason"] or "").split(":")[0][:60]
            skipped[key] = skipped.get(key, 0) + 1
    return {"strategy": "%s v%s" % (spec["name"], spec["version"]), "spec_sha256": STG.spec_hash(spec),
            "days": out_days, "trades": trades, "no_trade": skipped, "days_seen": len(keep)}


def trades_doc(result, provenance):
    prov = dict(provenance or {})
    if prov.get("kind") not in ("historical", "recorded", "synthetic"):
        raise BacktestError("the bars need a data label: historical, recorded or synthetic")
    if prov["kind"] != "synthetic" and not prov.get("source"):
        raise BacktestError("historical bars need their source")
    prov["rule"] = "%s (spec sha256 %s)" % (result["strategy"], result["spec_sha256"])
    doc = {"schema": "tradercore.trades/1", "provenance": prov, "evidence": prov["kind"] != "synthetic",
           "trades": [{k: t[k] for k in ("trade_date", "root", "side", "entry", "stop", "exit")}
                      for t in result["trades"]]}
    if not doc["evidence"]:
        doc["label"] = "SYNTHETIC: software test only, NOT evidence of any result"
    return doc


# -- metrics -----------------------------------------------------------------

def net_r(trade, cost_block):
    """Net R per contract: (P&L - round-turn costs) / (risk at the stop + costs)."""
    sp = C.get_spec(trade["root"])
    rt = C.dec(CO.model(CO.for_root(cost_block, sp.root), sp)["round_turn_usd"], "rt")
    pnl = Decimal(int(trade["pnl_ticks"])) * sp.tick_value - rt
    risk = Decimal(int(trade["risk_ticks"])) * sp.tick_value + rt
    return pnl / risk


def metrics(trades, cost_block):
    rs = [net_r(t, cost_block) for t in trades]
    n = len(rs)
    if n == 0:
        return {"trades": 0, "mean_r": None, "sharpe_per_trade": None, "win_rate": None, "total_r": "0"}
    mean = sum(rs, Decimal(0)) / n
    f = [float(r) for r in rs]
    sd = math.sqrt(sum((x - float(mean)) ** 2 for x in f) / (n - 1)) if n > 1 else 0.0
    q = Decimal("0.001")
    return {"trades": n, "mean_r": str(mean.quantize(q)), "total_r": str(sum(rs, Decimal(0)).quantize(q)),
            "win_rate": "%.3f" % (sum(1 for r in rs if r > 0) / float(n)),
            "sharpe_per_trade": None if sd == 0 else round(float(mean) / sd, 4),
            "skew": _moment(f, 3), "kurtosis": _moment(f, 4)}


def _moment(f, k):
    n = len(f)
    if n < 3:
        return None
    m = sum(f) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in f) / n)
    if sd == 0:
        return None
    return round(sum(((x - m) / sd) ** k for x in f) / n, 4)


def deflated_sharpe(sr, n_obs, trial_srs, skew=0.0, kurt=3.0):
    """Probability that the true per-trade Sharpe is above 0 after N trials
    (Bailey & Lopez de Prado). None when it cannot be computed."""
    if sr is None or n_obs < 3:
        return None
    srs = [s for s in trial_srs if s is not None]
    n = max(1, len(srs))
    nd = NormalDist()
    if n > 1:
        mu = sum(srs) / n
        var = sum((s - mu) ** 2 for s in srs) / (n - 1)
        sr0 = math.sqrt(var) * ((1 - EULER) * nd.inv_cdf(1 - 1.0 / n) + EULER * nd.inv_cdf(1 - 1.0 / (n * math.e)))
    else:
        sr0 = 0.0
    skew = skew or 0.0
    kurt = kurt if kurt is not None else 3.0
    den = 1 - skew * sr + (kurt - 1) / 4.0 * sr * sr
    if den <= 0:
        return None
    return round(nd.cdf((sr - sr0) * math.sqrt(n_obs - 1) / math.sqrt(den)), 4)


# -- development / holdout / walk-forward --------------------------------------

def split(days, holdout_fraction=HOLDOUT_FRACTION):
    days = sorted(days)
    f = Decimal(str(holdout_fraction))
    if not Decimal(0) < f < Decimal(1):
        raise BacktestError("the holdout fraction must be between 0 and 1")
    k = int((Decimal(len(days)) * f).to_integral_value())
    if k < 1 or k >= len(days):
        raise BacktestError("too few days (%d) for a holdout of %s" % (len(days), holdout_fraction))
    return days[:-k], days[-k:]


def walk_forward(dev_days, folds=FOLDS):
    """Anchored: fold i tests block i and 'trains' on every earlier block. The
    rule is fixed, so the train part only shows what was known before."""
    dev_days = sorted(dev_days)
    if folds < 2 or len(dev_days) < folds + 1:
        raise BacktestError("walk-forward needs at least %d development days for %d folds" % (folds + 1, folds))
    size = len(dev_days) // (folds + 1)
    out = []
    for i in range(1, folds + 1):
        end = len(dev_days) if i == folds else (i + 1) * size
        out.append({"fold": i, "train": dev_days[:i * size], "test": dev_days[i * size:end]})
    return out


def fold_report(result, folds, cost_block):
    by = {}
    for t in result["trades"]:
        by.setdefault(t["trade_date"], []).append(t)
    rows = []
    for f in folds:
        test = [t for d in f["test"] for t in by.get(d.isoformat(), [])]
        train = [t for d in f["train"] for t in by.get(d.isoformat(), [])]
        rows.append({"fold": f["fold"], "train_days": len(f["train"]), "test_days": len(f["test"]),
                     "train": metrics(train, cost_block), "test": metrics(test, cost_block),
                     "test_from": f["test"][0].isoformat(), "test_to": f["test"][-1].isoformat()})
    means = [Decimal(r["test"]["mean_r"]) for r in rows if r["test"]["mean_r"] is not None]
    return {"folds": rows, "positive_folds": sum(1 for m in means if m > 0), "folds_with_trades": len(means)}


# -- the variant registry --------------------------------------------------------

class Registry(object):
    """trader/state/variants.jsonl: one row per variant run, per data set."""

    def __init__(self, path):
        self.path = path

    def rows(self):
        if not os.path.exists(self.path):
            return []
        with open(self.path, encoding="utf-8") as fh:
            return [json.loads(x) for x in fh if x.strip()]

    def add(self, row):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def trials(self, data_sha):
        seen = {}
        for r in self.rows():
            if r["data_sha256"] == data_sha and r["segment"] == "development":
                pol = r.get("policy", "block")         # an exploratory run is a trial too
                seen[r["spec_sha256"] if pol == "block" else "%s|%s" % (r["spec_sha256"], pol)] = \
                    r.get("sharpe_per_trade")
        return seen

    def holdout_uses(self, data_sha):
        return [r for r in self.rows() if r["data_sha256"] == data_sha and r["segment"] == "holdout"]

    def record(self, spec, data_sha, segment, m, now_iso, period, policy="block"):
        if segment not in ("development", "holdout"):
            raise BacktestError("segment must be development or holdout")
        row = {"at": now_iso, "strategy": spec["name"], "version": spec["version"],
               "spec_sha256": STG.spec_hash(spec), "data_sha256": data_sha, "segment": segment,
               "period": period, "trades": m["trades"], "mean_r": m["mean_r"],
               "sharpe_per_trade": m["sharpe_per_trade"], "policy": policy}
        self.add(row)
        return row


def overfit_report(registry, data_sha, m):
    trials = registry.trials(data_sha)
    srs = list(trials.values())
    dsr = deflated_sharpe(m.get("sharpe_per_trade"), m["trades"], srs, m.get("skew"), m.get("kurtosis"))
    out = {"variants_tried_on_this_data": len(trials), "deflated_sharpe_probability": dsr}
    if len(trials) > 1:
        out["warning"] = ("%d variants were tried on the same data: the best one looks better than it is; read the "
                          "deflated Sharpe, not the raw one" % len(trials))
    return out


# -- sensitivity ------------------------------------------------------------

def sensitivity(spec, root, bars, grid, calendar, cost_block, quotes_by_day=None, policy="block", days=None):
    """One parameter at a time around the spec. Fragile: a neighbour flips the
    sign of the mean net R, or loses more than half of it."""
    base = metrics(run(spec, root, bars, calendar, quotes_by_day, policy, days)["trades"], cost_block)
    out = {"base": base, "parameters": {}, "variants": []}
    for param, values in sorted(grid.items()):
        rows = []
        for v in values:
            var = STG.variant(spec, **{param: v})
            m = metrics(run(var, root, bars, calendar, quotes_by_day, policy, days)["trades"], cost_block)
            rows.append({"value": v, "spec_sha256": var["sha256"], "metrics": m})
            out["variants"].append((var, m))
        fragile = []
        if base["mean_r"] is not None:
            b = Decimal(base["mean_r"])
            for r in rows:
                mr = r["metrics"]["mean_r"]
                if mr is None:
                    fragile.append("%s=%s: no trades" % (param, r["value"]))
                elif (Decimal(mr) > 0) != (b > 0) or (b > 0 and Decimal(mr) < b * FRAGILE_DROP):
                    fragile.append("%s=%s: mean net R %s against %s" % (param, r["value"], mr, base["mean_r"]))
        out["parameters"][param] = {"rows": rows, "fragile": fragile}
    out["fragile"] = any(p["fragile"] for p in out["parameters"].values())
    return out


# -- cost sensitivity -----------------------------------------------------------

def _scaled(block, spread=0, slippage=0, money=1):
    out = {}
    for root, b in (block or {}).items():
        if not isinstance(b, dict):
            out[root] = b
            continue
        n = dict(b)
        n["spread_ticks"] = int(b.get("spread_ticks", 0)) + spread
        n["slippage_ticks"] = int(b.get("slippage_ticks", 0)) + slippage
        for k in CO.MONEY:
            if k in b:
                n[k] = str(C.dec(b[k], k) * Decimal(str(money)))
        n["verified"] = False
        out[root] = n
    return out


COST_SCENARIOS = (
    ("estimated", 0, 0, 1),
    ("spread +1 tick", 1, 0, 1),
    ("slippage +1 tick a side", 0, 1, 1),
    ("slippage +2 ticks a side", 0, 2, 1),
    ("commissions and fees x1.5", 0, 0, "1.5"),
    ("combined: spread +1, slippage +2, fees x2", 1, 2, 2),
)


def cost_sensitivity(trades, cost_block, roots=None):
    """The SAME trades (costs never change a decision) under the estimated costs
    and under higher ones. Costs are charged once, in net R. -> {"scenarios":
    [...], "breakeven_extra_ticks_per_side", "fragile"}."""
    roots = sorted(set(roots or []) | set(t["root"] for t in trades))
    rows = []
    for name, sp, sl, mo in COST_SCENARIOS:
        blk = _scaled(cost_block, sp, sl, mo)
        per = {}
        for r in roots:
            m = CO.model(CO.for_root(blk, C.get_spec(r).root), C.get_spec(r))
            per[r] = {"round_turn_usd": m["round_turn_usd"], "spread_ticks": m["spread_ticks"],
                      "slippage_ticks": m["slippage_ticks"], "unverified": m["unverified"]}
        rows.append({"scenario": name, "costs_per_contract": per, "metrics": metrics(trades, blk)})
    be = None
    if trades and rows[0]["metrics"]["mean_r"] is not None and Decimal(rows[0]["metrics"]["mean_r"]) > 0:
        for extra in range(1, 41):
            if Decimal(metrics(trades, _scaled(cost_block, 0, extra, 1))["mean_r"]) <= 0:
                be = extra
                break
    base = rows[0]["metrics"]["mean_r"]
    fragile = base is not None and Decimal(base) > 0 and any(
        r["metrics"]["mean_r"] is not None and Decimal(r["metrics"]["mean_r"]) <= 0 for r in rows[1:3])
    return {"label": "ESTIMATED COSTS, NOT VERIFIED: placeholders of the accounts file; the scenarios only add to "
                     "them", "scenarios": rows,
            "breakeven_extra_ticks_per_side": be, "fragile": fragile,
            "fragile_means": "one extra tick of spread or slippage turns the mean net R to zero or below"}
