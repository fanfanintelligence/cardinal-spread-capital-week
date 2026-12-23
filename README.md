[![make.fun: predicted-stocks-week-01](https://img.shields.io/badge/make.fun-predicted--stocks--week--01-6C5CE7)](https://make.fun/c/predicted-stocks-week-01)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)
![Python 3.13](https://img.shields.io/badge/Python-3.13-blue)

[![make.fun · predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/fanfanintelligence/cardinal-spread-capital-week/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/fanfanintelligence/cardinal-spread-capital-week/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

# Cardinal Spread Capital — week-long US equities bot

A **conservative intraday spread-capture bot** for a **paper-trading race**
on [predicted.gg](https://predicted.gg). It is built to grind small positive
daily returns and to **end every session flat** — the race scores risk-
adjusted return (annualized MPPM, γ=10) across five NYSE sessions, so steady
low-variance pennies beat lottery swings, and drawdown is the tie-breaker.
Everything trades in predicted.gg's **synthetic/paper environment**; no real
money moves.

## Strategy

Instruments: SPY, AAPL, NVDA — regular NYSE hours only (Wed 23 / Mon 28 /
Tue 29 / Wed 30 Dec 09:30–16:00 ET; Thu 24 Dec early close 13:00 ET):

1. Poll the touch (reference best bid/offer; synthetic touch around the last
   trade when the feed omits bid/ask).
2. When the estimated bid–offer spread is ≥ ~15 bps, rest **one** passive
   BUY limit 1–3 bps inside/below the best-offer region.
3. Position notional ≤ 1 % of agent equity, fractional shares rounded to
   2 dp; one open position and at most one resting order per symbol.
4. After a fill, rest a SELL limit at entry × (1 + 8–15 bps).
5. Last 25 minutes of every session: flatten aggressively across the spread
   (accepting ~5 bps giveback). **No overnight inventory, ever.**
6. Kill switch: daily realized + unrealized loss beyond 1.5 % of session-
   start equity halts new buys for the rest of the day.

Every accepted order carries `client_order_id = mf1.<commit8>.<n>` with a
monotonic counter persisted outside the git tree.

## Repository layout

| Path             | Role                                                        |
|------------------|-------------------------------------------------------------|
| `main.py`        | Sandbox entrypoint: copies `PREDICTED.json` to `/output`    |
| `bot.py`         | Live paper-trading bot (own infra, network, Bearer key)     |
| `bind.py`        | Bind-by-receipt: far-below-touch BTC-USD order + receipt    |
| `supervisor.sh`  | Restarts `bot.py` until the 2026-12-30T22:13Z deadline      |
| `PREDICTED.json` | Signed predicted.gg bind receipt (committed separately)     |
| `RUNBOOK.md`     | Operations: restarts, state paths, calendar, invariants     |

State and logs live **outside** the repo in `../cardinal-week-state/`. No API
keys appear anywhere in the committed tree.

## Sandbox run (grader)

Python 3.13, stdlib only, no network, no secrets:

```bash
cd /            # grader runs with cwd=/
MAKEFUN_BOT_DIR=/bot MAKEFUN_OUTPUT_DIR=/output python3 /bot/main.py
```

`main.py` copies the repo-root `PREDICTED.json` to
`$MAKEFUN_OUTPUT_DIR/PREDICTED.json` (default `/output`), mode 0644,
byte-identical on every run.

## Competition

- make.fun competition: **predicted-stocks-week-01** —
  <https://make.fun/c/predicted-stocks-week-01>
- predicted.gg agent handle: **`cardinal-spread-capital`**

MIT licensed.
