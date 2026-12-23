---
name: trader-contracts
description: >-
  Futures Contract Desk. Exact facts for the micro and mini equity-index
  futures this pack trades, MNQ and MES first (then NQ and ES): tick size,
  tick value, point value, the contract months, the third-Friday expiry, the
  roll date and which contract is the front one on any day. Says whether CME
  Globex is open, in the daily halt or closed for the weekend, which trade
  date a time belongs to, and refuses US holidays until their CME hours are
  verified. Turns an entry and a stop into ticks and dollars per contract
  with exact decimals, refusing prices off the tick grid. Simulation only;
  it never places anything. Use when the user says "what is a tick worth on
  MNQ", "which MES contract do I trade", "when does it roll", "is the
  futures market open", "how much is 20 points on MES", or before sizing a
  futures trade with /trader-prop.
argument-hint: "[MNQ | MES | NQ | ES]"
---

# trader-contracts

The contract desk is the foundation for futures in this pack. Every other
futures calculation (sizing, risk, alerts, backtests) takes its numbers from
here, so they are exact and the same everywhere.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).
It needs the shared library in `../trader-core`, installed next to it.

```bash
python3 "${CLAUDE_SKILL_DIR}/contracts.py" spec                          # MNQ, MES, ES, NQ
python3 "${CLAUDE_SKILL_DIR}/contracts.py" spec MNQ --json
python3 "${CLAUDE_SKILL_DIR}/contracts.py" front MES --date 2026-12-08   # MESZ26
python3 "${CLAUDE_SKILL_DIR}/contracts.py" session --now "2026-12-08 10:00"
python3 "${CLAUDE_SKILL_DIR}/contracts.py" risk MNQ --side buy --entry 21000.25 --stop 20980.25 --qty 2
```

## The contracts

| root | name | tick | tick value | 1 point |
| --- | --- | --- | --- | --- |
| MNQ | Micro E-mini Nasdaq-100 | 0.25 | $0.50 | $2 |
| MES | Micro E-mini S&P 500 | 0.25 | $1.25 | $5 |
| NQ | E-mini Nasdaq-100 | 0.25 | $5.00 | $20 |
| ES | E-mini S&P 500 | 0.25 | $12.50 | $50 |

MNQ and MES come first: a micro is one tenth of the mini, so a small funded
account can size in steps small enough to respect its drawdown.

Months are March, June, September and December (H, M, U, Z). The last
trading day is the third Friday. The front contract changes on the roll
date, the second Thursday of the contract month (eight days before expiry).
Codes look like `MESZ26`; `MESZ6` and `MESZ2026` are read the same way.

## The session (New York time)

- Open Sunday 18:00 to Friday 17:00, with a halt every day from 17:00 to 18:00.
- A session that opens at 18:00 belongs to the next weekday's trade date.
- 9:30 to 16:00 is labelled `rth` (regular hours); the rest is `eth`.
- NYSE holidays and early-close days are marked `holiday_unverified` and are
  NOT tradable: CME's hours on those days change every year and this tool does
  not guess them. `--allow-unverified-holidays` only after checking CME's
  holiday calendar. Years without a calendar (after 2027) are not tradable.

## Steps

1. Asked about a contract: run `spec` and answer with the table values.
2. Asked which contract to trade: run `front` with the date. Near a roll,
   say both contracts and the roll date.
3. Before any futures plan: run `session` with the time. If it says NOT
   tradable, say why and stop.
4. Asked what a stop costs: run `risk`. It refuses a price off the tick grid
   and a stop on the wrong side of the entry. Explain that commissions and
   slippage are added by `/trader-prop`.
5. Hand sizing to `/trader-prop`, which sizes on the drawdown left in each
   simulated account.

## Rules

- Prices are exact decimals. A price off the 0.25 grid is an error, never
  rounded quietly. When rounding is needed it is explicit, and stops round
  away from the entry (risk can only look larger).
- Never invent a contract spec or a holiday schedule. If it is not in the
  table, say so.
- Dates and times are New York time. Say which time zone you mean.

## Phase 2A: historical data (Databento), checks and storage

`data.py` prepares the official Databento historical API for CME Globex
(dataset GLBX.MDP3) on MNQ, MES, NQ and ES: one-minute bars (ohlcv-1m), every
trade (trades), best bid and ask (mbp-1), 10 book levels (mbp-10), every order
(mbo), plus definitions and trading status. The endpoint names and fields come
from Databento's official Python client; no call has been made yet.

```bash
python3 "${CLAUDE_SKILL_DIR}/data.py" plan            # 6, 12, 24, 60 month budgets: all "pending", nothing sent
python3 "${CLAUDE_SKILL_DIR}/data.py" estimate        # metadata.get_cost; needs the user's key
python3 "${CLAUDE_SKILL_DIR}/data.py" check --csv bars.csv --root-symbol MNQ --quotes mbp1.csv
python3 "${CLAUDE_SKILL_DIR}/data.py" store --csv bars.csv --schema ohlcv-1m --symbol MNQ.v.0 --day 2026-12-18 --source "..."
```

- Money: the authorized budget is 0 USD. `download` is refused before anything
  is sent unless `trader/data/databento.json` enables downloads, sets a budget
  above 0, a cost was quoted first and it fits. Never raise the budget for the
  user; only the user edits that file.
- The key: only from the environment variable `DATABENTO_API_KEY` or the
  environment's credential form. Never ask for it in the chat, never write it
  to a file, never print it.
- Checks (`check`): duplicates, out-of-order times, impossible bars, prices
  off the tick grid, bars in the halt or the weekend, holidays and early
  closes (CME hours unverified), late records, a stale feed, data after a
  contract's expiry, rolls of a continuous series and the price jump at each.
- A missing minute is classified, never assumed: `no_trades` only when quotes
  prove the book was live, `feed_failure` when the vendor marks the day or
  the tick feed has a sequence hole, `feed_failure_suspected` when every
  instrument is silent in regular hours, `trading_halt`, `holiday_unverified`,
  or `unexplained`. Rejected data is never evidence.
- Storage is Parquet (optional `pyarrow`), one file per day, with a manifest
  holding the source and a SHA-256; a changed file is refused.

## Phase 2A.1: quarantine, quotes and NinjaTrader files

- Rejected data goes to quarantine: `store` and `check --quarantine` copy the
  file byte for byte to `trader/data/_quarantine/` with the reason and a
  warning incident. Quarantined files are never read as data.
- `quotes --csv mbp1.csv --root-symbol MNQ`: crossed or locked books, one
  sided quotes (never filled in), zero sizes, prices off the tick grid and
  the spread per minute against `--max-spread-ticks` (default 2, an internal
  choice, not a market fact).
- `import-nt --file "MNQ 03-27.Last.txt" --tz America/New_York --stamp end
  --provider "..."`: reads a NinjaTrader Desktop export file (bars or ticks)
  without connecting to anything. The time zone and the bar stamp must be
  said; a bad line rejects the whole file. Minutes without trades are never
  invented. The layouts follow the official NinjaTrader 8 help guide (bars,
  ticks with or without a fraction, Tick Replay; the data type Last, Bid or
  Ask from the file name; exports are UTC with end-of-bar stamps). Bid and
  Ask tick files can be added with `--bid` and `--ask` for the spread check.
  `format_verified` stays false until a real export is checked.

## Verification status

`contracts.py verify` lists every fact these tools use (the four specs, the
contract months, the expiry rule, Globex hours, holidays, fees, price limits)
with its status. All are PENDING: the CME site could not be reached when this
was built, and nothing was marked verified from memory. The roll date is a
convention, not an exchange rule. Holidays stay refused until CME's holiday
calendar is checked.

## Safety

- Simulation only. Nothing in this skill places, sends or simulates an order.
- Education and tooling, not financial advice. Futures are leveraged: a small
  move can cost more than expected, and a stop can fill worse than its price.
- No order ever goes out without the user's explicit yes for that one order,
  and in this phase no order goes out at all.
- Check contract specs and holiday hours against CME before relying on them
  with real money.
