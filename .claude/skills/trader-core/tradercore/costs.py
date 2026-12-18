"""Trading costs per contract, item by item, with what is verified and what is not.

A cost block (one per root in an account's "costs") may give:

  commission_open        broker commission when the position opens (per contract)
  commission_close       broker commission when it closes
  exchange_fees_per_side exchange + clearing fees, per contract per side
  regulatory_fees_per_side  NFA or other regulatory fees, per contract per side
  spread_ticks           half the bid/ask spread paid on each market order, in ticks
  slippage_ticks         extra ticks assumed on a market or stop fill (each side)
  verified               a list of the keys checked against an official source,
                         or true when every key was checked
  source                 where they were checked (a URL or document name)

The older form {"commission_round_turn", "slippage_ticks"} is still read: the
commission is split in two equal halves and every key counts as UNVERIFIED.

round_turn() gives the dollars one contract costs in and out, and
`unverified`, the list of keys nobody has checked yet. Nothing is invented: a
key that is missing counts as zero AND is listed as unverified, so a report
can never present a missing fee as a known one.
"""

from decimal import Decimal

from . import contracts as C

KEYS = ("commission_open", "commission_close", "exchange_fees_per_side", "regulatory_fees_per_side",
        "spread_ticks", "slippage_ticks")
MONEY = ("commission_open", "commission_close", "exchange_fees_per_side", "regulatory_fees_per_side")


class CostError(ValueError):
    pass


def model(block, spec):
    """A cost block -> a normalised model (exact decimals, as strings)."""
    b = dict(block or {})
    legacy = "commission_round_turn" in b
    if legacy:
        half = C.dec(b["commission_round_turn"], "commission_round_turn") / 2
        b.setdefault("commission_open", str(half))
        b.setdefault("commission_close", str(half))
    out = {}
    for k in MONEY:
        v = C.dec(b.get(k, "0"), k)
        if v < 0:
            raise CostError("%s cannot be negative" % k)
        out[k] = v
    for k in ("spread_ticks", "slippage_ticks"):
        v = b.get(k, 0)
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise CostError("%s must be a whole number of ticks" % k)
        out[k] = v
    ver = b.get("verified", False)
    if ver is True and not legacy:
        checked = set(KEYS)
    elif isinstance(ver, list):
        checked = set(ver) & set(KEYS)
    else:
        checked = set()
    unverified = [k for k in KEYS if k not in checked]
    missing = [k for k in KEYS if k not in b]
    tv = spec.tick_value
    per_side_market = out["exchange_fees_per_side"] + out["regulatory_fees_per_side"]
    side_ticks = (out["spread_ticks"] + out["slippage_ticks"]) * tv
    open_usd = out["commission_open"] + per_side_market + (side_ticks if not legacy else Decimal(0))
    close_usd = out["commission_close"] + per_side_market + side_ticks
    return {
        "root": spec.root, "tick_value": str(tv),
        "commission_open": str(out["commission_open"]), "commission_close": str(out["commission_close"]),
        "market_fees_per_side": str(per_side_market), "spread_ticks": out["spread_ticks"],
        "slippage_ticks": out["slippage_ticks"],
        # legacy blocks keep the Phase 0 rule: slippage counted once, on the exit
        "open_usd": str(open_usd), "close_usd": str(close_usd), "round_turn_usd": str(open_usd + close_usd),
        "legacy_form": legacy, "unverified": unverified, "missing": missing,
        "source": b.get("source"),
    }


def round_turn(block, spec):
    return C.dec(model(block, spec)["round_turn_usd"], "round_turn")


def for_root(costs_cfg, root):
    costs_cfg = costs_cfg or {}
    return costs_cfg.get(root) or costs_cfg.get("default") or {}


def describe(m):
    """One line for a report, naming what is not verified."""
    line = "costs per contract: in $%s, out $%s (round turn $%s)" % (m["open_usd"], m["close_usd"], m["round_turn_usd"])
    if m["unverified"]:
        line += "; NOT VERIFIED: %s" % ", ".join(m["unverified"])
    return line
