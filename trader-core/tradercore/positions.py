"""The simulated position book: every fill, every mark, every cost, kept in an
append-only, hash-chained journal (trader/state/positions.journal.jsonl).

Events
  fill   one execution: account, order id, symbol, side, qty, price, the
         commission and the market fees charged on it, effect "open" or
         "close", the CME trade date
  mark   a price for an open symbol (to value open positions)

From the journal alone, book() rebuilds every position: net quantity, average
entry price, realized P&L, commissions and fees, partial closes. Nothing else
is needed to recover after a crash or a lost connection: replay the journal.

Reduce-only: a "close" fill must be on the other side of an open position and
no larger than it. A close can never open or flip a position. An "open" fill
against an existing position on the other side is refused too: close first.

account_update() turns a fill into the account's balance and day P&L (realized
P&L minus costs), and mark_account() moves the peak equity and checks the
liquidation level with open P&L included (the trailing intraday drawdown).
Every account state records the journal sequence it has applied
("journal_seq"), so recover() can re-apply exactly the events a crash cut off,
and never one twice.
"""

import json
import os
from decimal import Decimal

from . import contracts as C
from . import risk as R
from .safety import StateError, SafetyError, canonical, sha256_of

EFFECTS = ("open", "close")
GENESIS = "0" * 64


class PositionError(SafetyError):
    pass


class ReduceOnlyError(PositionError):
    pass


def _d(v, what):
    return C.dec(v, what)


class Journal(object):
    """Append-only JSON lines, each carrying the hash of the line before."""

    def __init__(self, path):
        self.path = path

    def events(self):
        if not os.path.exists(self.path):
            return []
        out, prev = [], GENESIS
        with open(self.path, encoding="utf-8") as fh:
            for n, line in enumerate(fh, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    raise StateError("%s line %d is damaged" % (self.path, n))
                body = dict(row)
                h = body.pop("hash", None)
                if body.get("prev") != prev or h != sha256_of(body) or body.get("seq") != len(out) + 1:
                    raise StateError("%s line %d breaks the hash chain: the journal was edited or truncated"
                                     % (self.path, n))
                out.append(row)
                prev = h
        return out

    def append(self, event):
        rows = self.events()
        body = dict(event)
        body["seq"] = len(rows) + 1
        body["prev"] = rows[-1]["hash"] if rows else GENESIS
        body["hash"] = sha256_of(body)
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(canonical(body) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return body


def _sign(side):
    return 1 if C.side_of(side) == "buy" else -1


def apply(book, ev):
    """Apply one fill to book {account: {symbol: position}} in place.
    Returns {"realized_usd", "costs_usd"} for this fill. Raises on a fill that
    would break the reduce-only rule."""
    if ev.get("type") != "fill":
        return {"realized_usd": Decimal(0), "costs_usd": Decimal(0)}
    spec = C.get_spec(ev["symbol"])
    side = C.side_of(ev["side"])
    qty = int(ev["qty"])
    if qty < 1:
        raise PositionError("a fill needs 1 contract or more")
    price = C.require_on_tick(ev["price"], spec, "fill price")
    costs = _d(ev.get("commission_usd", "0"), "commission") + _d(ev.get("fees_usd", "0"), "fees")
    effect = ev.get("effect")
    if effect not in EFFECTS:
        raise PositionError("a fill's effect must be open or close")
    acct = book.setdefault(ev["account"], {})
    pos = acct.get(ev["symbol"])
    realized = Decimal(0)
    if effect == "open":
        if pos and pos["side"] != side:
            raise ReduceOnlyError("%s holds %d %s %s: an opening %s cannot net against it, close it first"
                                  % (ev["account"], pos["qty"], pos["side"], ev["symbol"], side))
        if pos:
            total = pos["qty"] + qty
            pos["avg_price"] = (pos["avg_price"] * pos["qty"] + price * qty) / total
            pos["qty"] = total
        else:
            pos = acct[ev["symbol"]] = {"account": ev["account"], "symbol": ev["symbol"], "root": spec.root,
                                        "side": side, "qty": qty, "avg_price": price,
                                        "stop": ev.get("stop"), "target": ev.get("target"),
                                        "realized_usd": Decimal(0), "costs_usd": Decimal(0),
                                        "opened_seq": ev.get("seq"), "orders": []}
    else:
        if not pos:
            raise ReduceOnlyError("%s has no open %s: a closing order cannot open a position" % (ev["account"], ev["symbol"]))
        if pos["side"] == side:
            raise ReduceOnlyError("%s holds %d %s %s: a closing order must be on the other side"
                                  % (ev["account"], pos["qty"], pos["side"], ev["symbol"]))
        if qty > pos["qty"]:
            raise ReduceOnlyError("%s holds %d %s: closing %d would open %d the other way"
                                  % (ev["account"], pos["qty"], ev["symbol"], qty, qty - pos["qty"]))
        realized = (price - pos["avg_price"]) * _sign(pos["side"]) * spec.point_value * qty
        pos["qty"] -= qty
        pos["realized_usd"] += realized
    pos["costs_usd"] += costs
    if ev.get("order_id"):
        pos["orders"].append(ev["order_id"])
    if pos["qty"] == 0:
        acct.setdefault("_closed", []).append(dict(pos))
        del acct[ev["symbol"]]
    return {"realized_usd": realized, "costs_usd": costs}


def book(events):
    """Rebuild the book and the last mark per symbol from the journal."""
    b, marks = {}, {}
    for ev in events:
        if ev.get("type") == "mark":
            marks[ev["symbol"]] = ev["price"]
        else:
            apply(b, ev)
    return b, marks


def open_positions(b, account=None):
    out = []
    for aid in sorted(b):
        if account and aid != account:
            continue
        for sym in sorted(k for k in b[aid] if not k.startswith("_")):
            out.append(b[aid][sym])
    return out


def unrealized(pos, mark):
    spec = C.get_spec(pos["symbol"])
    return (_d(mark, "mark") - pos["avg_price"]) * _sign(pos["side"]) * spec.point_value * pos["qty"]


def open_risk(pos):
    """Dollars lost from the average price to the stop (before exit costs)."""
    if not pos.get("stop"):
        return None
    spec = C.get_spec(pos["symbol"])
    return abs(pos["avg_price"] - _d(pos["stop"], "stop")) * spec.point_value * pos["qty"]


def summary(b, marks):
    """Per account: open positions with unrealized P&L, realized, costs."""
    out = {}
    for aid in sorted(b):
        rows, unreal, risk_open, missing = [], Decimal(0), Decimal(0), []
        for p in open_positions(b, aid):
            m = marks.get(p["symbol"])
            u = unrealized(p, m) if m is not None else None
            if u is None:
                missing.append(p["symbol"])
            else:
                unreal += u
            r = open_risk(p)
            if r is None:
                missing.append("%s stop" % p["symbol"])
            else:
                risk_open += r
            rows.append({"symbol": p["symbol"], "side": p["side"], "qty": p["qty"], "avg_price": str(p["avg_price"]),
                         "stop": p.get("stop"), "mark": m, "unrealized_usd": None if u is None else str(u),
                         "realized_usd": str(p["realized_usd"]), "costs_usd": str(p["costs_usd"])})
        closed = b[aid].get("_closed", [])
        out[aid] = {"open": rows, "unrealized_usd": str(unreal), "open_risk_usd": str(risk_open),
                    "realized_closed_usd": str(sum((c["realized_usd"] for c in closed), Decimal(0))),
                    "costs_closed_usd": str(sum((c["costs_usd"] for c in closed), Decimal(0))),
                    "closed_trades": len(closed), "unpriced": missing}
    return out


def fill_event(account, order_id, symbol, side, qty, price, effect, trade_date, at, commission_usd="0",
               fees_usd="0", stop=None, target=None, note=None):
    ev = {"type": "fill", "account": account, "order_id": order_id, "symbol": symbol, "side": C.side_of(side),
          "qty": int(qty), "price": str(price), "effect": effect, "trade_date": trade_date, "at": int(at),
          "commission_usd": str(commission_usd), "fees_usd": str(fees_usd)}
    if stop is not None:
        ev["stop"] = str(stop)
    if target is not None:
        ev["target"] = str(target)
    if note:
        ev["note"] = note
    return ev


class Book(object):
    """The journal plus the rules: refuse a fill BEFORE it is written."""

    def __init__(self, path):
        self.journal = Journal(path)

    def state(self):
        return book(self.journal.events())

    def record(self, ev):
        events = self.journal.events()
        b, _ = book(events)
        apply(b, dict(ev))                      # raises before anything is written
        return self.journal.append(ev)

    def mark(self, symbol, price, at):
        C.require_on_tick(price, C.get_spec(symbol), "mark")
        return self.journal.append({"type": "mark", "symbol": symbol, "price": str(price), "at": int(at)})


def account_update(rules, state, ev, result):
    """A recorded fill -> the account's new state (realized P&L minus costs)."""
    pnl = result["realized_usd"] - result["costs_usd"]
    s = R.record_pnl(rules, state, str(pnl), ev["trade_date"],
                     note="%s %s %d %s @ %s" % (ev["effect"], ev["side"], ev["qty"], ev["symbol"], ev["price"]))
    s["journal_seq"] = ev["seq"]
    return s


def mark_account(rules, state, unrealized_usd, open_risk_usd, seq=None):
    """Open P&L -> peak equity and the intraday liquidation check."""
    s = dict(state)
    equity = _d(s["balance"], "balance") + _d(unrealized_usd, "unrealized")
    s["open_pnl"] = str(unrealized_usd)
    s["open_risk"] = str(open_risk_usd)
    s["equity"] = str(equity)
    if equity > _d(s["peak_equity"], "peak_equity"):
        s["peak_equity"] = str(equity)
    level = R.liquidation_level(rules, s)
    if equity <= level and not s.get("breached"):
        s["breached"] = True
        s["breach_reason"] = "equity %s (open P&L included) at or below liquidation %s" % (equity, level)
    s = R._check_breach(rules, s, "marked with open P&L")    # weekly lock and review stop see open P&L too
    if seq is not None:
        s["journal_seq"] = seq
    return s


def recover(rules_by_id, states, events):
    """Re-apply to each account the fills after its journal_seq. Returns
    (new states, list of what was re-applied). Idempotent: run it twice and
    the second run changes nothing."""
    out = {aid: dict(st) for aid, st in states.items()}
    b = {}
    done = []
    for ev in events:
        res = apply(b, dict(ev)) if ev.get("type") == "fill" else None
        if res is None:
            continue
        aid = ev["account"]
        if aid not in out:
            raise StateError("the journal has a fill for unknown account %s" % aid)
        if int(out[aid].get("journal_seq") or 0) >= ev["seq"]:
            continue
        out[aid] = account_update(rules_by_id[aid], out[aid], ev, res)
        done.append({"account": aid, "seq": ev["seq"], "order_id": ev.get("order_id")})
    return out, done
