"""Phase 2A: performance statistics for the profile comparison.

Money figures are exact Decimals. Sharpe and Sortino are ratios of floats,
shown with three decimals, and only informative:
  * daily return = the day's net P&L / the nominal starting balance;
  * Sharpe  = mean(daily) / sample stdev(daily) x sqrt(252), risk-free rate 0;
  * Sortino = mean(daily) / downside deviation x sqrt(252), where the
    downside deviation is sqrt(mean(min(0, r)^2)) over ALL days.
Days without a trade count as 0 % days only if they are in the input.

Profit factor = gross winning P&L / |gross losing P&L| (None with no loss).
Expectancy = mean net P&L per trade taken, costs included.

Payout model (generic; every parameter comes from a VERIFIED firm profile,
tradercore.firms.payout_rules, never from a default): at a day's close a
payout is possible when
  profit >= profit_target_usd and profit >= buffer_usd (if any),
  trading days >= min_trading_days,
  winning days (day P&L >= winning_day_min_usd) >= min_winning_days,
  and the best day is <= consistency_max_day_pct % of the profit (if any).
"""

import math
from decimal import Decimal

DAYS_PER_YEAR = 252


def _f3(x):
    return None if x is None else "%.3f" % x


def streaks(pnls):
    """Lengths of every losing streak (a trade with P&L <= 0 is a loss)."""
    out, cur = [], 0
    for p in pnls:
        if p <= 0:
            cur += 1
        elif cur:
            out.append(cur)
            cur = 0
    if cur:
        out.append(cur)
    return out


def sharpe_sortino(day_pnls, balance):
    if len(day_pnls) < 2:
        return None, None
    r = [float(p) / float(balance) for p in day_pnls]
    mean = sum(r) / len(r)
    var = sum((x - mean) ** 2 for x in r) / (len(r) - 1)
    sd = math.sqrt(var)
    down = math.sqrt(sum(min(0.0, x) ** 2 for x in r) / len(r))
    k = math.sqrt(DAYS_PER_YEAR)
    return (mean / sd * k if sd > 0 else None), (mean / down * k if down > 0 else None)


def summary(trade_pnls, day_pnls, balance):
    n = len(trade_pnls)
    wins = [p for p in trade_pnls if p > 0]
    losses = [p for p in trade_pnls if p <= 0]
    gw = sum(wins, Decimal(0))
    gl = sum(losses, Decimal(0))
    st = streaks(trade_pnls)
    sh, so = sharpe_sortino(day_pnls, balance)
    q = Decimal("0.01")
    dist = {}
    for s in st:
        dist[str(s)] = dist.get(str(s), 0) + 1
    return {
        "trades": n,
        "expectancy_usd": str((sum(trade_pnls, Decimal(0)) / n).quantize(q)) if n else None,
        "win_rate_pct": str((Decimal(len(wins)) * 100 / n).quantize(Decimal("0.1"))) if n else None,
        "avg_win_usd": str((gw / len(wins)).quantize(q)) if wins else None,
        "avg_loss_usd": str((gl / len(losses)).quantize(q)) if losses else None,
        "profit_factor": str((gw / -gl).quantize(Decimal("0.001"))) if gl < 0 else None,
        "sharpe_annual": _f3(sh), "sortino_annual": _f3(so),
        "worst_losing_streak": max(st) if st else 0,
        "losing_streaks": dict(sorted(dist.items(), key=lambda kv: int(kv[0]))),
        "days": len(day_pnls),
    }


class PayoutTracker(object):
    """Fed one closed day at a time; says on which day a payout first became possible."""

    def __init__(self, rules, start):
        self.r = rules
        self.start = Decimal(str(start))
        self.days = self.winning = 0
        self.best = Decimal(0)
        self.reached_on_day = None

    def close_day(self, day_pnl, balance, traded=True):
        if self.reached_on_day is not None:
            return True
        r = self.r
        if traded:
            self.days += 1
        wmin = r.get("winning_day_min_usd")
        if traded and day_pnl > 0 and (wmin is None or day_pnl >= Decimal(wmin)):
            self.winning += 1
        self.best = max(self.best, day_pnl)
        profit = Decimal(str(balance)) - self.start
        ok = profit >= Decimal(r["profit_target_usd"]) and profit > 0
        if r.get("buffer_usd") is not None:
            ok = ok and profit >= Decimal(r["buffer_usd"])
        ok = ok and self.days >= int(r.get("min_trading_days") or 0)
        ok = ok and self.winning >= int(r.get("min_winning_days") or 0)
        if r.get("consistency_max_day_pct") is not None and ok:
            ok = self.best * 100 <= Decimal(r["consistency_max_day_pct"]) * profit
        if ok:
            self.reached_on_day = self.days
        return ok
