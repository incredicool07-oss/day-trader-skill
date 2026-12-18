"""Phase 1.1: market-data adapters, PREPARED, not connected.

Nothing here contracts a service, stores a key or opens a connection by
default. Each adapter has two halves:

  request(...)  builds the HTTPS request (URL, query, header NAMES) so it can be
                read and checked. Keys are read from environment variables at
                call time and never written anywhere; the returned request shows
                "<from env NAME>" instead of the value.
  parse(...)    turns the provider's answer (a saved file, or bytes) into plain
                bars + a provenance dataset (tradercore.data), with the kind of
                volume the bars carry.

There is NO fetch function: this module cannot open a connection (no
network import at all, checked by tests/test_phase0_repo.py). Downloading
needs the provider's account, the host on the environment's allowlist and the
user's authorization: that is a later phase. Today parse() reads files the
user saved by hand.

Sources
-------
Databento (futures, CME Globex)   dataset GLBX.MDP3, schema ohlcv-1m
    GET https://hist.databento.com/v0/timeseries.get_range
    HTTP basic auth: the API key as the user name, empty password
    env DATABENTO_API_KEY
    Prices in the JSON encoding are fixed-point integers (1 unit = 1e-9) unless
    pretty_px is asked for; both are read. Volume: the exchange's traded
    volume for that instrument (VOLUME_EXCHANGE).
Alpaca Market Data (US stocks)    GET https://data.alpaca.markets/v2/stocks/{symbol}/bars
    headers APCA-API-KEY-ID / APCA-API-SECRET-KEY
    env APCA_API_KEY_ID / APCA_API_SECRET_KEY
    feed=iex: ONE venue (IEX) only, volume is partial (VOLUME_PARTIAL);
    feed=sip: the consolidated tape (VOLUME_CONSOLIDATED), needs a plan that
    includes it.
Yahoo Finance chart JSON (both)   complementary only. kind "delayed": Yahoo
    does not state the delay of each quote in this feed; treat every bar as
    late by an unknown amount (DELAY_UNVERIFIED). Volume: VOLUME_ESTIMATE
    (for futures it is the front contract or a continuation, not stated).

VERIFY BEFORE USE: the endpoints, parameter names and field layouts above are
written from the providers' public documentation as remembered, and could not
be fetched from this environment (the hosts are not on its network allowlist).
VERIFIED is False for each until someone checks them against the official
docs; parse() puts that in every dataset's notes.

Order flow
----------
OHLCV bars do NOT carry who was the aggressor. Anything computed from bars
(up-bar volume minus down-bar volume and the like) is an ESTIMATE of pressure,
never order flow. order_flow() refuses bars and accepts only trade prints
that carry an aggressor side (Databento "trades" schema: side "B" = the
buyer was the aggressor, "A" = the seller, "N" = not stated; to verify like
the rest) and labels the result.
"""

import datetime
import json
from decimal import Decimal

from . import contracts as C
from . import data as D

VOLUME_EXCHANGE = "exchange_total"          # every trade on the exchange for that contract
VOLUME_CONSOLIDATED = "consolidated_tape"   # US stocks, all venues (SIP)
VOLUME_PARTIAL = "partial_venue"            # one venue only (IEX): a fraction of the real volume
VOLUME_ESTIMATE = "unverified_estimate"     # source does not say what it counts
VOLUME_KINDS = (VOLUME_EXCHANGE, VOLUME_CONSOLIDATED, VOLUME_PARTIAL, VOLUME_ESTIMATE)
DELAY_UNVERIFIED = None                     # delay_seconds: None = unknown, never 0

FIXED_PRICE_SCALE = Decimal("0.000000001")  # Databento fixed-point: 1 unit = 1e-9

SOURCES = {
    "databento": {"asset": "future", "kind": "historical", "verified": False,
                  "url": "https://hist.databento.com/v0/timeseries.get_range", "env": ["DATABENTO_API_KEY"],
                  "dataset": "GLBX.MDP3", "schema": "ohlcv-1m", "volume": VOLUME_EXCHANGE,
                  "docs": "https://databento.com/docs/api-reference-historical/timeseries/timeseries-get-range"},
    "alpaca": {"asset": "stock", "kind": "historical", "verified": False,
               "url": "https://data.alpaca.markets/v2/stocks/{symbol}/bars",
               "env": ["APCA_API_KEY_ID", "APCA_API_SECRET_KEY"],
               "volume": {"iex": VOLUME_PARTIAL, "sip": VOLUME_CONSOLIDATED},
               "docs": "https://docs.alpaca.markets/reference/stockbars"},
    "yahoo": {"asset": "both", "kind": "delayed", "verified": False, "delay_seconds": DELAY_UNVERIFIED,
              "url": "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}", "env": [],
              "volume": VOLUME_ESTIMATE,
              "note": "complementary source; the delay is not stated per quote: treat as late, unknown amount"},
}


class FeedError(ValueError):
    pass


def _iso(epoch):
    return datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=int(epoch))


def _iso_z(epoch):
    return _iso(epoch).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_z(text):
    t = str(text).rstrip("Z")
    frac = ""
    if "." in t:
        t, frac = t.split(".", 1)
    dt = datetime.datetime.strptime(t[:19], "%Y-%m-%dT%H:%M:%S")
    return int((dt - datetime.datetime(1970, 1, 1)).total_seconds())


# ---------------------------------------------------------------- Databento

def databento_request(symbol, start_epoch, end_epoch, schema="ohlcv-1m", stype_in="raw_symbol"):
    """The request for CME futures bars. symbol: e.g. MNQZ6 (raw) or MNQ.c.0
    (continuous, stype_in="continuous")."""
    if stype_in not in ("raw_symbol", "continuous", "parent"):
        raise FeedError("stype_in must be raw_symbol, continuous or parent")
    src = SOURCES["databento"]
    return {"method": "GET", "url": src["url"],
            "query": {"dataset": src["dataset"], "schema": schema, "symbols": symbol, "stype_in": stype_in,
                      "start": _iso_z(start_epoch), "end": _iso_z(end_epoch), "encoding": "json"},
            "auth": "basic, user <from env DATABENTO_API_KEY>, empty password",
            "verified": src["verified"], "docs": src["docs"]}


def _db_price(v, pretty):
    if v is None:
        raise FeedError("a bar without a price")
    if pretty or isinstance(v, str) and "." in v:
        return C.dec(str(v), "price")
    return Decimal(int(v)) * FIXED_PRICE_SCALE


def databento_parse(text, symbol, interval="1m", pretty_px=False, retrieved_at=None):
    """JSON lines from timeseries.get_range (encoding=json) -> dataset."""
    bars = []
    for n, line in enumerate(str(text).splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            raise FeedError("Databento line %d is not JSON" % n)
        hd = rec.get("hd") or {}
        ts = hd.get("ts_event", rec.get("ts_event"))
        if ts is None:
            raise FeedError("Databento line %d has no ts_event" % n)
        t = (int(ts) // 1000000000) if str(ts).isdigit() else _parse_iso_z(ts)
        try:
            bar = {"t": t, "o": _db_price(rec.get("open"), pretty_px), "h": _db_price(rec.get("high"), pretty_px),
                   "l": _db_price(rec.get("low"), pretty_px), "c": _db_price(rec.get("close"), pretty_px),
                   "v": int(rec.get("volume", 0))}
        except (TypeError, ValueError) as exc:
            raise FeedError("Databento line %d: %s" % (n, exc))
        bars.append(bar)
    return D.make_dataset(symbol, interval, bars, "historical", "databento GLBX.MDP3 ohlcv-%s" % interval,
                          retrieved_at=retrieved_at, delay_seconds=None,
                          notes={"volume": VOLUME_EXCHANGE, "adapter_verified": SOURCES["databento"]["verified"],
                                 "order_flow": False})


# ---------------------------------------------------------------- Alpaca

def alpaca_request(symbol, start_epoch, end_epoch, timeframe="1Min", feed="iex", limit=10000, page_token=None):
    if feed not in ("iex", "sip"):
        raise FeedError("feed must be iex or sip")
    src = SOURCES["alpaca"]
    q = {"timeframe": timeframe, "start": _iso_z(start_epoch), "end": _iso_z(end_epoch), "feed": feed,
         "limit": int(limit), "adjustment": "raw"}
    if page_token:
        q["page_token"] = page_token
    return {"method": "GET", "url": src["url"].format(symbol=symbol.upper()), "query": q,
            "headers": {"APCA-API-KEY-ID": "<from env APCA_API_KEY_ID>",
                        "APCA-API-SECRET-KEY": "<from env APCA_API_SECRET_KEY>"},
            "verified": src["verified"], "docs": src["docs"]}


def alpaca_parse(doc, symbol, feed, interval="1m", retrieved_at=None):
    """The JSON answer {"bars": [{"t","o","h","l","c","v",...}], "next_page_token"} -> dataset."""
    if feed not in ("iex", "sip"):
        raise FeedError("say which feed the answer came from: iex or sip")
    if isinstance(doc, (bytes, str)):
        doc = json.loads(doc)
    rows = doc.get("bars")
    if rows is None:
        raise FeedError("no bars in the Alpaca answer")
    bars = []
    for r in rows:
        bars.append({"t": _parse_iso_z(r["t"]), "o": C.dec(str(r["o"]), "o"), "h": C.dec(str(r["h"]), "h"),
                     "l": C.dec(str(r["l"]), "l"), "c": C.dec(str(r["c"]), "c"), "v": int(r.get("v", 0))})
    vol = SOURCES["alpaca"]["volume"][feed]
    return D.make_dataset(symbol.upper(), interval, bars, "historical", "alpaca market data v2 feed=%s" % feed,
                          retrieved_at=retrieved_at, delay_seconds=None,
                          notes={"volume": vol, "adapter_verified": SOURCES["alpaca"]["verified"],
                                 "next_page_token": doc.get("next_page_token"), "order_flow": False})


# ---------------------------------------------------------------- Yahoo

def yahoo_label(symbol, asset):
    """What a Yahoo chart answer is, for the report next to any signal from it."""
    return {"source": "yahoo chart json", "symbol": symbol, "asset": asset, "kind": "delayed",
            "delay_seconds": DELAY_UNVERIFIED, "volume": VOLUME_ESTIMATE, "complementary": True,
            "note": SOURCES["yahoo"]["note"]}


# ---------------------------------------------------------------- volume and order flow

def volume_kind(ds):
    v = ((ds.get("provenance") or {}).get("notes") or {}).get("volume")
    return v if v in VOLUME_KINDS else VOLUME_ESTIMATE


def volume_is_comparable(ds):
    """True only for volume that counts every trade (exchange or consolidated)."""
    return volume_kind(ds) in (VOLUME_EXCHANGE, VOLUME_CONSOLIDATED)


def order_flow(trades):
    """Aggressor-side delta from TRADE prints. Each trade: {"t", "price",
    "size", "side"} with side "B" (buyer was the aggressor) or "A" (seller).
    Bars, or prints without a side, are refused: that would be an estimate
    presented as order flow."""
    if not isinstance(trades, list) or not trades:
        raise FeedError("no trades")
    buy = sell = 0
    for k, tr in enumerate(trades):
        if not isinstance(tr, dict) or "side" not in tr or "size" not in tr:
            raise FeedError("trade %d has no aggressor side: OHLCV bars are not order flow" % k)
        if any(x in tr for x in ("o", "h", "l")):
            raise FeedError("trade %d looks like a bar: bars are not order flow" % k)
        if tr["side"] == "B":
            buy += int(tr["size"])
        elif tr["side"] == "A":
            sell += int(tr["size"])
        else:
            raise FeedError("trade %d side %r: only B or A are aggressor sides (N = none, refused)" % (k, tr["side"]))
    return {"kind": "order_flow", "buy_aggressor": buy, "sell_aggressor": sell, "delta": buy - sell,
            "trades": len(trades), "verified_adapter": False}


def bar_pressure_estimate(bars):
    """Up-bar volume minus down-bar volume: labeled an ESTIMATE, never order flow."""
    up = sum(int(b.get("v", 0)) for b in bars if C.dec(str(b["c"]), "c") > C.dec(str(b["o"]), "o"))
    down = sum(int(b.get("v", 0)) for b in bars if C.dec(str(b["c"]), "c") < C.dec(str(b["o"]), "o"))
    return {"kind": "estimate_from_bars", "not_order_flow": True, "up_volume": up, "down_volume": down,
            "difference": up - down}
