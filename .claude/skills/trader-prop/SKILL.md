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

## Phase 1.1: positions, margins and recovery

- Safety margin: `risk_policy.safety_margin_pct` (template 20) of the drawdown
  and of the daily limit is never used. The buffer is what is left after it.
- One trade risks at most `max_trade_share_pct` of that internal budget
  (template 50, refused above 50 in simulation), and never more contracts
  than `max_contracts_per_trade` (template 10 micros, 1 mini), whatever the
  stop distance. A stop closer than `min_stop_ticks` is refused.
- `portfolio_limits.max_joint_day_loss_usd` stops new entries on all three
  accounts once their losses today add up to it. Exits stay allowed.
- Costs are itemised: commission to open, commission to close, exchange and
  regulatory fees per side, spread and slippage ticks. The template values
  are placeholders marked `verified: false`, and every size says so.
- `positions` lists the simulated positions with realized and unrealized
  P&L and costs, from a hash-chained journal (`state/positions.journal.jsonl`).
  `mark SYMBOL --price P` updates open P&L, equity, the peak equity and the
  intraday trailing level. `recover` rebuilds the account states from the
  journal after a crash and settles ledger orders it shows filled; running it
  twice changes nothing. `cancel-lost ORDER_ID --reason "..."` is the user's
  decision for a frozen order that never filled.
- Optional per-account limits: `weekly_loss_limit` (ISO week of the trade
  date), `review_stop_usd` (from the best closing balance, open P&L included;
  cleared only by `review-done --account ID --reason "..."`) and
  `max_trades_per_day` (entries; exits do not count).
- `profiles/conservative-sim.accounts.json`: $25 a trade with costs, $50 a day,
  $150 a week, review at $400, two entries a day per account, $150 a day for
  the three together. Copy it to `trader/accounts.json` and run `init --force`.
- `profiles/risk-0.3pct-sim.accounts.json`: $75 a trade, $150 a day per account,
  $450 together, two entries a day (weekly and review limits as above). It is
  the active config; the $25 profile is kept for comparison.
- `compare --trades FILE --profile A.json --profile B.json`: backtest and Monte
  Carlo of the profiles on the same historical trades (net P&L, drawdown,
  losing streaks, share of paths that lose the account or hit the review
  stop). Synthetic or unsourced trades, and fewer than 100 trades or 40 days,
  are refused.
- Firm profiles: `profiles/direct-funding.template.json` has every condition
  null. Fill it only from a firm's official rules; unknown values are read the
  safe way (no sizing, news restricted, automation not allowed).

## Phase 2A: experiments, firms and statistics

- Profiles for comparison (`profiles/experiments.json`): A is $25 a trade and
  $150 a week; B is $75 a trade and $150 a week, the active config; C is $75 a
  trade and $300 a week, comparison only. A file that says
  `"use": "comparison_only"` is refused as `trader/accounts.json` by every
  tool. Never raise the active weekly limit without the user.
- Firm profiles (`profiles/firms/*.firm.json`): LucidFlex, LucidDirect,
  Tradeify Growth, Tradeify Lightning, Upcomers Futures, Apex Trader Funding
  and Topstep. Every condition is pending: a value needs the page it was read
  from and a date. `prop.py firms` lists what is missing and ranks only plans
  whose conditions are verified (automation and copying across one's own
  accounts allowed, at least 3 accounts, then cost, restrictions,
  commissions). A firm's rules can only tighten the user's own limits.
- `compare` now also reports, per profile: net expectancy per trade, profit
  factor, win rate, Sharpe and Sortino (daily, annualised), every losing
  streak, an out-of-sample split (the last 30 % of days), and a Monte Carlo of
  10,000 paths by default with the risk of ruin, the share of paths where a
  payout becomes possible and the expected cost of replacing lost accounts.
  Payouts and replacement cost need a firm profile with verified values
  (`--firm`); otherwise they say pending.
- The three accounts replicate one signal: they are never treated as three
  independent strategies. Losing one means losing all three.
- No profitability figure is ever shown without verifiable historical trades.

## Phase 2A.1: incidents, calendar, ORB v1, backtest and daily audit

- Incidents (`prop.py incidents`): every operational error is logged in a
  hash-chained file. Three errors, or one critical (a damaged ledger or
  state), trip the circuit breaker: new entries stop, exits stay allowed.
  `prop.py breaker reset --reason "..."` works only when the chains are
  intact, nothing is frozen and every error is resolved with a reason.
- Economic calendar (`trader/calendar.json`, template in
  `calendar/economic-calendar.template.json`): FOMC, CPI, NFP, PCE, GDP. It
  ships EMPTY. Fill it only from the official schedules (federalreserve.gov,
  bls.gov, bea.gov), with the page and the date checked. Without verified
  coverage of a trade date, no new futures entry is allowed that day; an
  unverified event still blocks. Never type a release date from memory.
- `prop.py calendar build --manifest M --out trader/calendar.json` builds the
  calendar from official pages saved to disk (Fed, BEA, and BLS pages saved
  from a browser, since bls.gov refuses automated reads).
  `calendar/official-calendar-2022-2026.json` holds FOMC, CPI, NFP, GDP and
  PCE from 2022 with each page's SHA-256 and the 2025-2026 schedule changes;
  every type is covered from 2022-01-01 to 2026-12-09. `prop.py calendar
  verify` checks the installed file: every release blocks at its own time,
  dates outside the coverage are blocked, quiet times are allowed.
- The backtest reads the calendar's as-known view (`econcal.as_known`): every
  date or time a release was ever scheduled for also blocks, so a later
  revision (a move, a cancellation) never lets a backtest trade through. An
  original time the sources do not state blocks the whole day.
- Signals also need a known spread and enough volume. On the simulated route
  a new entry without the signal's bid and ask quotes is always blocked:
  `cost_model` in `trader/config.json` is refused there (it exists only for
  exploratory backtests). Closing orders that reduce risk never go through
  these checks; they stay reduce-only.
- ORB v1 (`strategies/orb-v1.json`): the reference strategy, versioned by its
  SHA-256. The backtest and the simulated route use the same engine
  (`tradercore.strategy`). Its numbers are not optimised and not evidence.
- ORB v2 (`strategies/orb-v2.json`): ORB v1 plus one day filter, no trade on
  an FOMC rate-decision day. For comparison only (`--spec orb-v2`); both
  versions count as trials on the same data.
- `prop.py backtest --bars FILE --root-symbol MNQ`: development days with
  walk-forward folds, a final holdout kept apart (`--holdout`, once per data
  set), every variant registered with a deflated Sharpe, `--vary` for a
  sensitivity grid, `--profile` for the profile backtest and the Monte Carlo
  of 10,000 paths. Synthetic bars need `--allow-synthetic` and are labelled
  not evidence. No result is real until it runs on verifiable historical bars.
- `--policy cost_model` (signals without bid/ask quotes: the cost model's
  estimated spread is charged) is for EXPLORATORY backtests only: the output
  says so, and the final holdout refuses it on real data. Every backtest shows
  the estimated costs per contract (not verified) and the same trades under
  higher costs (spread +1 tick, slippage +1 and +2 ticks a side, fees x1.5,
  all combined) with the extra ticks a side that erase the edge.
- Daily audit (`prop.py audit`, also at every `close-day`): live mode off,
  profile B limits, the hash chains, frozen orders, reconciliation, open
  positions, account limits, guards, open incidents, calendar coverage. It
  says OK or FAIL and writes `trader/state/audits/<date>.json`; a FAIL is an
  incident. It never fixes anything by itself.

## Safety

- Simulation only. This skill never talks to a broker and never places an
  order. Funded-account rules here are templates until the user supplies a
  firm's real rules.
- Education and tooling, not financial advice. Most people who day trade lose
  money, and most funded accounts are lost to the drawdown rule.
- No order ever goes out without the user's explicit yes for that one order.
- Three accounts trading the same signal are one strategy three times, not
  diversification: a bad day hits all three.
