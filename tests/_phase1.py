"""Shared helpers for the Phase 1 tests.

Every price series built here is SYNTHETIC, made inside the test to exercise
the software. It is never market data and never evidence of anything.
"""

import contextlib
import datetime
import io
import json
import os
import shutil
import sys
import tempfile

from _load import ROOT, load
from _policy import base_config

sys.path.insert(0, os.path.join(ROOT, "trader-core"))
from tradercore import propctx as PC  # noqa: E402

prop = load("trader-prop", "prop")

DAY = datetime.date(2026, 12, 8)          # a Tuesday; MNQZ26 / MESZ26 are the front contracts
NOW = "2026-12-08 10:06"                  # New York time
NOW_UTC = datetime.datetime(2026, 12, 8, 15, 6)
OPEN_EPOCH = int((datetime.datetime(2026, 12, 8, 14, 30) - datetime.datetime(1970, 1, 1)).total_seconds())


def run(mod, *argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = mod.main([str(x) for x in argv])
    return code, out.getvalue(), err.getvalue()


def test_calendar(events=None, start="2026-01-01", end="2027-12-31"):
    """A MADE-UP economic calendar for the tests: 'coverage' with no events, so the
    Phase 1 routes see no release. It is a fixture, never a real schedule."""
    from tradercore import econcal as EC
    cal = EC.template()
    cal["_read_me"] = "TEST FIXTURE, made up: not a real release schedule"
    urls = dict((t, "https://www.%s/test-fixture" % EC.AGENCY[t]) for t in EC.TYPES)
    cal["coverage"] = [{"from": start, "to": end, "types": list(EC.TYPES), "source_urls": urls,
                        "verified_on": "test fixture"}]
    cal["events"] = list(events or [])
    return cal


class Root(object):
    """A temporary trader/ folder with the three simulated accounts initialised."""

    def __init__(self, limits=None, cfg=None, template_policy=False, calendar=True):
        self.dir = tempfile.mkdtemp()
        self.trader = os.path.join(self.dir, "trader")
        os.makedirs(self.trader)
        with open(os.path.join(ROOT, "trader-prop", "accounts.example.json")) as fh:
            acc = json.load(fh)
        if not template_policy:
            acc = base_config(acc)          # Phase 1.1: Phase 1 numbers use the base formula
        if limits is not None:
            acc["portfolio_limits"] = dict(limits)
            if not template_policy:
                acc["portfolio_limits"].setdefault("max_joint_day_loss_usd", None)
        self.accounts = os.path.join(self.trader, "accounts.json")
        self.write("accounts.json", acc)
        self.write("config.json", dict({"paper": True, "budget": 5000, "min_reward_risk": 1,
                                        "max_trades_per_day": 3, "no_entries_before": "09:45",
                                        "no_entries_after": "15:30", "flat_by": "15:55",
                                        # Phase 2B: the simulated route always runs the strict policy
                                        # (block); signals carry their bid/ask facts (data_block, with_quotes).
                                        },
                                       **(cfg or {})))
        if calendar:
            self.write("calendar.json", test_calendar())
        code, out, err = run(prop, "--root", self.trader, "--now", NOW, "init")
        assert code == 0, out + err

    def path(self, *p):
        return os.path.join(self.trader, *p)

    def write(self, name, doc):
        with open(self.path(name), "w") as fh:
            json.dump(doc, fh, indent=2)
        return self.path(name)

    def read(self, name):
        with open(self.path(name)) as fh:
            return json.load(fh)

    def ctx(self):
        return PC.load(self.accounts)

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def data_block(kind="historical", ok=True, as_of="2026-12-08T15:05:00Z", errors=None, market=True):
    out = {"kind": kind, "symbol": "MNQ=F", "as_of": as_of,
           "check": {"ok": ok, "errors": errors or [], "warnings": [], "stats": {"bars": 8}}}
    if market:      # Phase 2A.1: a checked signal also carries its market facts (made up here)
        out["market"] = {"spread_ticks": 1, "spread_ok": True, "spread_detail": "test fixture: 1 tick",
                         "liquidity_ok": True, "liquidity_detail": "test fixture", "quality": "usable"}
    return out


def attach_quotes(plan_path):
    """Phase 2B: the simulated route needs the signal's bid/ask facts (cost_model is for exploratory
    backtests only). The Phase 1 charts are Yahoo-like and carry no bid/ask, so a test that walks the
    whole route adds the facts a recorded quote would give (the same MADE-UP 1-tick spread and liquidity
    as data_block). A plan without them is refused; that is tested in test_phase2b_route_policy."""
    if not os.path.exists(plan_path):
        return
    with open(plan_path) as fh:
        doc = json.load(fh)
    if isinstance(doc.get("data"), dict) and "market" not in doc["data"]:
        doc["data"]["market"] = dict(data_block()["market"])
        with open(plan_path, "w") as fh:
            json.dump(doc, fh, indent=2)


def plan(side="buy", symbol="MNQZ26", entry="21000.00", stop=None, target=None, date="2026-12-08",
         kind="historical", rr="1.40", **kw):
    if stop is None:
        stop = "20996.00" if side == "buy" else "21004.00"
    if target is None:
        target = "21008.00" if side == "buy" else "20992.00"
    p = {"asset": "future", "symbol": symbol, "side": side, "date": date, "setup": "orb", "entry_time": "10:05",
         "entry": entry, "stop": stop, "target": target, "reward_risk_net": rr, "flat_by": "15:55",
         "data_symbol": "MNQ=F", "data": data_block(kind)}
    p.update(kw)
    return p


def order(account="sim-1", side="buy", qty="2", symbol="MNQZ26", entry="21000.00", stop=None, target=None,
          kind="historical", rr="1.40", data=None, date="2026-12-08", intent=None, **kw):
    if stop is None:
        stop = "20996.00" if side == "buy" else "21004.00"
    if target is None:
        target = "21008.00" if side == "buy" else "20992.00"
    o = {"asset": "future", "account": account, "symbol": symbol, "side": side, "qty": qty, "type": "market",
         "time_in_force": "day", "order_class": "bracket", "stop_loss_stop_price": stop,
         "take_profit_limit_price": target, "simulation": True,
         "plan": {"entry": entry, "stop": stop, "target": target, "date": date, "reward_risk_net": rr,
                  "data": data if data is not None else data_block(kind),
                  "intent": intent or "%s-orb-10:05-%s" % (date, side)}}
    o.update(kw)
    return o


def bars(path, base="21000.00", start=OPEN_EPOCH, step=300, spread="0.50", vol=1000):
    """SYNTHETIC 5-minute bars: each element of `path` is the close-to-close move."""
    from decimal import Decimal
    out, p = [], Decimal(base)
    for k, mv in enumerate(path):
        o, c = p, p + Decimal(str(mv))
        out.append({"t": start + step * k, "o": str(o), "h": str(max(o, c) + Decimal(spread)),
                    "l": str(min(o, c) - Decimal(spread)), "c": str(c), "v": vol})
        p = c
    return out


def yahoo_chart(symbol, bar_list):
    """SYNTHETIC bars in Yahoo's v8 chart JSON shape (floats, as Yahoo sends them)."""
    q = {"open": [float(b["o"]) for b in bar_list], "high": [float(b["h"]) for b in bar_list],
         "low": [float(b["l"]) for b in bar_list], "close": [float(b["c"]) for b in bar_list],
         "volume": [b["v"] for b in bar_list]}
    return {"chart": {"result": [{"meta": {"symbol": symbol, "regularMarketPrice": float(bar_list[-1]["c"]),
                                           "previousClose": float(bar_list[0]["o"]),
                                           "regularMarketTime": bar_list[-1]["t"] + 300},
                                  "timestamp": [b["t"] for b in bar_list],
                                  "indicators": {"quote": [q]}}], "error": None}}
