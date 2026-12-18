"""Phase 1.1: what has been checked against official documents, and what not.

Every fact the futures tools rely on is listed here with its status:

  verified  checked against the official page named in `source`, on `checked_on`
  pending   written from public knowledge, NOT yet checked against the
            official page; the tools work in simulation and say so
  convention  a market habit, not an exchange rule (no official page can
            verify it; it is a choice)

As of this phase NOTHING is verified: the CME Group site (www.cmegroup.com)
cannot be reached from the environment these tools were built in, and no
value was filled in from memory as if it had been checked. To verify a fact,
open its page, compare, then set status "verified", checked_on and the exact
URL. A fact that turns out different is fixed in contracts.py / session.py
first, with a test.
"""

FACTS = {
    "spec.MES": {"status": "pending", "value": "tick 0.25 index points = $1.25; $5 x index",
                 "check": "https://www.cmegroup.com/markets/equities/sp/micro-e-mini-sandp-500.contractSpecs.html"},
    "spec.MNQ": {"status": "pending", "value": "tick 0.25 index points = $0.50; $2 x index",
                 "check": "https://www.cmegroup.com/markets/equities/nasdaq/micro-e-mini-nasdaq-100.contractSpecs.html"},
    "spec.ES": {"status": "pending", "value": "tick 0.25 index points = $12.50; $50 x index",
                "check": "https://www.cmegroup.com/markets/equities/sp/e-mini-sandp500.contractSpecs.html"},
    "spec.NQ": {"status": "pending", "value": "tick 0.25 index points = $5.00; $20 x index",
                "check": "https://www.cmegroup.com/markets/equities/nasdaq/e-mini-nasdaq-100.contractSpecs.html"},
    "months": {"status": "pending", "value": "March, June, September, December (H M U Z)",
               "check": "https://www.cmegroup.com/markets/equities/nasdaq/micro-e-mini-nasdaq-100.contractSpecs.html "
                        "and the other three contractSpecs pages (Listed Contracts)"},
    "expiry": {"status": "pending", "value": "trading terminates 9:30 a.m. ET on the 3rd Friday of the contract month",
               "check": "https://www.cmegroup.com/markets/equities/nasdaq/micro-e-mini-nasdaq-100.contractSpecs.html "
                         "and the other three contractSpecs pages (Termination of Trading)"},
    "roll": {"status": "convention", "value": "roll 8 calendar days before expiry (second Thursday)",
             "check": "not an exchange rule; CME publishes roll dates for its indexes, compare with "
                      "https://www.cmegroup.com/trading/equity-index/rolldates.html"},
    "hours.globex": {"status": "pending", "value": "Sunday 6:00 p.m. to Friday 5:00 p.m. ET, daily halt 5:00-6:00 p.m. ET",
                     "check": "https://www.cmegroup.com/trading-hours.html"},
    "hours.holidays": {"status": "pending", "value": "NOT KNOWN: every NYSE holiday and early close is refused "
                                                     "(holiday_unverified) until CME's holiday schedule is checked",
                       "check": "https://www.cmegroup.com/tools-information/holiday-calendar.html"},
    "fees.exchange": {"status": "pending", "value": "placeholders in accounts.json costs (verified: false)",
                      "check": "https://www.cmegroup.com/company/clearing-fees.html"},
    "fees.nfa": {"status": "pending", "value": "placeholder regulatory_fees_per_side",
                 "check": "https://www.nfa.futures.org/ (assessment fee per side)"},
    "fees.commission": {"status": "pending", "value": "depends on the firm or broker: not known",
                        "check": "the funding firm's or broker's own fee page"},
    "price_limits": {"status": "pending", "value": "not modelled: execsim's 'limit move' is a stress scenario, "
                                                   "not CME's price-limit rule",
                     "check": "https://www.cmegroup.com/trading/equity-index/price-limit-guide.html"},
}

# Values the USER supplied as an external reference on 2026-12-18 (not read from
# CME's pages here). Matching them is a cross-check, not a verification: the
# status of each spec stays "pending" until someone reads the official page.
USER_REFERENCE = {
    "date": "2026-12-18",
    "source": "values given by the user in the chat, said to be CME's single-contract specs",
    "specs": {"MNQ": {"multiplier": "2", "tick": "0.25", "tick_value": "0.50"},
              "MES": {"multiplier": "5", "tick": "0.25", "tick_value": "1.25"},
              "NQ": {"multiplier": "20", "tick": "0.25", "tick_value": "5.00"},
              "ES": {"multiplier": "50", "tick": "0.25", "tick_value": "12.50"}},
}

STATUSES = ("verified", "pending", "convention")


def compare_reference(specs):
    """specs: {root: Spec}. -> rows {root, field, system, reference, match}."""
    from decimal import Decimal
    rows = []
    for root, ref in sorted(USER_REFERENCE["specs"].items()):
        sp = specs[root]
        system = {"multiplier": sp.point_value, "tick": sp.tick_size, "tick_value": sp.tick_value}
        for field in ("multiplier", "tick", "tick_value"):
            rows.append({"root": root, "field": field, "system": str(system[field]), "reference": ref[field],
                         "match": Decimal(str(system[field])) == Decimal(ref[field])})
        rows.append({"root": root, "field": "tick x multiplier", "system": str(sp.tick_size * sp.point_value),
                     "reference": ref["tick_value"],
                     "match": sp.tick_size * sp.point_value == Decimal(ref["tick_value"])})
    return rows


def pending():
    return sorted(k for k, v in FACTS.items() if v["status"] == "pending")


def status(key):
    return FACTS[key]["status"]


def report():
    rows = []
    for k in sorted(FACTS):
        f = FACTS[k]
        if f["status"] not in STATUSES:
            raise ValueError("bad status for %s" % k)
        rows.append("%-16s %-10s %s  [check: %s]" % (k, f["status"].upper(), f["value"], f["check"]))
    return rows
