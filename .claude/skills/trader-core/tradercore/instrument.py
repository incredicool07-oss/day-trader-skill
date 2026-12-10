"""One description for a stock or a futures contract, so every tool does the
same arithmetic whatever it trades.

The asset is ALWAYS explicit. A symbol alone is ambiguous: ES is the E-mini
S&P 500 future and also Eversource Energy's stock ticker. resolve() never
guesses; the caller says asset="stock" or asset="future".

  stock   one share, priced in cents, $1 per point
  future  one contract, the spec's tick and point value (contracts.py)

Correlation groups put instruments that move together in one bucket:
MES and ES are the S&P 500 ("SPX"), MNQ and NQ the Nasdaq-100 ("NDX"). A
stock is its own group unless the caller maps it.

Data symbols: Yahoo's free chart for a future is the continuous front
month, "MES=F". It is not the exact contract (MESZ26) and it is delayed:
datasets built from it carry that note.
"""

import re

from . import contracts as C

ASSETS = ("stock", "future")
GROUP_OF_ROOT = {"MES": "SPX", "ES": "SPX", "MNQ": "NDX", "NQ": "NDX"}
_STOCK = re.compile(r"^[A-Z]{1,5}([.\-][A-Z]{1,2})?$")


class InstrumentError(ValueError):
    pass


class Instrument(object):
    __slots__ = ("asset", "symbol", "root", "spec", "contract", "data_symbol", "group", "unit")

    def __init__(self, asset, symbol, root, spec, contract, data_symbol, group, unit):
        self.asset = asset
        self.symbol = symbol
        self.root = root
        self.spec = spec
        self.contract = contract
        self.data_symbol = data_symbol
        self.group = group
        self.unit = unit

    @property
    def tick_size(self):
        return self.spec.tick_size

    @property
    def tick_value(self):
        return self.spec.tick_value

    @property
    def point_value(self):
        return self.spec.point_value

    def notional(self, price, qty):
        return C.dec(price, "price") * self.point_value * int(qty)

    def micro_equivalent(self, qty):
        """Contracts expressed in micros (1 ES = 10 MES). Stocks: None."""
        if self.asset != "future":
            return None
        return int(qty) if self.spec.micro_of else int(qty) * 10

    def as_dict(self):
        return {"asset": self.asset, "symbol": self.symbol, "root": self.root,
                "contract": self.contract.as_dict() if self.contract else None,
                "data_symbol": self.data_symbol, "group": self.group, "unit": self.unit,
                "tick_size": str(self.tick_size), "tick_value": str(self.tick_value),
                "point_value": str(self.point_value)}


def resolve(symbol, asset, on_date=None, groups=None):
    """An Instrument. For a future given as a root (MNQ), on_date picks the front
    contract; a full code (MNQZ26) is kept as given."""
    if asset not in ASSETS:
        raise InstrumentError("asset must be stock or future, not %r" % asset)
    s = (symbol or "").strip().upper().lstrip("/")
    if not s:
        raise InstrumentError("no symbol")
    if asset == "stock":
        if not _STOCK.match(s):
            raise InstrumentError("%r does not look like a US stock or ETF ticker" % symbol)
        group = (groups or {}).get(s, "STOCK:" + s)
        return Instrument("stock", s, s, C.STOCK, None, s.replace(".", "-"), group, "shares")
    s = s.replace("=F", "")
    spec = C.get_spec(s)
    if s == spec.root:
        if on_date is None:
            raise InstrumentError("a futures root needs a date to pick the front contract (or give e.g. %sZ26)" % s)
        contract = C.front_contract(s, on_date)
    else:
        if on_date is None:
            raise InstrumentError("a contract code needs a reference date to read its year")
        contract = C.parse_contract(s, on_date)
    return Instrument("future", contract.code, spec.root, spec, contract, spec.root + "=F",
                      GROUP_OF_ROOT.get(spec.root, spec.root), "contracts")
