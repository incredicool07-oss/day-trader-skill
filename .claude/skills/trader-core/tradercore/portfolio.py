"""Exposure and correlation across the three simulated accounts.

A position here is a dict:

  {"account": "sim-1", "group": "NDX", "side": "buy", "qty": 4,
   "entry": "21000.25", "stop": "20990.25", "point_value": "2",
   "micros": 4, "costs_per_unit": "2.00"}

Measures (exact decimals):

  risk            |entry - stop| x point value x qty (+ costs per unit x qty)
  combined risk   the plain sum over every position in every account: no
                  offsets, no diversification. The hard limit.
  correlated risk sqrt(sum_i sum_j rho_ij d_i d_j r_i r_j), d = +1 long / -1
                  short. Shows how much of the combined risk is really one
                  bet. rho comes ONLY from a matrix estimated with
                  correlation_from_history() on verifiable historical data.
                  A pair with no estimate is treated as one bet with no
                  offset at all (|r_i r_j|): long NQ against short ES gets
                  no credit until the data says so. (Phase 1.1: the earlier
                  assumed 0.90 / 0.50 values were removed: invented.)
  group exposure  micro-equivalent contracts per group (1 ES = 10 MES), long
                  minus short (net) and long plus short (gross)

Every report says which pairs were estimated (with the source) and which
were unknown and treated conservatively.

stress() replays price shocks on the open positions: with stops honoured, or
gapping through them (a halt, a limit move, a flash crash), and says which
accounts would breach their liquidation level.
"""

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext

from . import contracts as C

CORRELATION = {}               # Phase 1.1: no assumed values. Estimates only, with provenance.
DEFAULT_RHO = None             # unknown -> no offset (see exposure())
CENT = Decimal("0.01")
MIN_POINTS = 60                # fewer aligned returns than this is not an estimate
ACCEPTED_KINDS = ("historical", "recorded")


class PortfolioError(ValueError):
    pass


def _d(v, what):
    return C.dec(v, what)


def rho(a, b, matrix=None):
    """The estimated correlation, or None when there is no estimate."""
    if a == b:
        return Decimal(1)
    m = matrix if matrix is not None else CORRELATION
    v = m.get(tuple(sorted((a, b))))
    if v is None:
        return None
    if isinstance(v, dict):
        v = v.get("rho")
    return None if v is None else Decimal(str(v))


def position_risk(p):
    per = abs(_d(p["entry"], "entry") - _d(p["stop"], "stop")) * _d(p["point_value"], "point_value")
    per += _d(p.get("costs_per_unit", "0"), "costs_per_unit")
    return per * int(p["qty"])


def _sign(p):
    return 1 if C.side_of(p["side"]) == "buy" else -1


def exposure(positions, matrix=None):
    rows = [dict(p, risk=position_risk(p)) for p in positions]
    combined = sum((r["risk"] for r in rows), Decimal(0))
    var = Decimal(0)
    for a in rows:
        for b in rows:
            r = rho(a["group"], b["group"], matrix)
            if r is None:                     # unknown: one bet, no offset
                var += a["risk"] * b["risk"]
            else:
                var += r * _sign(a) * _sign(b) * a["risk"] * b["risk"]
    with localcontext() as ctx:
        ctx.prec = 28
        corr = var.sqrt() if var > 0 else Decimal(0)
    groups = {}
    for r in rows:
        g = groups.setdefault(r["group"], {"net_micros": 0, "gross_micros": 0, "risk": Decimal(0), "accounts": set()})
        m = int(r.get("micros") if r.get("micros") is not None else r["qty"])
        g["net_micros"] += _sign(r) * m
        g["gross_micros"] += m
        g["risk"] += r["risk"]
        g["accounts"].add(r["account"])
    by_account = {}
    for r in rows:
        by_account[r["account"]] = by_account.get(r["account"], Decimal(0)) + r["risk"]
    used = sorted({tuple(sorted((a["group"], b["group"]))) for a in rows for b in rows if a["group"] != b["group"]})
    return {
        "positions": len(rows),
        "combined_risk": str(combined.quantize(CENT, rounding=ROUND_CEILING)),
        "correlated_risk": str(corr.quantize(CENT, rounding=ROUND_CEILING)),
        "by_account": {k: str(v) for k, v in sorted(by_account.items())},
        "groups": {k: {"net_micros": v["net_micros"], "gross_micros": v["gross_micros"], "risk": str(v["risk"]),
                       "accounts": sorted(v["accounts"])} for k, v in sorted(groups.items())},
        "correlations_used": {"%s|%s" % k: (str(rho(k[0], k[1], matrix)) if rho(k[0], k[1], matrix) is not None
                                            else "unknown: no offset") for k in used},
        "correlation_source": _source(used, matrix),
    }


def _source(used, matrix):
    m = matrix if matrix is not None else CORRELATION
    if not used:
        return "one group only"
    known = [k for k in used if m.get(k) is not None]
    if not known:
        return "none estimated: unknown pairs counted as one bet (no offset)"
    srcs = sorted({str((m[k] or {}).get("source")) if isinstance(m[k], dict) else "given" for k in known})
    return "estimated (%s)%s" % (", ".join(srcs), "" if len(known) == len(used) else "; others unknown, no offset")


def check_limits(positions, limits, matrix=None):
    """(report, violations). Limits (all optional):
    max_combined_risk_usd, max_correlated_risk_usd, max_group_gross_micros,
    max_open_positions, max_accounts_same_group."""
    rep = exposure(positions, matrix)
    v = []
    lim = limits or {}
    if lim.get("max_combined_risk_usd") is not None and _d(rep["combined_risk"], "x") > _d(lim["max_combined_risk_usd"], "lim"):
        v.append("combined risk $%s over the limit $%s across the accounts" % (rep["combined_risk"], lim["max_combined_risk_usd"]))
    if lim.get("max_correlated_risk_usd") is not None and _d(rep["correlated_risk"], "x") > _d(lim["max_correlated_risk_usd"], "lim"):
        v.append("correlated risk $%s over the limit $%s" % (rep["correlated_risk"], lim["max_correlated_risk_usd"]))
    if lim.get("max_group_gross_micros") is not None:
        for g, x in rep["groups"].items():
            if x["gross_micros"] > int(lim["max_group_gross_micros"]):
                v.append("%s exposure %d micro-equivalents over the limit %d" % (g, x["gross_micros"], int(lim["max_group_gross_micros"])))
    if lim.get("max_open_positions") is not None and rep["positions"] > int(lim["max_open_positions"]):
        v.append("%d positions over the limit %d" % (rep["positions"], int(lim["max_open_positions"])))
    if lim.get("max_accounts_same_group") is not None:
        for g, x in rep["groups"].items():
            if len(x["accounts"]) > int(lim["max_accounts_same_group"]):
                v.append("%s is open in %d accounts, over the limit %d" % (g, len(x["accounts"]), int(lim["max_accounts_same_group"])))
    return rep, v


def estimate_correlation(xs, ys):
    """Pearson correlation of two equal-length return series, exact decimals.
    Returns a Decimal rounded to 0.01 toward zero, or None if undefined."""
    if len(xs) != len(ys) or len(xs) < 3:
        raise PortfolioError("need two series of the same length, at least 3 points")
    x = [_d(v, "x") for v in xs]
    y = [_d(v, "y") for v in ys]
    n = Decimal(len(x))
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx == 0 or syy == 0:
        return None
    with localcontext() as ctx:
        ctx.prec = 28
        r = sxy / (sxx * syy).sqrt()
    return r.quantize(CENT, rounding=ROUND_FLOOR if r >= 0 else ROUND_CEILING)


def stress(positions, accounts, scenario):
    """accounts: {id: {"rules": ..., "state": ...}}; scenario:
    {"name", "moves": {group: fraction, ...} or "adverse": fraction, "stops_hold": bool}.
    A move is a fraction of the entry price (-0.03 = 3 % down). "adverse" moves
    every position against itself. With stops_hold, a loss stops at the stop
    (plus costs); without, the price gaps through it."""
    from . import risk as R
    pnl = {}
    detail = []
    for p in positions:
        e = _d(p["entry"], "entry")
        pv = _d(p["point_value"], "point_value")
        q = int(p["qty"])
        if "adverse" in scenario:
            frac = -abs(_d(scenario["adverse"], "adverse")) * _sign(p)
        else:
            frac = _d(scenario.get("moves", {}).get(p["group"], "0"), "move")
        exit_price = e * (1 + frac)
        move = (exit_price - e) * _sign(p)
        loss = move * pv * q - _d(p.get("costs_per_unit", "0"), "costs") * q
        if scenario.get("stops_hold") and loss < 0:
            loss = max(loss, -position_risk(p))
        loss = loss.quantize(CENT, rounding=ROUND_FLOOR)
        pnl[p["account"]] = pnl.get(p["account"], Decimal(0)) + loss
        detail.append({"account": p["account"], "group": p["group"], "side": p["side"], "pnl": str(loss)})
    out = {}
    for aid, acc in sorted(accounts.items()):
        st = dict(acc["state"])
        delta = pnl.get(aid, Decimal(0))
        st["balance"] = str(_d(st["balance"], "balance") + delta)
        level = R.liquidation_level(acc["rules"], st)
        out[aid] = {"pnl": str(delta), "balance": st["balance"], "liquidation_level": str(level),
                    "breached": _d(st["balance"], "balance") <= level}
    return {"scenario": scenario.get("name", "unnamed"), "accounts": out,
            "breached": sorted(a for a, x in out.items() if x["breached"]), "positions": detail}


DEFAULT_SCENARIOS = [
    {"name": "1% against every position, stops hold", "adverse": "0.01", "stops_hold": True},
    {"name": "3% gap against every position through the stops", "adverse": "0.03", "stops_hold": False},
    {"name": "flash crash: S&P -5%, Nasdaq -7%, stops not honoured",
     "moves": {"SPX": "-0.05", "NDX": "-0.07"}, "stops_hold": False},
    {"name": "squeeze: S&P +5%, Nasdaq +7%, stops not honoured",
     "moves": {"SPX": "0.05", "NDX": "0.07"}, "stops_hold": False},
]


def returns(closes):
    """Simple returns of a list of closes (exact decimals)."""
    c = [_d(v, "close") for v in closes]
    out = []
    for a, b in zip(c, c[1:]):
        if a <= 0:
            raise PortfolioError("a close at or below zero is not a price")
        out.append((b - a) / a)
    return out


def correlation_from_history(a, b, min_points=MIN_POINTS):
    """A correlation estimate from two VERIFIABLE historical close series.

    a, b: {"group": "NDX", "kind": "historical", "source": "databento GLBX.MDP3 ohlcv-1d",
           "symbol": "NQ", "closes": [[epoch, "21000.25"], ...]}
    Only timestamps present in both series are used. Refused: synthetic,
    simulated or unlabeled data, a missing source, fewer than min_points
    aligned returns. Returns a matrix entry {(g1, g2): {"rho", "n", "source", ...}}.
    """
    for s in (a, b):
        if s.get("kind") not in ACCEPTED_KINDS:
            raise PortfolioError("%s data is %r: only historical or recorded data can estimate a correlation "
                                 "(synthetic data never counts)" % (s.get("group"), s.get("kind")))
        if not s.get("source"):
            raise PortfolioError("%s data has no source: a correlation must be verifiable" % s.get("group"))
    if a["group"] == b["group"]:
        raise PortfolioError("a group is always correlated 1 with itself")
    ma = dict((int(t), v) for t, v in a["closes"])
    mb = dict((int(t), v) for t, v in b["closes"])
    common = sorted(set(ma) & set(mb))
    ra, rb = returns([ma[t] for t in common]), returns([mb[t] for t in common])
    if len(ra) < int(min_points):
        raise PortfolioError("only %d aligned returns, %d needed for an estimate" % (len(ra), int(min_points)))
    r = estimate_correlation(ra, rb)
    if r is None:
        raise PortfolioError("a flat series has no correlation")
    key = tuple(sorted((a["group"], b["group"])))
    return {key: {"rho": str(r), "n": len(ra), "from": common[0], "to": common[-1],
                  "source": "%s / %s" % (a["source"], b["source"]), "kind": "estimated"}}
