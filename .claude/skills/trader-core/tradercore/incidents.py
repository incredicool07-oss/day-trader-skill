"""Phase 2A.1: the persistent incident log, and what feeds the circuit breaker.

trader/state/incidents.jsonl is append-only and hash-chained like the order
ledger: an edited or truncated line is detected on the next read. Each line:

  {"seq", "type": "incident", "at", "component", "code", "severity", "message",
   "context", "breaker": breaker state after, "prev", "hash"}
  {"seq", "type": "resolved", "at", "ref": seq of the incident, "reason", ...}

Severities and what they do:
  info      logged only (a limit that worked, a cancelled re-check)
  warning   logged only (a rejected data file, an account state behind its
            journal that was repaired)
  error     logged AND counted by the circuit breaker; after max_errors (3)
            errors the breaker trips (a venue rejection, an order without an
            answer, an order lost after a timeout)
  critical  logged AND trips the breaker at once (a damaged state or ledger,
            a hash chain broken, a journal that does not reconcile)

A tripped breaker blocks NEW ENTRIES only: every entry route reads it
(risk.size via the guards, the gate, trader-broker's ledger_propose, simrun's
execution re-check). Exits, which can only reduce a position, stay allowed.

Recovery is never automatic: tradercore.audit.breaker_reset() resets the
breaker only when nothing is frozen, every chain reads, the accounts agree with
the journal and every critical incident has been resolved with a reason.
"""

import json
import os

from . import safety as F

SEVERITIES = ("info", "warning", "error", "critical")
GENESIS = "0" * 64


def paths_for_state(state_dir):
    return {"incidents": os.path.join(state_dir, "incidents.jsonl"),
            "breaker": os.path.join(state_dir, "breaker.json"),
            "kill": os.path.join(state_dir, "killswitch.json")}


class IncidentLog(object):
    def __init__(self, path, breaker_path=None, max_errors=3):
        self.path = path
        self.breaker = F.CircuitBreaker(breaker_path, max_errors) if breaker_path else None

    @classmethod
    def for_state(cls, state_dir):
        p = paths_for_state(state_dir)
        return cls(p["incidents"], p["breaker"])

    def rows(self):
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
                    raise F.StateError("%s line %d is damaged" % (self.path, n))
                body = dict(row)
                h = body.pop("hash", None)
                if body.get("prev") != prev or h != F.sha256_of(body) or body.get("seq") != len(out) + 1:
                    raise F.StateError("%s line %d breaks the hash chain: the incident log was edited or "
                                       "truncated" % (self.path, n))
                out.append(row)
                prev = h
        return out

    def _append(self, body):
        rows = self.rows()
        body = dict(body)
        body["seq"] = len(rows) + 1
        body["prev"] = rows[-1]["hash"] if rows else GENESIS
        body["hash"] = F.sha256_of(body)
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(F.canonical(body) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return body

    def record(self, component, code, severity, message, now_epoch, context=None):
        """Log one incident and feed the breaker. A log that cannot be read
        still trips the breaker before the error is raised."""
        if severity not in SEVERITIES:
            raise F.SafetyError("severity must be one of %s" % ", ".join(SEVERITIES))
        t = int(now_epoch)
        state = None
        if self.breaker is not None:
            if severity == "critical":
                state = self.breaker.trip("%s/%s: %s" % (component, code, message), t)
            elif severity == "error":
                state = self.breaker.record_error("%s/%s: %s" % (component, code, message), t)
        try:
            return self._append({"type": "incident", "at": t, "component": str(component), "code": str(code),
                                 "severity": severity, "message": str(message)[:500],
                                 "context": context or {}, "breaker": state})
        except F.StateError:
            if self.breaker is not None:
                self.breaker.trip("the incident log itself is damaged", t)
            raise

    def resolve(self, seq, reason, now_epoch):
        if not (reason or "").strip():
            raise F.SafetyError("resolving an incident needs a reason")
        rows = self.rows()
        target = [r for r in rows if r["type"] == "incident" and r["seq"] == int(seq)]
        if not target:
            raise F.SafetyError("no incident %s" % seq)
        if int(seq) in self.resolved():
            raise F.SafetyError("incident %s is already resolved" % seq)
        return self._append({"type": "resolved", "at": int(now_epoch), "ref": int(seq), "reason": reason})

    def resolved(self):
        return set(r["ref"] for r in self.rows() if r["type"] == "resolved")

    def open(self, severities=("error", "critical")):
        done = self.resolved()
        return [r for r in self.rows() if r["type"] == "incident" and r["severity"] in severities
                and r["seq"] not in done]

    def since(self, epoch):
        return [r for r in self.rows() if r["at"] >= int(epoch)]


def safe_record(state_dir, component, code, severity, message, now_epoch, context=None):
    """record() for call sites that are already failing: the incident must not
    hide the original error. Returns the row, or None if even logging failed
    (the breaker is tripped in that case when possible)."""
    try:
        return IncidentLog.for_state(state_dir).record(component, code, severity, message, now_epoch, context)
    except Exception:
        try:
            F.CircuitBreaker(paths_for_state(state_dir)["breaker"]).trip(
                "could not log %s/%s" % (component, code), int(now_epoch))
        except Exception:
            pass
        return None
