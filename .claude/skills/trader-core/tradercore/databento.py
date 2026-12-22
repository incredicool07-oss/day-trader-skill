"""Phase 2A: the official Databento historical HTTP API, for CME Globex
(dataset GLBX.MDP3) futures: MNQ, MES, NQ and ES.

What is verified, and how
-------------------------
The endpoint names, the HTTP method, the form fields and the authentication
come from the source of Databento's official Python client (package
`databento` 0.93.0 on PyPI, files historical/api/metadata.py and
timeseries.py), read on 2026-12-22:
  * gateway https://hist.databento.com, API version 0;
  * POST /v0/metadata.get_cost with form fields dataset, start, end, symbols,
    schema, stype_in, stype_out (=instrument_id) and optional limit; HTTP
    basic authentication with the API key as the user name and an empty
    password; the answer is a JSON number, the cost in US dollars;
  * GET /v0/metadata.get_dataset_condition with dataset, start_date, end_date:
    the vendor's own per-date data quality ("use this method to discover data
    availability and quality");
  * POST /v0/timeseries.get_range: the download. The client's own docstring
    says "Calling this method will incur a cost."
Not verified by a call: nothing here has ever reached Databento (no API key,
and hist.databento.com is not reachable from this environment). The prices
are therefore unknown: every budget below says "pending" until get_cost
answers. The symbology strings (parent "MNQ.FUT", continuous "MNQ.v.0") and
the CSV encoding of a download follow Databento's documentation and must be
confirmed on the first authorised call.

Money safety
------------
  * get_cost and get_dataset_condition are metadata calls; Databento does not
    bill them. They still need the user's key.
  * get_range (the only call that costs money) is refused by DownloadGuard
    unless the user's own config enables downloads AND sets a budget above 0
    AND the cost was quoted by get_cost first AND it fits what is left of the
    budget. The budget shipped is 0 USD, so every download is refused.
  * The key is read from the environment (DATABENTO_API_KEY) or injected by
    the network proxy; it is never printed, logged, stored or put in an error
    message.
"""

import base64
import datetime
import json
import os
from decimal import Decimal

GATEWAY = "https://hist.databento.com"
API_VERSION = 0
DATASET = "GLBX.MDP3"
ROOTS = ("MNQ", "MES", "NQ", "ES")
KEY_ENV = "DATABENTO_API_KEY"
VERIFIED_FROM = "databento (official Python client) 0.93.0 source, read 2026-12-22"

# What the user asked for -> Databento schema. Order matters only for display.
SCHEMAS = (
    ("bars_1m", "ohlcv-1m", "one-minute OHLCV bars"),
    ("trades", "trades", "every trade (tick data)"),
    ("bid_ask", "mbp-1", "top of book: best bid and ask on every change, with trades"),
    ("depth_10", "mbp-10", "market by price, 10 levels of the order book"),
    ("mbo", "mbo", "market by order: every order event, full book depth"),
    ("definition", "definition", "instrument definitions: tick size, multiplier, expiry"),
    ("statistics", "statistics", "venue statistics: settlement, open interest, volume"),
    ("status", "status", "trading status: halts, pre-open, closed"),
)
SCHEMA_OF = dict((k, s) for k, s, _ in SCHEMAS)
KNOWN_SCHEMAS = set(s for _, s, _ in SCHEMAS)
MONTHS = (6, 12, 24, 60)
STYPES = {"parent": "%s.FUT", "continuous": "%s.v.0"}

# The schemas of the user's list, by size: a budget is quoted per schema
# because one MBO month costs far more than years of one-minute bars.
BUDGET_SCHEMAS = ("ohlcv-1m", "trades", "mbp-1", "mbp-10", "mbo", "definition", "status")


class DatabentoError(Exception):
    pass


class Refused(DatabentoError):
    """A call the money guard or the configuration does not allow."""


# ------------------------------------------------------------------ request fields

def months_back(day, months):
    """The same day `months` months before `day` (clamped to the month's end)."""
    y, m = day.year, day.month - months
    while m <= 0:
        m += 12
        y -= 1
    for d in (day.day, 30, 29, 28):
        try:
            return datetime.date(y, m, d)
        except ValueError:
            continue
    raise DatabentoError("bad date")


def symbols_for(roots, stype="parent"):
    if stype not in STYPES:
        raise DatabentoError("stype must be one of %s" % ", ".join(sorted(STYPES)))
    out = []
    for r in roots:
        r = r.upper()
        if r not in ROOTS:
            raise DatabentoError("root %s is not one of %s" % (r, ", ".join(ROOTS)))
        out.append(STYPES[stype] % r)
    return out


def request(schema, start, end, roots=ROOTS, stype="parent", dataset=DATASET, limit=None):
    """The form fields of one get_cost / get_range request, exactly as the
    official client builds them."""
    if schema not in KNOWN_SCHEMAS:
        raise DatabentoError("schema %r not in %s" % (schema, sorted(KNOWN_SCHEMAS)))
    if dataset != DATASET:
        raise DatabentoError("only %s is prepared" % DATASET)
    s, e = _iso(start), _iso(end)
    if not s < e:
        raise DatabentoError("start must be before end")
    out = {"dataset": dataset, "start": s, "end": e, "symbols": ",".join(symbols_for(roots, stype)),
           "schema": schema, "stype_in": stype, "stype_out": "instrument_id"}
    if limit is not None:
        out["limit"] = str(int(limit))
    return out


def _iso(v):
    if isinstance(v, datetime.date):
        return v.isoformat()
    datetime.date.fromisoformat(str(v)[:10])
    return str(v)


def budget_plan(today, months=MONTHS, schemas=BUDGET_SCHEMAS, roots=ROOTS, stype="parent"):
    """The get_cost queries for each period. Ends at `today` (exclusive, UTC
    midnight), so only finished days are priced. Nothing is sent."""
    end = today if isinstance(today, datetime.date) else datetime.date.fromisoformat(today)
    plan = []
    for n in months:
        start = months_back(end, int(n))
        for sch in schemas:
            plan.append({"months": int(n), "schema": sch, "request": request(sch, start, end, roots, stype),
                         "cost_usd": None, "status": "pending: needs metadata.get_cost with the user's key"})
    return plan


def budget_table(plan):
    """{months: {schema: cost or None, "total": cost or None}} from a plan
    whose entries may carry a quoted cost."""
    out = {}
    for p in plan:
        row = out.setdefault(p["months"], {})
        row[p["schema"]] = p["cost_usd"]
    for row in out.values():
        vals = [v for k, v in row.items()]
        row["total"] = None if any(v is None for v in vals) else str(sum((Decimal(v) for v in vals), Decimal(0)))
    return out


# ------------------------------------------------------------------ the money guard

DEFAULT_CONFIG = {
    "_read_me": "Databento downloads. authorized_budget_usd is the most the user allows to be spent in total; "
                "0 means nothing may be downloaded. downloads_enabled must also be true. The API key never goes "
                "in this file: it comes from the environment variable DATABENTO_API_KEY or the network proxy.",
    "dataset": DATASET,
    "authorized_budget_usd": "0",
    "downloads_enabled": False,
    "spent_usd": "0",
}


class DownloadGuard(object):
    def __init__(self, config=None):
        cfg = dict(DEFAULT_CONFIG)
        cfg.update(config or {})
        for k in ("_api_key", "api_key", "key", "password", "secret"):
            if cfg.get(k):
                raise Refused("the Databento config must not hold a key (%s); use the environment" % k)
        self.cfg = cfg

    def budget_left(self):
        return Decimal(str(self.cfg["authorized_budget_usd"])) - Decimal(str(self.cfg.get("spent_usd") or 0))

    def check(self, quoted_cost):
        """Refuses unless a download of `quoted_cost` USD is allowed. Returns the cost."""
        budget = Decimal(str(self.cfg["authorized_budget_usd"]))
        if budget <= 0:
            raise Refused("authorized budget is %s USD: no download is allowed" % budget)
        if self.cfg.get("downloads_enabled") is not True:
            raise Refused("downloads_enabled is not true in the Databento config")
        if quoted_cost is None:
            raise Refused("no quoted cost: run metadata.get_cost first")
        cost = Decimal(str(quoted_cost))
        if cost < 0:
            raise Refused("negative cost quoted")
        if cost > self.budget_left():
            raise Refused("the quote (%s USD) is over what is left of the budget (%s USD)" % (cost, self.budget_left()))
        return cost


# ------------------------------------------------------------------ the client

def _urllib_transport(method, url, fields, headers, timeout):
    import urllib.error
    import urllib.parse
    import urllib.request
    body = None
    if method == "GET":
        url = url + "?" + urllib.parse.urlencode([(k, v) for k, v in fields.items() if v is not None])
    else:
        body = urllib.parse.urlencode([(k, v) for k, v in fields.items() if v is not None]).encode("ascii")
        headers = dict(headers, **{"Content-Type": "application/x-www-form-urlencoded"})
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class Client(object):
    """Metadata calls only. get_range goes through DownloadGuard and is refused
    with the shipped config."""

    TIMEOUT = 30

    def __init__(self, key=None, transport=None, gateway=GATEWAY, auth_via_proxy=False, environ=None):
        env = os.environ if environ is None else environ
        self._key = key if key is not None else env.get(KEY_ENV)
        self._proxy = bool(auth_via_proxy)
        self._transport = transport or _urllib_transport
        self.gateway = gateway.rstrip("/")
        if not self._key and not self._proxy:
            raise Refused("no Databento key: set %s in your own environment, or save it with the environment's "
                          "credential form so the proxy adds it; never paste it in a chat or a file" % KEY_ENV)

    def __repr__(self):
        return "Client(gateway=%r, key=%s)" % (self.gateway, "set" if self._key else "via proxy")

    def _headers(self):
        h = {"Accept": "application/json", "User-Agent": "tradercore-sim/2A"}
        if self._key:
            tok = base64.b64encode(("%s:" % self._key).encode("utf-8")).decode("ascii")
            h["Authorization"] = "Basic " + tok
        return h

    def _call(self, method, endpoint, fields):
        url = "%s/v%d/%s" % (self.gateway, API_VERSION, endpoint)
        status, body = self._transport(method, url, fields, self._headers(), self.TIMEOUT)
        text = body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body)
        if self._key:
            text = text.replace(self._key, "***")
        if status != 200:
            raise DatabentoError("%s answered HTTP %s: %s" % (endpoint, status, text[:300]))
        return json.loads(text, parse_float=Decimal)

    def get_cost(self, req):
        """USD cost of one request (metadata; not billed)."""
        val = self._call("POST", "metadata.get_cost", req)
        if not isinstance(val, (Decimal, int)):
            raise DatabentoError("get_cost did not answer a number: %r" % (val,))
        return Decimal(val)

    def get_dataset_condition(self, start_date, end_date, dataset=DATASET):
        rows = self._call("GET", "metadata.get_dataset_condition",
                          {"dataset": dataset, "start_date": _iso(start_date), "end_date": _iso(end_date)})
        if not isinstance(rows, list):
            raise DatabentoError("get_dataset_condition did not answer a list")
        return rows

    def quote_plan(self, plan):
        """Fills cost_usd in every entry of a budget plan (metadata only)."""
        out = []
        for p in plan:
            q = dict(p)
            q["cost_usd"] = str(self.get_cost(p["request"]))
            q["status"] = "quoted by metadata.get_cost"
            out.append(q)
        return out

    def get_range(self, req, guard, quoted_cost):
        """The download. Refused unless the guard allows the quoted cost; the
        shipped budget is 0 USD so this always raises Refused."""
        guard.check(quoted_cost)
        fields = dict(req, encoding="csv", compression="none", pretty_px="false", pretty_ts="false",
                      map_symbols="true")
        url = "%s/v%d/timeseries.get_range" % (self.gateway, API_VERSION)
        status, body = self._transport("POST", url, fields, self._headers(), self.TIMEOUT * 10)
        if status != 200:
            raise DatabentoError("get_range answered HTTP %s" % status)
        return body


# ------------------------------------------------------------------ decoding

PRICE_FIELDS = ("open", "high", "low", "close", "price", "bid_px_00", "ask_px_00")
INT_FIELDS = ("ts_event", "ts_recv", "rtype", "publisher_id", "instrument_id", "volume", "size", "sequence",
              "bid_sz_00", "ask_sz_00", "flags", "depth", "ts_in_delta", "channel_id")
FIXED = Decimal(10) ** 9
UNDEF_PRICE = 9223372036854775807   # Databento's "no price" value (INT64_MAX)


def price(text):
    """Databento prices are integers in units of 1e-9; pretty prices are decimals."""
    t = (text or "").strip()
    if not t:
        return None
    if "." in t:
        return Decimal(t)
    n = int(t)
    if n == UNDEF_PRICE:
        return None
    return Decimal(n) / FIXED


def parse_csv(text):
    """Records of a CSV download, prices as exact Decimals, times as integer ns."""
    import csv
    import io
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        rec = {}
        for k, v in r.items():
            if k in PRICE_FIELDS:
                rec[k] = price(v)
            elif k in INT_FIELDS and v not in (None, ""):
                rec[k] = int(v)
            else:
                rec[k] = v
        rows.append(rec)
    return rows


def provenance(req, cost_usd, retrieved_at):
    return {"kind": "historical", "vendor": "databento", "dataset": req["dataset"], "schema": req["schema"],
            "symbols": req["symbols"], "stype_in": req["stype_in"], "start": req["start"], "end": req["end"],
            "cost_usd": None if cost_usd is None else str(cost_usd), "retrieved_at": retrieved_at,
            "source": "databento %s %s %s %s..%s" % (req["dataset"], req["schema"], req["symbols"],
                                                       req["start"], req["end"])}
