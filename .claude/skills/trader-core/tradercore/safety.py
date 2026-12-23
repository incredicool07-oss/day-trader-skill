"""Protection against errors, disconnections and duplicate orders.

  atomic_write_json  write to a temp file, fsync, then rename: a crash leaves
                     the old file or the new one, never half of one
  read_json          a damaged state file is an error, never silently reset
  FileLock           one writer at a time; a stale lock is reported, not broken
  order_id           the same order on the same account and day always gets the
                     same id, so a retry cannot become a second order
  OrderLedger        append-only, hash-chained log of every order's life:
                       proposed -> submitted -> acknowledged -> filled / cancelled
                                            \\-> rejected
                                            \\-> unknown (no answer in time)
                     an order that is submitted or unknown FREEZES its account:
                     nothing new goes out until it is reconciled
  CircuitBreaker     trips after N consecutive errors; only a person resets it
  KillSwitch         one file that blocks every new entry, with the reason

Times are passed in (epoch seconds) so every check can be replayed exactly.
"""

import hashlib
import json
import os

from .contracts import dec


# Phase 1.1: real-money trading is switched off in code, not only in the config.
# Nothing in this repository reads a broker key or sends an order; this flag is
# what every route checks, and no setting turns it on. Changing it is a code
# change that needs the user's explicit authorization and its own review.
LIVE_TRADING_ENABLED = False


def live_refusal(cfg):
    """None when the config is a paper/simulated one, else the reason to refuse."""
    paper = (cfg or {}).get("paper", True)
    if paper is True and not LIVE_TRADING_ENABLED:
        return None
    if LIVE_TRADING_ENABLED:          # pragma: no cover - the flag is off in this repository
        return "live trading flag is set in code: refused until the user reviews it"
    return ("live trading is disabled in this version (\"paper\" must be true): simulation and "
            "paper only, no order can reach a real-money account")


class SafetyError(RuntimeError):
    pass


class StateError(SafetyError):
    pass


class LockError(SafetyError):
    pass


class DuplicateOrder(SafetyError):
    pass


class FrozenAccount(SafetyError):
    pass


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256_of(obj):
    return hashlib.sha256(canonical(obj).encode("ascii")).hexdigest()


# ---------------------------------------------------------------- files

def atomic_write_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = "%s.tmp-%d" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2, sort_keys=True, ensure_ascii=False)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def read_json(path, default=None):
    if not os.path.exists(path):
        if default is None:
            raise StateError("missing file: %s" % path)
        return default
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError as exc:
        raise StateError("%s is damaged (%s). It was NOT reset: restore it or inspect it by hand."
                         % (path, exc))


class FileLock(object):
    """Exclusive lock by creating `path` with O_EXCL. Works on Linux, macOS and Windows.
    A lock older than stale_after seconds is reported, never removed automatically:
    another process may still be writing."""

    def __init__(self, path, now_epoch, stale_after=300):
        self.path = path
        self.now = int(now_epoch)
        self.stale_after = int(stale_after)
        self.held = False

    def __enter__(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                with open(self.path, encoding="utf-8") as fh:
                    info = json.load(fh)
                age = self.now - int(info.get("at", 0))
            except (OSError, ValueError):
                info, age = {}, None
            if age is not None and age > self.stale_after:
                raise LockError("lock %s is %d s old (pid %s): if no other run is active, delete it by hand"
                                % (self.path, age, info.get("pid")))
            raise LockError("another run holds %s; try again when it finishes" % self.path)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"pid": os.getpid(), "at": self.now}, fh)
        self.held = True
        return self

    def __exit__(self, *exc):
        if self.held:
            try:
                os.remove(self.path)
            except OSError:
                pass
            self.held = False
        return False


# ---------------------------------------------------------------- orders

ECONOMIC_FIELDS = ("account", "trade_date", "symbol", "side", "qty", "type", "entry", "stop",
                   "target", "intent")
TERMINAL = ("filled", "cancelled", "rejected", "declined")
FREEZING = ("submitted", "unknown")
TRANSITIONS = {
    "proposed": ("submitted", "declined", "cancelled"),
    "submitted": ("acknowledged", "rejected", "unknown", "filled"),
    "acknowledged": ("filled", "cancelled", "partially_filled", "unknown"),
    "partially_filled": ("filled", "cancelled", "unknown"),
    "unknown": ("acknowledged", "filled", "cancelled", "rejected", "partially_filled"),
}


def order_key(order):
    """The economic identity of an order. Prices as exact decimals."""
    out = {}
    for k in ECONOMIC_FIELDS:
        v = order.get(k)
        if k in ("entry", "stop", "target") and v is not None:
            v = format(dec(v, k).normalize(), "f")
        elif k == "qty":
            v = int(v)
        elif v is not None:
            v = str(v)
        out[k] = v
    missing = [k for k in ("account", "trade_date", "symbol", "side", "qty", "type") if out[k] in (None, "")]
    if missing:
        raise SafetyError("order is missing %s" % ", ".join(missing))
    return out


def order_id(order):
    """Deterministic client order id: same order, same day, same account -> same id."""
    return "tc-" + sha256_of(order_key(order))[:20]


class OrderLedger(object):
    """Append-only JSON-lines file. Each line carries the hash of the line before
    it, so a removed or edited line is detected on the next read."""

    GENESIS = "0" * 64

    def __init__(self, path):
        self.path = path

    def _read(self):
        if not os.path.exists(self.path):
            return []
        rows, prev = [], self.GENESIS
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
                if body.get("prev") != prev or h != sha256_of(body):
                    raise StateError("%s line %d breaks the hash chain: the ledger was edited or truncated"
                                     % (self.path, n))
                rows.append(row)
                prev = h
        return rows

    def _append(self, event):
        rows = self._read()
        body = dict(event)
        body["prev"] = rows[-1]["hash"] if rows else self.GENESIS
        body["hash"] = sha256_of(body)
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(canonical(body) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return body

    def states(self):
        """{order_id: latest event}"""
        out = {}
        for row in self._read():
            out[row["id"]] = row
        return out

    def frozen(self, account):
        """Orders on this account still waiting for an answer, or lost."""
        return sorted(i for i, r in self.states().items()
                      if r["account"] == account and r["state"] in FREEZING)

    def propose(self, order, now_epoch, kind=None):
        key = order_key(order)
        oid = order_id(order)
        cur = self.states()
        if oid in cur:
            raise DuplicateOrder("order %s already exists (state %s). The same order on the same day is "
                                 "never sent twice; give it a new intent to place another one."
                                 % (oid, cur[oid]["state"]))
        stuck = self.frozen(key["account"])
        if stuck:
            raise FrozenAccount("account %s has orders without a final answer (%s): reconcile them first"
                                % (key["account"], ", ".join(stuck)))
        row = {"id": oid, "account": key["account"], "state": "proposed", "at": int(now_epoch), "order": key}
        if kind is not None:
            if kind not in ("entry", "exit"):
                raise SafetyError("kind must be entry or exit")
            row["kind"] = kind            # not part of the id: the same order keeps the same id
        return self._append(row)

    def transition(self, oid, new_state, now_epoch, note=None, broker_id=None):
        cur = self.states().get(oid)
        if cur is None:
            raise SafetyError("no order %s" % oid)
        if new_state not in TRANSITIONS.get(cur["state"], ()):
            raise SafetyError("order %s cannot go from %s to %s" % (oid, cur["state"], new_state))
        if new_state == "submitted":
            others = [i for i in self.frozen(cur["account"]) if i != oid]
            if others:
                raise FrozenAccount("account %s is frozen by %s" % (cur["account"], ", ".join(others)))
        ev = {"id": oid, "account": cur["account"], "state": new_state, "at": int(now_epoch),
              "order": cur["order"]}
        if cur.get("kind"):
            ev["kind"] = cur["kind"]
        if note:
            ev["note"] = note
        if broker_id:
            ev["broker_id"] = broker_id
        return self._append(ev)

    def expire_submitted(self, now_epoch, timeout_seconds):
        """A submitted order with no answer within timeout becomes unknown (a
        disconnection or a lost reply). It keeps the account frozen."""
        changed = []
        for oid, r in sorted(self.states().items()):
            if r["state"] == "submitted" and int(now_epoch) - r["at"] > int(timeout_seconds):
                self.transition(oid, "unknown", now_epoch,
                                note="no answer within %d s: check the broker before anything else" % timeout_seconds)
                changed.append(oid)
        return changed


# ---------------------------------------------------------------- breakers

class CircuitBreaker(object):
    def __init__(self, path, max_errors=3):
        self.path = path
        self.max_errors = int(max_errors)

    def state(self):
        return read_json(self.path, default={"errors": 0, "tripped": False, "last": None})

    def record_error(self, what, now_epoch):
        s = self.state()
        s["errors"] += 1
        s["last"] = {"what": what, "at": int(now_epoch)}
        if s["errors"] >= self.max_errors:
            s["tripped"] = True
        atomic_write_json(self.path, s)
        return s

    def trip(self, what, now_epoch):
        """Trip at once (a critical fault): new entries are blocked until a
        person resets it with a reason."""
        s = self.state()
        s["errors"] = max(int(s.get("errors") or 0), self.max_errors)
        s["tripped"] = True
        s["last"] = {"what": what, "at": int(now_epoch)}
        atomic_write_json(self.path, s)
        return s

    def record_success(self):
        s = self.state()
        if not s["tripped"]:
            s["errors"] = 0
            atomic_write_json(self.path, s)
        return s

    def tripped(self):
        return bool(self.state()["tripped"])

    def reset(self, reason, now_epoch):
        if not (reason or "").strip():
            raise SafetyError("a reset needs a reason")
        atomic_write_json(self.path, {"errors": 0, "tripped": False,
                                      "last": {"what": "reset: " + reason, "at": int(now_epoch)}})


class KillSwitch(object):
    def __init__(self, path):
        self.path = path

    def state(self):
        return read_json(self.path, default={"engaged": False, "reason": None, "at": None})

    def active(self):
        return bool(self.state()["engaged"])

    def engage(self, reason, now_epoch):
        atomic_write_json(self.path, {"engaged": True, "reason": reason or "no reason given",
                                      "at": int(now_epoch)})

    def release(self, reason, now_epoch):
        if not (reason or "").strip():
            raise SafetyError("releasing the kill switch needs a reason")
        atomic_write_json(self.path, {"engaged": False, "reason": "released: " + reason, "at": int(now_epoch)})
