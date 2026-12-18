"""Phase 1.1: configurable profiles of direct-funding firms.

A profile (trader-prop/profiles/*.json, schema tradercore.profile/1) holds a
firm's conditions: drawdown (static, end-of-day or intraday trailing), daily
loss limit, contract limits, consistency rule, news restrictions, automation,
overnight holding and payout conditions.

NO FIRM'S CONDITIONS ARE WRITTEN IN THIS REPOSITORY. The template has every
value null. A null is "unknown" and is always read the safe way:

  unknown drawdown / account size / contracts  -> the profile cannot size a trade
  unknown news restriction                     -> treated as restricted (no entries
                                                  around events the user lists)
  unknown automation                           -> NOT allowed: a person decides
  unknown consistency rule                     -> reported, never assumed met
  unknown payout condition                     -> not eligible, says which is missing

A profile with verified false can be used in simulation, and every output
says UNVERIFIED next to it.
"""

import copy
from decimal import Decimal

from . import contracts as C
from . import risk as R

SCHEMA = "tradercore.profile/1"
ROOTS = ("MNQ", "MES", "NQ", "ES")
DD_TYPES = ("static", "trailing_eod", "trailing_intraday")
UNKNOWN_NEWS_WINDOW_MIN = 30     # OUR conservative choice when the firm's window is unknown, not a firm's rule


class ProfileError(ValueError):
    pass


def _d(v, what):
    return C.dec(v, what)


def _clean(d):
    return {k: v for k, v in (d or {}).items() if not str(k).startswith("_")}


def unknowns(p):
    """Dotted names of every condition still null."""
    out = []

    def walk(prefix, obj):
        for k, v in sorted(_clean(obj).items()):
            name = prefix + k
            if isinstance(v, dict):
                walk(name + ".", v)
            elif v is None or v == []:
                out.append(name)
    walk("", {k: v for k, v in p.items() if k not in ("schema", "model", "verified", "verified_on", "sources")})
    return out


def validate(p):
    if p.get("schema") != SCHEMA:
        raise ProfileError("not a %s profile" % SCHEMA)
    if p.get("verified") is True:
        if not p.get("sources") or not p.get("verified_on"):
            raise ProfileError("a verified profile needs the official pages in sources and verified_on")
        if not p.get("firm"):
            raise ProfileError("a verified profile names its firm")
    dd = _clean(p.get("drawdown"))
    if dd.get("type") is not None and dd["type"] not in DD_TYPES:
        raise ProfileError("drawdown.type must be one of %s" % ", ".join(DD_TYPES))
    for k in ("amount_usd", "stops_trailing_at_usd"):
        if dd.get(k) is not None and _d(dd[k], k) <= 0:
            raise ProfileError("drawdown.%s must be above 0" % k)
    dl = _clean(p.get("daily_loss_limit"))
    if dl.get("kind") is not None and dl["kind"] not in ("hard", "soft"):
        raise ProfileError("daily_loss_limit.kind must be hard or soft")
    for r, v in _clean(p.get("max_contracts")).items():
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 0):
            raise ProfileError("max_contracts.%s must be a whole number" % r)
    cons = _clean(p.get("consistency"))
    if cons.get("max_day_share_pct") is not None:
        x = _d(cons["max_day_share_pct"], "max_day_share_pct")
        if not Decimal(0) < x <= Decimal(100):
            raise ProfileError("consistency.max_day_share_pct must be in (0, 100]")
    return {"verified": p.get("verified") is True, "unknown": unknowns(p)}


def to_rules(p, account_id):
    """Account rules for tradercore.risk from a profile. Refuses while any
    condition needed for sizing is unknown: nothing is filled in by guess."""
    v = validate(p)
    dd = _clean(p.get("drawdown"))
    need = []
    if p.get("account_size_usd") is None:
        need.append("account_size_usd")
    if dd.get("type") is None:
        need.append("drawdown.type")
    if dd.get("amount_usd") is None:
        need.append("drawdown.amount_usd")
    mc = _clean(p.get("max_contracts"))
    if not any(mc.get(r) is not None for r in ROOTS):
        need.append("max_contracts")
    if need:
        raise ProfileError("the profile cannot size trades until these are filled from the firm's rules: %s"
                           % ", ".join(need))
    rules = {
        "id": account_id, "label": "%s %s%s" % (p.get("firm"), p.get("plan") or "",
                                                "" if v["verified"] else " (UNVERIFIED profile)"),
        "model": "direct", "starting_balance": str(p["account_size_usd"]),
        "drawdown": {"type": dd["type"], "amount": str(dd["amount_usd"])},
        "daily_loss_limit": None, "allowed_assets": ["future"],
        "max_contracts": {r: int(mc[r]) if mc.get(r) is not None else 0 for r in ROOTS},
        "risk_policy": {"max_risk_pct_of_buffer": "10", "max_risk_usd_per_trade": "200",
                        "safety_margin_pct": "20", "max_trade_share_pct": "50"},
        "profile_verified": v["verified"], "profile_unknown": v["unknown"],
    }
    if dd.get("stops_trailing_at_usd") is not None:
        rules["drawdown"]["lock_at"] = str(dd["stops_trailing_at_usd"])
    dl = _clean(p.get("daily_loss_limit"))
    if dl.get("amount_usd") is not None:
        rules["daily_loss_limit"] = str(dl["amount_usd"])
    R.validate_rules(rules)
    return rules


def consistency(p, day_pnls):
    """Largest winning day as a share of total profit, against the rule."""
    rule = _clean(p.get("consistency")).get("max_day_share_pct")
    pn = [_d(x, "pnl") for x in day_pnls]
    total = sum(pn, Decimal(0))
    best = max(pn) if pn else Decimal(0)
    share = (best * 100 / total).quantize(Decimal("0.01")) if total > 0 and best > 0 else None
    if rule is None:
        return {"rule": None, "share_pct": None if share is None else str(share), "met": None,
                "note": "consistency rule unknown: not assumed met"}
    met = share is not None and share <= _d(rule, "rule")
    return {"rule": str(rule), "share_pct": None if share is None else str(share), "met": met,
            "note": "largest day %s%% of total profit, limit %s%%" % (share, rule) if share is not None
            else "no profit yet"}


def news_block(p, now_epoch, events):
    """events: [{"at": epoch, "name": "..."}] the USER lists (from an official
    calendar). Returns the reason entries are blocked now, or None."""
    n = _clean(p.get("news"))
    if n.get("restricted") is False:
        return None
    before = n.get("minutes_before")
    after = n.get("minutes_after")
    unknown = n.get("restricted") is None or before is None or after is None
    b = int(before) if before is not None else UNKNOWN_NEWS_WINDOW_MIN
    a = int(after) if after is not None else UNKNOWN_NEWS_WINDOW_MIN
    for ev in events or []:
        t = int(ev["at"])
        if t - b * 60 <= int(now_epoch) <= t + a * 60:
            return "news: %s at %s, entries blocked %d min before to %d min after%s" % (
                ev.get("name", "event"), t, b, a, " (firm's rule unknown: conservative window)" if unknown else "")
    return None


def automation_allowed(p):
    a = _clean(p.get("automation")).get("allowed")
    if a is True:
        return True, _clean(p.get("automation")).get("conditions")
    return False, "automation not allowed" if a is False else "automation unknown: treated as not allowed"


def payout_eligibility(p, state, day_pnls):
    """Whether a payout request would meet the profile's conditions."""
    pay = _clean(p.get("payouts"))
    missing = [k for k in ("min_trading_days", "min_balance_above_start_usd") if pay.get(k) is None]
    reasons = []
    pn = [_d(x, "pnl") for x in day_pnls]
    if pay.get("min_trading_days") is not None and len(pn) < int(pay["min_trading_days"]):
        reasons.append("%d trading day(s), %d needed" % (len(pn), int(pay["min_trading_days"])))
    if pay.get("min_profitable_days") is not None:
        floor = _d(pay.get("min_profit_day_usd") or "0.01", "min_profit_day_usd")
        good = sum(1 for x in pn if x >= floor)
        if good < int(pay["min_profitable_days"]):
            reasons.append("%d day(s) at or over $%s, %d needed" % (good, floor, int(pay["min_profitable_days"])))
    if pay.get("min_balance_above_start_usd") is not None and p.get("account_size_usd") is not None:
        need = _d(p["account_size_usd"], "size") + _d(pay["min_balance_above_start_usd"], "min_balance")
        if _d(state["balance"], "balance") < need:
            reasons.append("balance $%s under $%s" % (state["balance"], need))
    cons = consistency(p, day_pnls)
    applies = _clean(p.get("consistency")).get("applies_to")
    if cons["met"] is False and applies in ("payout", "always"):
        reasons.append("consistency: %s" % cons["note"])
    if cons["met"] is None:
        missing.append("consistency")
    return {"eligible": not reasons and not missing, "reasons": reasons, "unknown": missing,
            "verified": p.get("verified") is True, "simulation": True}


def template():
    import json
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "trader-prop", "profiles",
                        "direct-funding.template.json")
    with open(path, encoding="utf-8") as fh:
        return copy.deepcopy(json.load(fh))
