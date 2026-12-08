---
name: trader-prop
description: >-
  Funded Account Manager (simulation). Runs three independent simulated
  $50,000 funded accounts, direct funding first, and sizes every futures
  trade on the drawdown that is LEFT, not on the nominal $50,000: trailing
  end-of-day, trailing intraday or static drawdown, an optional daily loss
  limit and lock level, max contracts, commissions and slippage. Prints each
  account's liquidation level, drawdown left, buffer and per-trade budget,
  then a contract count with the limit that bound it, all in exact decimals
  with an inputs hash so anyone can repeat it. Blocks on a breached account,
  a hit daily limit, the kill switch, a tripped circuit breaker, a closed
  market or an order still waiting for an answer. Records simulated P&L and
  closes the day. Never talks to a broker. Use when the user says "size this
  MNQ trade", "how much can I risk", "how much drawdown is left", "status of
  my funded accounts", "record the trade", "close the day", "stop
  everything", or after /trader-contracts.
argument-hint: "[status | size SYMBOL | record | close-day | kill]"
---

# trader-prop

A funded $50,000 account is not $50,000 of risk capital. What can be lost is
the distance from the balance to the liquidation level the firm sets, often
$2,000 to $2,500, and it may trail the best balance. This skill sizes every
trade on that distance, for three separate simulated accounts.

`${CLAUDE_SKILL_DIR}` below is this skill's folder. It needs the shared
library in `../trader-core`, installed next to it.

```bash
python3 "${CLAUDE_SKILL_DIR}/prop.py" init                     # trader/accounts.json + 3 states
python3 "${CLAUDE_SKILL_DIR}/prop.py" status
python3 "${CLAUDE_SKILL_DIR}/prop.py" size MNQ --side buy --entry 21000.25 --stop 20990.25
python3 "${CLAUDE_SKILL_DIR}/prop.py" size MES --side sell --entry 6000 --stop 6006 --account sim-2
python3 "${CLAUDE_SKILL_DIR}/prop.py" record --account sim-1 --pnl -52.50 --note "stop hit"
python3 "${CLAUDE_SKILL_DIR}/prop.py" close-day --date 2026-12-08
python3 "${CLAUDE_SKILL_DIR}/prop.py" kill on --reason "feed down"
```

`--now "2026-12-08 10:00"` (New York) pins the clock so a run can be repeated.

## The rules file

`trader/accounts.json` (made from `accounts.example.json`) says
`"mode": "simulation"` and lists the three accounts. The template numbers
are placeholders, not any real firm's: $2,000 trailing end-of-day drawdown
that locks at $50,100, a $1,000 daily limit, up to 20 MNQ or MES, 10 % of
the buffer per trade capped at $200, $1.00 commission and 2 ticks of
slippage per micro. When the user picks a firm, replace them with the
firm's published rules, account by account. Never put keys or passwords in it.

## How a size is worked out

```
liquidation   = best balance (or start) - drawdown, capped by lock_at
drawdown left = balance - liquidation
daily left    = daily limit + today's P&L
buffer        = min(drawdown left, daily left) - risk already open
budget        = min(buffer x pct / 100, max per trade)
per contract  = ticks to stop x tick value + slippage + commission
contracts     = floor(budget / per contract), capped by max contracts
```

Example, a fresh template account: drawdown left $2,000, daily left $1,000,
buffer $1,000, budget $100. MNQ long 21000.25, stop 20990.25: 40 ticks x
$0.50 = $20 + $1 slippage + $1 commission = $22 a contract, 4 contracts,
$88 at the stop: 4.4 % of the drawdown left (0.17 % of the nominal balance).

## Steps

1. `status` first. Read out each account's drawdown left and budget. Say
   plainly that the nominal $50,000 is not the risk capital.
2. Check the time with `/trader-contracts session`.
3. `size` with the plan's entry and stop. Show each account's verdict, the
   size, what bound it and the max loss as a share of the drawdown left.
4. A BLOCK is final for that account. Explain the reason; never resize around
   it or suggest moving the stop to fit.
5. After a simulated fill closes, `record` the P&L on that account only.
   At the end of the session, `close-day`.
6. Anything wrong (data feed down, an unexpected error, an order without an
   answer): `kill on` with the reason, and tell the user. Only the user turns
   it off, with a reason.

## Protections

- Each account has its own state file, written atomically under a lock. A
  damaged file stops the tool; it is never reset quietly.
- An order that was submitted and has no final answer freezes its account
  (see `tradercore.safety.OrderLedger`) until it is reconciled.
- The same order on the same day always gets the same id, so a retry cannot
  become a second order.

## Safety

- Simulation only. This skill never talks to a broker and never places an
  order. Funded-account rules here are templates until the user supplies a
  firm's real rules.
- Education and tooling, not financial advice. Most people who day trade lose
  money, and most funded accounts are lost to the drawdown rule.
- No order ever goes out without the user's explicit yes for that one order.
- Three accounts trading the same signal are one strategy three times, not
  diversification: a bad day hits all three.
