"""Phase 2A: funded-account firm profiles, with nothing invented.

Every commercial condition is a field {"value", "source", "verified_on"}. A
value is accepted only with the page it was read from and the date it was
checked: a value without a source is an error, not a default. The profiles
shipped hold NO values: the firms' pages could not be read from this
environment, and conditions change often, so the user fills them from the
firm's own pages (or written answers from its support) before any use.

Priorities asked for, in order: cheap accounts, few restrictions, low costs,
technical compatibility. They are applied only to verified values:
  1. hard screens (any one false excludes the plan): automation allowed,
     the same trades on several of one's own accounts allowed (this system
     replicates one signal on three accounts), at least 3 accounts per person;
  2. cost to start three accounts (evaluation + activation, x3) plus the
     monthly fees for three accounts;
  3. restrictions: daily loss limit present, consistency rule, minimum days,
     news restrictions (fewer is better);
  4. round-turn commissions on a micro contract.
A plan with any of these fields still pending is listed as "not rankable",
with the list of what is missing. Nothing is ranked on guesses.
"""

import json
import os
from decimal import Decimal

FIRMS = (
    ("lucidflex", "Lucid Trading", "LucidFlex"),
    ("luciddirect", "Lucid Trading", "LucidDirect"),
    ("tradeify-growth", "Tradeify", "Tradeify Growth"),
    ("tradeify-lightning", "Tradeify", "Tradeify Lightning"),
    ("upcomers-futures", "Upcomers", "Upcomers Futures"),
    ("apex", "Apex Trader Funding", "Apex Trader Funding"),
    ("topstep", "Topstep", "Topstep"),
)

FIELDS = (
    # (name, group, kind)
    ("account_size_usd", "account", "money"),
    ("funding_model", "account", "text"),            # evaluation / direct (instant) funding
    ("evaluation_fee_usd", "cost", "money"),
    ("activation_fee_usd", "cost", "money"),
    ("monthly_fee_usd", "cost", "money"),
    ("reset_fee_usd", "cost", "money"),
    ("commission_round_turn_micro_usd", "cost", "money"),
    ("commission_round_turn_mini_usd", "cost", "money"),
    ("profit_target_usd", "rules", "money"),
    ("drawdown_type", "rules", "text"),              # trailing_eod / trailing_intraday / static
    ("drawdown_usd", "rules", "money"),
    ("drawdown_stops_trailing_at_usd", "rules", "money"),
    ("daily_loss_limit_usd", "rules", "money_or_none"),
    ("max_contracts_minis", "rules", "int"),
    ("max_contracts_micros", "rules", "int"),
    ("consistency_rule_pct", "rules", "money_or_none"),
    ("min_trading_days", "rules", "int"),
    ("news_trading_restricted", "rules", "bool"),
    ("payout_min_days", "payout", "int"),
    ("payout_min_winning_days", "payout", "int"),
    ("payout_winning_day_min_usd", "payout", "money_or_none"),
    ("payout_buffer_usd", "payout", "money_or_none"),
    ("payout_profit_split_pct", "payout", "money"),
    ("payout_max_usd", "payout", "money_or_none"),
    ("payout_frequency", "payout", "text"),
    ("automation_allowed", "tech", "bool"),
    ("copy_trading_own_accounts_allowed", "tech", "bool"),
    ("max_accounts_per_person", "tech", "int"),
    ("platforms", "tech", "list"),
)
FIELD_NAMES = tuple(f[0] for f in FIELDS)
SCREENS = ("automation_allowed", "copy_trading_own_accounts_allowed", "max_accounts_per_person")
RANK_FIELDS = ("evaluation_fee_usd", "activation_fee_usd", "monthly_fee_usd", "daily_loss_limit_usd",
               "consistency_rule_pct", "min_trading_days", "news_trading_restricted",
               "commission_round_turn_micro_usd") + SCREENS
RULE_FIELDS = ("account_size_usd", "drawdown_type", "drawdown_usd", "drawdown_stops_trailing_at_usd",
               "daily_loss_limit_usd", "max_contracts_micros", "max_contracts_minis")
PAYOUT_FIELDS = ("profit_target_usd", "payout_min_days", "payout_min_winning_days", "payout_winning_day_min_usd",
                 "payout_buffer_usd", "consistency_rule_pct", "payout_profit_split_pct")
DRAWDOWN_TYPES = ("trailing_eod", "trailing_intraday", "static")
ACCOUNTS = 3


class FirmError(ValueError):
    pass


def blank(key, firm, plan):
    return {
        "_read_me": "Funded-account profile for %s (%s), $50,000 account. EVERY value is pending: fill each field "
                    "from the firm's own current page, with that page's address in source and the date in "
                    "verified_on. A value without a source is refused. Simulation only: nothing here buys, "
                    "opens or connects an account." % (plan, firm),
        "schema": "tradercore.firm/1",
        "key": key, "firm": firm, "plan": plan,
        "status": "unverified",
        "official_site": {"value": None, "source": None, "verified_on": None},
        "fields": dict((n, {"value": None, "source": None, "verified_on": None}) for n in FIELD_NAMES),
    }


def _num(v, what):
    try:
        return Decimal(str(v))
    except Exception:
        raise FirmError("%s: %r is not a number" % (what, v))


def validate(doc):
    if doc.get("schema") != "tradercore.firm/1":
        raise FirmError("not a firm profile")
    fields = doc.get("fields") or {}
    missing = [n for n in FIELD_NAMES if n not in fields]
    if missing:
        raise FirmError("%s: fields missing: %s" % (doc.get("plan"), ", ".join(missing)))
    kinds = dict((n, k) for n, _, k in FIELDS)
    for n, f in fields.items():
        if n not in kinds:
            raise FirmError("%s: unknown field %s" % (doc.get("plan"), n))
        if not isinstance(f, dict) or "value" not in f:
            raise FirmError("%s: field %s must be {value, source, verified_on}" % (doc.get("plan"), n))
        if f["value"] is None:
            continue
        if not f.get("source") or not f.get("verified_on"):
            raise FirmError("%s: %s has a value without a source and a date: values are never assumed"
                            % (doc.get("plan"), n))
        k, v = kinds[n], f["value"]
        if k in ("money", "money_or_none") and v != "none":
            _num(v, n)
        elif k == "int" and not isinstance(v, int):
            raise FirmError("%s: %s must be an integer" % (doc.get("plan"), n))
        elif k == "bool" and not isinstance(v, bool):
            raise FirmError("%s: %s must be true or false" % (doc.get("plan"), n))
        elif k == "list" and not isinstance(v, list):
            raise FirmError("%s: %s must be a list" % (doc.get("plan"), n))
        if n == "drawdown_type" and v not in DRAWDOWN_TYPES:
            raise FirmError("%s: drawdown_type must be one of %s" % (doc.get("plan"), ", ".join(DRAWDOWN_TYPES)))
    if doc.get("status") == "verified" and pending(doc):
        raise FirmError("%s says verified but has pending fields" % doc.get("plan"))
    return doc


def value(doc, name):
    return doc["fields"][name]["value"]


def pending(doc, names=FIELD_NAMES):
    return [n for n in names if doc["fields"][n]["value"] is None]


def screen(doc):
    """-> (passed: True / False / None for unknown, reasons)."""
    why, unknown = [], []
    for n in SCREENS:
        v = value(doc, n)
        if v is None:
            unknown.append(n)
        elif n == "max_accounts_per_person":
            if v < ACCOUNTS:
                why.append("allows %d accounts per person, %d are needed" % (v, ACCOUNTS))
        elif v is not True:
            why.append("%s is false" % n)
    if why:
        return False, why
    if unknown:
        return None, ["pending: %s" % ", ".join(unknown)]
    return True, []


def _money(doc, n):
    v = value(doc, n)
    return Decimal(0) if v == "none" else _num(v, n)


def start_cost(doc, accounts=ACCOUNTS):
    """Evaluation + activation for `accounts` accounts, and their monthly fees; None if pending."""
    names = ("evaluation_fee_usd", "activation_fee_usd", "monthly_fee_usd")
    if pending(doc, names):
        return None
    return {"to_start_usd": str((_money(doc, names[0]) + _money(doc, names[1])) * accounts),
            "monthly_usd": str(_money(doc, names[2]) * accounts), "accounts": accounts}


def restrictions(doc):
    n = 0
    if value(doc, "daily_loss_limit_usd") not in ("none", None):
        n += 1
    if value(doc, "consistency_rule_pct") not in ("none", None):
        n += 1
    if (value(doc, "min_trading_days") or 0) > 0:
        n += 1
    if value(doc, "news_trading_restricted"):
        n += 1
    return n


def rank(docs):
    """-> {"ranked": [...], "excluded": [...], "not_rankable": [...]}; only verified values used."""
    ranked, excluded, open_ = [], [], []
    for d in docs:
        validate(d)
        ok, why = screen(d)
        if ok is False:
            excluded.append({"plan": d["plan"], "why": why})
            continue
        miss = pending(d, RANK_FIELDS)
        if miss:
            open_.append({"plan": d["plan"], "pending": miss})
            continue
        c = start_cost(d)
        ranked.append({"plan": d["plan"], "to_start_usd": c["to_start_usd"], "monthly_usd": c["monthly_usd"],
                       "restrictions": restrictions(d),
                       "commission_rt_micro_usd": value(d, "commission_round_turn_micro_usd"),
                       "platforms": value(d, "platforms")})
    ranked.sort(key=lambda r: (Decimal(r["to_start_usd"]) + Decimal(r["monthly_usd"]), r["restrictions"],
                               Decimal(str(r["commission_rt_micro_usd"])), r["plan"]))
    return {"ranked": ranked, "excluded": excluded, "not_rankable": open_,
            "criteria": "screens, then cost to start 3 accounts + 3 monthly fees, then restrictions, then "
                        "micro commissions; verified values only"}


def to_rules(doc, base_rules):
    """Account rules for tradercore.risk from a firm profile, on top of the
    user's own internal limits (base_rules). Refused while a rule is pending."""
    validate(doc)
    miss = pending(doc, RULE_FIELDS)
    if miss:
        raise FirmError("%s cannot become account rules: pending %s" % (doc["plan"], ", ".join(miss)))
    r = json.loads(json.dumps(base_rules))
    r["starting_balance"] = str(value(doc, "account_size_usd"))
    r["drawdown"] = {"type": value(doc, "drawdown_type"), "amount": str(value(doc, "drawdown_usd")),
                     "lock_at": str(value(doc, "drawdown_stops_trailing_at_usd"))}
    dl = value(doc, "daily_loss_limit_usd")
    firm_daily = None if dl == "none" else _num(dl, "daily")
    own = base_rules.get("daily_loss_limit")
    if firm_daily is not None and (own is None or firm_daily < _num(own, "own daily")):
        r["daily_loss_limit"] = str(firm_daily)       # the tighter of the firm's and the user's
    caps = r.setdefault("max_contracts", {})
    for root, n in (("MNQ", "max_contracts_micros"), ("MES", "max_contracts_micros"),
                    ("NQ", "max_contracts_minis"), ("ES", "max_contracts_minis")):
        caps[root] = min(int(caps.get(root, value(doc, n))), int(value(doc, n)))
    r["firm"] = {"plan": doc["plan"], "key": doc["key"]}
    return r


def payout_rules(doc):
    """The payout conditions for the statistics engine, or None while pending."""
    if pending(doc, PAYOUT_FIELDS):
        return None

    def m(n):
        v = value(doc, n)
        return None if v == "none" else str(v)
    return {"profit_target_usd": m("profit_target_usd"), "min_trading_days": value(doc, "payout_min_days"),
            "min_winning_days": value(doc, "payout_min_winning_days"),
            "winning_day_min_usd": m("payout_winning_day_min_usd"), "buffer_usd": m("payout_buffer_usd"),
            "consistency_max_day_pct": m("consistency_rule_pct"), "split_pct": m("payout_profit_split_pct")}


def replacement_fee(doc):
    """What replacing one lost account costs (evaluation + activation), or None."""
    if pending(doc, ("evaluation_fee_usd", "activation_fee_usd")):
        return None
    return str(_money(doc, "evaluation_fee_usd") + _money(doc, "activation_fee_usd"))


def load_dir(folder):
    out = []
    for name in sorted(os.listdir(folder)):
        if name.endswith(".firm.json"):
            with open(os.path.join(folder, name)) as fh:
                out.append(validate(json.load(fh)))
    return out
