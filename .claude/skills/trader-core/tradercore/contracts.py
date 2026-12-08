"""Futures contract specs and exact tick arithmetic.

Every price and money value is a decimal.Decimal. Prices must sit on the
contract's tick grid: anything else is refused, never silently rounded, unless
the caller asks for an explicit rounding direction.

Specs (CME Group contract specifications):

  MES  Micro E-mini S&P 500     tick 0.25 x $5  per point = $1.25 a tick
  MNQ  Micro E-mini Nasdaq-100  tick 0.25 x $2  per point = $0.50 a tick
  ES   E-mini S&P 500           tick 0.25 x $50 per point = $12.50 a tick
  NQ   E-mini Nasdaq-100        tick 0.25 x $20 per point = $5.00 a tick

Equity-index futures list March, June, September and December (H, M, U, Z).
The last trading day is the third Friday of the contract month. The roll
convention used here is the common one for these contracts: volume moves to
the next quarter on the second Thursday of the contract month (eight calendar
days before expiry). Check expiry and roll dates against CME before relying on
them with real money.
"""

import datetime
import re
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, InvalidOperation

MONTH_CODES = "FGHJKMNQUVXZ"   # January .. December
CODE_OF_MONTH = {i + 1: c for i, c in enumerate(MONTH_CODES)}
MONTH_OF_CODE = {c: i + 1 for i, c in enumerate(MONTH_CODES)}


class ContractError(ValueError):
    pass


class Spec(object):
    __slots__ = ("root", "name", "exchange", "tick_size", "point_value", "months", "kind",
                 "micro_of", "micro_ratio", "priority")

    def __init__(self, root, name, exchange, tick_size, point_value, months, kind,
                 micro_of=None, micro_ratio=1, priority=False):
        self.root = root
        self.name = name
        self.exchange = exchange
        self.tick_size = Decimal(tick_size)
        self.point_value = Decimal(point_value)
        self.months = months
        self.kind = kind
        self.micro_of = micro_of
        self.micro_ratio = micro_ratio
        self.priority = priority

    @property
    def tick_value(self):
        return self.tick_size * self.point_value

    def as_dict(self):
        return {
            "root": self.root, "name": self.name, "exchange": self.exchange,
            "tick_size": str(self.tick_size), "point_value": str(self.point_value),
            "tick_value": str(self.tick_value), "months": self.months, "kind": self.kind,
            "micro_of": self.micro_of, "micro_ratio": self.micro_ratio, "priority": self.priority,
        }


SPECS = {
    "MES": Spec("MES", "Micro E-mini S&P 500", "CME", "0.25", "5", "HMUZ", "equity_index",
                micro_of="ES", micro_ratio=10, priority=True),
    "MNQ": Spec("MNQ", "Micro E-mini Nasdaq-100", "CME", "0.25", "2", "HMUZ", "equity_index",
                micro_of="NQ", micro_ratio=10, priority=True),
    "ES": Spec("ES", "E-mini S&P 500", "CME", "0.25", "50", "HMUZ", "equity_index"),
    "NQ": Spec("NQ", "E-mini Nasdaq-100", "CME", "0.25", "20", "HMUZ", "equity_index"),
}
PRIORITY = ("MNQ", "MES")

# A US stock: one share, priced in cents. Used only so the same risk code can
# size a stock trade; the stock skills keep their own rules.
STOCK = Spec("STOCK", "US stock (per share)", "US", "0.01", "1", "", "equity")

_CONTRACT = re.compile(r"^/?([A-Z]{1,3}?)([FGHJKMNQUVXZ])(\d{1,4})$")
_ROOT_ONLY = re.compile(r"^/?([A-Z]{1,3})(=F)?$")


def dec(value, what="value"):
    """Decimal from a str/int/Decimal. Floats are refused: 0.1 is not exact."""
    if isinstance(value, Decimal):
        d = value
    elif isinstance(value, bool) or isinstance(value, float):
        raise ContractError("%s must be given as a string or integer, not %r" % (what, value))
    else:
        try:
            d = Decimal(str(value).strip())
        except (InvalidOperation, ValueError):
            raise ContractError("%s is not a number: %r" % (what, value))
    if not d.is_finite():
        raise ContractError("%s is not finite: %r" % (what, value))
    return d


def third_friday(year, month):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(4 - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=2)


def expiry(year, month):
    """Last trading day of an equity-index contract: the third Friday."""
    return third_friday(year, month)


def roll_date(year, month):
    """First day the next contract is the front one: expiry minus 8 days (a Thursday)."""
    return expiry(year, month) - datetime.timedelta(days=8)


class Contract(object):
    __slots__ = ("spec", "year", "month")

    def __init__(self, spec, year, month):
        self.spec = spec
        self.year = year
        self.month = month

    @property
    def code(self):
        return "%s%s%02d" % (self.spec.root, CODE_OF_MONTH[self.month], self.year % 100)

    @property
    def expiry(self):
        return expiry(self.year, self.month)

    @property
    def roll_date(self):
        return roll_date(self.year, self.month)

    def as_dict(self):
        return {"code": self.code, "root": self.spec.root, "year": self.year, "month": self.month,
                "expiry": self.expiry.isoformat(), "roll_date": self.roll_date.isoformat()}


def get_spec(symbol):
    """Spec for a root or a contract code: MES, /MES, MES=F, MESZ6, MESZ26, MESZ2026."""
    s = (symbol or "").strip().upper()
    m = _ROOT_ONLY.match(s)
    if m and m.group(1) in SPECS:
        return SPECS[m.group(1)]
    m = _CONTRACT.match(s)
    if m and m.group(1) in SPECS:
        return SPECS[m.group(1)]
    raise ContractError("unknown futures symbol %r (known: %s)" % (symbol, ", ".join(sorted(SPECS))))


def parse_contract(code, today):
    """A Contract from MESZ26 / MESZ2026 / MESZ6. A one-digit year is the first
    year >= today's year ending in that digit (so MESZ6 on 2026-12-08 is 2026)."""
    s = (code or "").strip().upper().lstrip("/")
    m = _CONTRACT.match(s)
    if not m or m.group(1) not in SPECS:
        raise ContractError("not a contract code: %r (example: MESZ26)" % code)
    spec = SPECS[m.group(1)]
    month = MONTH_OF_CODE[m.group(2)]
    if spec.months and m.group(2) not in spec.months:
        raise ContractError("%s does not list %s contracts (it lists %s)" % (spec.root, m.group(2), spec.months))
    y = m.group(3)
    if len(y) == 4:
        year = int(y)
    elif len(y) == 2:
        year = 2000 + int(y)
    elif len(y) == 1:
        year = today.year - today.year % 10 + int(y)
        if year < today.year:
            year += 10
    else:
        raise ContractError("year in %r must have 1, 2 or 4 digits" % code)
    return Contract(spec, year, month)


def front_contract(symbol, day):
    """The contract most volume trades in on `day` (a date), by the roll rule."""
    spec = get_spec(symbol)
    year = day.year
    for _ in range(3):
        for code in spec.months:
            month = MONTH_OF_CODE[code]
            c = Contract(spec, year, month)
            if day < c.roll_date:
                return c
        year += 1
    raise ContractError("no front contract found for %s on %s" % (symbol, day))


# ---------------------------------------------------------------- tick math

def is_on_tick(price, spec):
    p = dec(price, "price")
    return (p / spec.tick_size) == (p / spec.tick_size).to_integral_value()


def require_on_tick(price, spec, what="price"):
    p = dec(price, what)
    if p <= 0:
        raise ContractError("%s must be above zero: %s" % (what, p))
    if not is_on_tick(p, spec):
        raise ContractError("%s %s is not on the %s tick grid (%s)" % (what, p, spec.root, spec.tick_size))
    return p


def round_to_tick(price, spec, mode):
    """Round to the grid in an explicit direction: 'down', 'up' or 'nearest' (half up)."""
    p = dec(price, "price")
    q = p / spec.tick_size
    rounding = {"down": ROUND_FLOOR, "up": ROUND_CEILING, "nearest": ROUND_HALF_UP}.get(mode)
    if rounding is None:
        raise ContractError("rounding mode must be down, up or nearest, not %r" % mode)
    return q.quantize(Decimal(1), rounding=rounding) * spec.tick_size


def conservative_stop(price, spec, side):
    """Round a stop so the risk can only look larger: a long's stop goes down, a short's up."""
    return round_to_tick(price, spec, "down" if side == "buy" else "up")


def conservative_target(price, spec, side):
    """Round a target so the reward can only look smaller: a long's goes down, a short's up."""
    return round_to_tick(price, spec, "down" if side == "buy" else "up")


def ticks_between(a, b, spec):
    """Whole ticks from a to b (absolute). Both prices must be on the grid."""
    pa = require_on_tick(a, spec, "price")
    pb = require_on_tick(b, spec, "price")
    return int(abs(pa - pb) / spec.tick_size)


def side_of(text):
    s = (text or "").strip().lower()
    if s in ("buy", "long", "b"):
        return "buy"
    if s in ("sell", "short", "s"):
        return "sell"
    raise ContractError("side must be buy/long or sell/short, not %r" % text)


def pnl_usd(spec, side, entry, exit_price, qty):
    """Gross P&L in dollars, before costs. qty is whole contracts (or shares)."""
    side = side_of(side)
    e = require_on_tick(entry, spec, "entry")
    x = require_on_tick(exit_price, spec, "exit")
    q = int(qty)
    if q <= 0:
        raise ContractError("quantity must be a whole number above zero")
    move = (x - e) if side == "buy" else (e - x)
    return (move / spec.tick_size) * spec.tick_value * q


def stop_risk(spec, side, entry, stop):
    """Ticks and dollars at risk per contract from entry to stop (before costs).
    The stop must be on the losing side of the entry."""
    side = side_of(side)
    e = require_on_tick(entry, spec, "entry")
    s = require_on_tick(stop, spec, "stop")
    if side == "buy" and s >= e:
        raise ContractError("a long's stop (%s) must be below the entry (%s)" % (s, e))
    if side == "sell" and s <= e:
        raise ContractError("a short's stop (%s) must be above the entry (%s)" % (s, e))
    ticks = ticks_between(e, s, spec)
    return ticks, ticks * spec.tick_value
