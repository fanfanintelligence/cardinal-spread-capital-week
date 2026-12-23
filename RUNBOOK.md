# RUNBOOK — Cardinal Spread Capital (predicted-stocks-week-01)

## Deadlines & sessions

- Race deadline: **2026-12-30T22:13Z** (UTC). Supervisor exits at this epoch.
- Trading sessions (New York time, regular hours only):
  - Wed 2026-12-23 09:30–16:00
  - Thu 2026-12-24 09:30–**13:00** (early close)
  - Mon 2026-12-28 09:30–16:00
  - Tue 2026-12-29 09:30–16:00
  - Wed 2026-12-30 09:30–16:00
- Closed Fri 2026-12-25 and weekends.

## Invariants

1. **Flatten-before-close**: every session ends with zero inventory — in the
   last 25 minutes all longs are sold across the spread (≤ ~5 bps giveback).
2. **Tagging**: every race order carries
   `client_order_id = mf1.<commit8>.<n>`; `commit8` = first 8 hex chars of
   the FINAL submitted commit (`RACE_COMMIT8` env), `n` monotonic, persisted
   in the state file. Never reset `n`.
3. **Kill switch**: daily realized+unrealized loss > 1.5 % of session-start
   equity halts new buys until the next session.
4. **No secrets in git**: the Bearer key lives only in
   `/Users/frankrong/Desktop/增收任务/private/predicted_stocks_week.txt`.

## Paths

| Item            | Path |
|-----------------|------|
| Repo            | `.../work/predicted-race/cardinal-week-repo` |
| State           | `.../work/predicted-race/cardinal-week-state/state.json` |
| Bot log         | `.../work/predicted-race/cardinal-week-state/bot.log` |
| Supervisor log  | `.../work/predicted-race/cardinal-week-state/supervisor.log` |

## Start / restart

```bash
cd .../work/predicted-race/cardinal-week-repo
export RACE_COMMIT8=$(git rev-parse HEAD | cut -c1-8)   # final submitted commit
nohup ./supervisor.sh >>../cardinal-week-state/supervisor.log 2>&1 &
```

Single smoke order (one tagged BUY, then exit; counter stays consistent):

```bash
python3 bot.py --test
```

Stop: `pkill -f 'cardinal-week-repo/(supervisor.sh|bot.py)'` — then flatten
manually via `python3 bot.py --test`-style sells if any position is open.

## Bind

`python3 bind.py` places the 24/7 far-below-touch BTC-USD buy
(qty 0.0001 @ 1.00, GTC) whose `client_order_id` is the deterministic nonce
`mf1:` + first 40 chars of lowercase unpadded RFC 4648 base32 of
sha256(`"makefun predicted bind v1\n" + slug + "\n" + makefun_account_id +
"\n" + agent_id`), then writes `{handle, order, nonce, receipt}` to
`PREDICTED.json` at the repo root (< 16 KiB). Re-runs are idempotent: an
"order already exists" reply reuses the resting bind order and refetches the
signed receipt. The bind order never fills, so `out_of_class_fills` stays 0.

Env needed: `CT_API_KEY` (or the private key file), `MAKEFUN_ACCOUNT_ID`,
`PREDICTED_AGENT_ID=agt_edzubo2brxshgiukmykx7rgtca`,
`PREDICTED_AGENT_HANDLE=cardinal-spread-capital`.

## Grader sandbox

`MAKEFUN_BOT_DIR=/bot MAKEFUN_OUTPUT_DIR=/output python3 /bot/main.py` run
twice from `cwd=/` must produce byte-identical `/output/PREDICTED.json`.
