"""tradercore: shared, deterministic building blocks for the day-trader skills.

Phase 0 of the futures extension (see docs/PLAN-FUTUROS.md):

  contracts  futures specs (MES, MNQ first; ES, NQ for reference), tick math,
             contract months, expiry and roll dates, the front contract
  session    CME Globex equity-index session in New York time, holidays
  data       data provenance (synthetic / historical / delayed / realtime),
             validation, staleness, and the rule that synthetic data is never
             evidence of profitability
  safety     atomic writes, file locks, an append-only order ledger that
             refuses duplicates and freezes after a disconnection, a circuit
             breaker and a kill switch
  risk       position sizing from the drawdown that is left, not from the
             nominal account size

Standard library only, Python 3.8+. Every money and price value is a
decimal.Decimal and is written out as a string. Nothing here talks to a broker.
Simulation only.
"""

__version__ = "0.1.0"
