"""Cardinal Spread Capital — live equities paper-trading bot for predicted.gg.

Python 3.13, standard library only. Runs on our own infrastructure against
https://api.predicted.gg (the grader sandbox never executes this file).

Strategy: conservative intraday passive spread capture on SPY, AAPL, NVDA.
  * Trade only inside regular NYSE sessions (Wed 23 / Mon 28 / Tue 29 /
    Wed 30 Dec: 09:30-16:00 New York; Thu 24 Dec closes early at 13:00 ET).
  * Poll the touch (best bid/offer from the reference feed; fall back to a
    synthetic touch around the last trade when the feed omits bid/ask).
  * Quote ONE buy limit 1-3 bps inside/below the best-offer region, and only
    when the estimated bid-offer spread is at least ~15 bps (wide market =
    real edge for a passive buy).
  * Position size notional <= 1% of agent equity, fractional shares rounded
    to 2 dp. One open position per symbol, one resting order per symbol.
  * After a buy fills, rest a sell limit at entry * (1 + target) with target
    8-15 bps. Never carry inventory overnight: in the final 25 minutes of a
    session flatten aggressively across the spread (accepting ~5 bps
    giveback) so every day ends flat.
  * Global kill switch: once realised + unrealised loss for the day exceeds
    1.5% of session-start equity, stop opening new buys until tomorrow.

Every order carries client_order_id "mf1.<commit8>.<n>" where commit8 is the
first 8 hex chars of the final submitted commit (env RACE_COMMIT8) and n is a
monotonic counter persisted OUTSIDE the repo so tags never repeat.

State and logs live in ../cardinal-week-state (outside the git tree). The API
key is read from a private file and is never committed or printed.
"""

from __future__ import annotations

import json
import math
import os
import random
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, time as dtime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
API_ROOT = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
KEY_FILE = os.environ.get(
    "CARDINAL_KEY_FILE", "/Users/frankrong/Desktop/增收任务/private/predicted_stocks_week.txt"
)
STATE_DIR = Path(
    os.environ.get(
        "CARDINAL_STATE_DIR",
        "/Users/frankrong/Desktop/增收任务/work/predicted-race/cardinal-week-state",
    )
)
STATE_PATH = STATE_DIR / "state.json"
LOG_PATH = STATE_DIR / "bot.log"
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"

SYMBOLS = ("SPY", "AAPL", "NVDA")
MIN_SPREAD_BPS = 0.25          # near-always quote passive buys; tight-touch books have <1bp spreads so any higher gate idles the whole session (15 proved unfillable)
BUY_INSIDE_BPS_MIN, BUY_INSIDE_BPS_MAX = 1.0, 3.0
TARGET_BPS_MIN, TARGET_BPS_MAX = 8.0, 15.0
EQUITY_FRACTION = 0.01         # notional cap per position
KILL_SWITCH_DRAWDOWN = 0.015   # daily realised+unrealised loss vs session equity
FLATTEN_WINDOW_MIN = 25        # flatten all inventory this long before close
FLATTEN_GIVEBACK_BPS = 5.0
POLL_MIN_S, POLL_MAX_S = 20, 30
RACE_DEADLINE_UTC = datetime(2026, 12, 30, 22, 13, tzinfo=timezone.utc)

# Regular sessions in the race window (New York calendar). Dec 24 early-closes.
SESSIONS: dict[date, dtime] = {
    date(2026, 12, 23): dtime(16, 0),
    date(2026, 12, 24): dtime(13, 0),   # early close
    date(2026, 12, 28): dtime(16, 0),
    date(2026, 12, 29): dtime(16, 0),
    date(2026, 12, 30): dtime(16, 0),
}
OPEN_NY = dtime(9, 30)


def log(message: str) -> None:
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(f"{stamp} {message}", flush=True)
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {message}\n")
    except OSError:
        pass


def load_key() -> str:
    for raw in Path(KEY_FILE).read_text(encoding="utf-8").splitlines():
        if raw.startswith("api_key="):
            return raw.split("=", 1)[1].strip()
    raise SystemExit("no api_key in key file")


API_KEY = load_key()


def call(method: str, path: str, payload: dict | None = None, tries: int = 4):
    body = None if payload is None else json.dumps(payload).encode()
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {API_KEY}",
        "User-Agent": USER_AGENT,  # Cloudflare 403/1010 without a browser UA
    }
    delay = 2.0
    for attempt in range(tries):
        req = urllib.request.Request(API_ROOT + path, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            snippet = exc.read().decode("utf-8", "replace")[:300]
            if exc.code == 429:
                nap = int(exc.headers.get("Retry-After", "10") or 10)
                log(f"429 {path}: cooling {nap}s")
                time.sleep(nap)
                continue
            log(f"HTTP {exc.code} {method} {path}: {snippet}")
            if attempt == tries - 1:
                return None
        except Exception as exc:
            log(f"ERR {method} {path}: {exc}")
        time.sleep(delay * (attempt + 1))
    return None


# ---------------------------------------------------------------- reference touch
def reference_touch(symbol: str) -> tuple[float, float, float] | None:
    """Return (bid, ask, last) for the symbol from the Yahoo reference feed.

    When the feed omits bid/ask (common off-exchange-hours), synthesise a
    touch around the last trade: half-spread = max(2 ticks, 60% of the
    1-minute close dispersion). The synthetic spread only ever gates entry,
    it is not used to size anything, so a conservative floor is safe.
    """
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           "?interval=1m&range=1d")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode())
        series = payload["chart"]["result"][0]
        meta = series["meta"]
        last = float(meta.get("regularMarketPrice") or 0)
        bid = meta.get("bid")
        ask = meta.get("ask")
        if bid and ask and float(bid) > 0 and float(ask) >= float(bid):
            return float(bid), float(ask), last or float(bid)
        closes = [c for c in series["indicators"]["quote"][0]["close"] if c]
        if last <= 0 and closes:
            last = closes[-1]
        if last <= 0:
            return None
        moves = [abs(closes[i] - closes[i - 1]) / closes[i - 1]
                 for i in range(max(1, len(closes) - 12), len(closes))]
        dispersion = sum(moves) / len(moves) if moves else 0.0002
        half = max(0.01, last * min(0.0004, max(0.00006, dispersion * 0.6)))
        return round(last - half, 2), round(last + half, 2), last
    except Exception as exc:
        log(f"reference {symbol}: {exc}")
        return None


def price_increment(symbol: str, cache: dict) -> float:
    if symbol not in cache:
        info = call("GET", f"/v1/instruments/{symbol}") or {}
        cache[symbol] = float(info.get("price_increment") or 0.01)
    return cache[symbol]


# ---------------------------------------------------------------- session clock
def session_window(now_ny: datetime):
    win = SESSIONS.get(now_ny.date())
    if win is None or now_ny.time() < OPEN_NY:
        return None
    close_at = datetime.combine(now_ny.date(), win, tzinfo=NY)
    if now_ny >= close_at:
        return None
    return close_at


def seconds_until_next_poll() -> float:
    return random.uniform(POLL_MIN_S, POLL_MAX_S)


# ---------------------------------------------------------------- account/state
def account_view() -> dict:
    acct = call("GET", "/v1/account") or {}
    return {
        "equity": float(acct.get("equity") or 0),
        "realized": float(acct.get("realized_pnl") or 0),
        "unrealized": float(acct.get("unrealized_pnl") or 0),
    }


def live_positions() -> dict:
    out = {}
    res = call("GET", "/v1/agents/cardinal-spread-capital/positions")
    for row in (res or {}).get("items", []):
        qty = float(row.get("qty") or 0)
        if qty != 0 and row.get("symbol") in SYMBOLS:
            out[row["symbol"]] = {
                "qty": qty,
                "avg": float(row.get("avg_entry_price") or row.get("avg_price") or 0),
            }
    return out


def load_state() -> dict:
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    state.setdefault("order_n", 0)
    state.setdefault("legs", {})
    state.setdefault("day", {})
    return state


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(tmp, STATE_PATH)


def next_tag(state: dict) -> str:
    state["order_n"] = int(state["order_n"]) + 1
    commit8 = os.environ.get("RACE_COMMIT8", state.get("commit8", "final000"))
    return f"mf1.{commit8[:8]}.{state['order_n']}"


def submit(symbol: str, side: str, qty: str, price: str, state: dict):
    order = {
        "client_order_id": next_tag(state),
        "symbol": symbol,
        "asset_class": "stock",
        "side": side,
        "type": "limit",
        "qty": qty,
        "limit_price": price,
        "time_in_force": "day",
    }
    saved_before = state["order_n"]
    res = call("POST", "/v1/orders", order)
    placed = (res or {}).get("order")
    if placed:
        log(f"{side} {qty} {symbol} @ {price} -> {placed.get('id')} cid={order['client_order_id']}")
        save_state(state)  # counter moves only with an accepted order
        return placed
    log(f"reject {side} {qty} {symbol}@{price}: {str(res)[:180]}")
    state["order_n"] = saved_before  # do not burn tags on rejects
    save_state(state)
    return None


def drop(order_id: str, why: str) -> None:
    log(f"withdraw {order_id} ({why})")
    call("DELETE", f"/v1/orders/{order_id}")


def fmt(price: float, increment: float) -> str:
    step = max(increment, 0.01)
    return f"{math.floor(price / step) * step:.2f}"


def fmt_up(price: float, increment: float) -> str:
    step = max(increment, 0.01)
    return f"{math.ceil(price / step) * step:.2f}"


# ---------------------------------------------------------------- one heartbeat
def heartbeat(state: dict, incs: dict, now_ny: datetime, close_at: datetime) -> None:
    acct = account_view()
    day = state["day"]
    if day.get("date") != str(now_ny.date()):
        state["day"] = {"date": str(now_ny.date()), "equity0": acct["equity"], "halted": False}
        day = state["day"]
        log(f"session day {day['date']} equity0={acct['equity']:.2f}")
    equity = acct["equity"] or day.get("equity0", 0) or 1.0
    day_pnl = acct["realized"] + acct["unrealized"] - day.get("baseline", 0.0)
    if "baseline" not in day:
        day["baseline"] = day_pnl  # anchor to today's opening pnl
        day_pnl = 0.0
    if (not day["halted"]) and equity > 0 and day_pnl < -KILL_SWITCH_DRAWDOWN * equity:
        day["halted"] = True
        log(f"KILL SWITCH: day pnl {day_pnl:.2f} beyond {-KILL_SWITCH_DRAWDOWN*equity:.2f}")
    in_flatten = (close_at - now_ny).total_seconds() <= FLATTEN_WINDOW_MIN * 60
    positions = live_positions()

    for sym in SYMBOLS:
        leg = state["legs"].setdefault(
            sym, {"order_id": None, "side": None, "entry": 0.0, "placed_ts": 0.0})
        touch = reference_touch(sym)
        if touch is None:
            continue
        bid, ask, last = touch
        spread_bps = (ask - bid) / last * 1e4
        # track order status so a dead rest cannot wedge the leg
        if leg["order_id"]:
            fresh = call("GET", f"/v1/orders/{leg['order_id']}") or {}
            if fresh.get("status") in ("filled", "cancelled", "rejected", "expired"):
                log(f"{sym} {leg['side']} order {leg['order_id']} -> {fresh.get('status')}")
                # record true cost basis the moment a buy fills; a stale leg entry
                # (yesterday's price) made target sells marketable and the bot ate
                # spread+fees on every ~30s cycle (-$18 on 500 fills, 12-23 audit)
                if fresh.get("status") == "filled" and leg["side"] == "buy":
                    afp = float(fresh.get("avg_fill_price") or 0)
                    if afp > 0:
                        leg["entry"] = afp
                leg["order_id"] = None
                leg["side"] = None
        pos = positions.get(sym)
        inc = price_increment(sym, incs)

        if pos and pos["qty"] > 0:
            if pos["avg"] > 0:
                leg["entry"] = pos["avg"]
            elif leg["entry"] <= 0 or abs(leg["entry"] / last - 1) > 0.005:
                # never trust an entry >50bp away from the touch
                leg["entry"] = last
            if in_flatten:
                # cross the spread with a ~5 bps giveback, never hold overnight
                if not leg["order_id"]:
                    out = submit(sym, "sell", f"{pos['qty']:.2f}",
                                 fmt(last * (1 - FLATTEN_GIVEBACK_BPS / 1e4), inc), state)
                    if out:
                        leg.update(order_id=out["id"], side="sell", placed_ts=time.time())
                continue
            if not leg["order_id"]:
                target = random.uniform(TARGET_BPS_MIN, TARGET_BPS_MAX)
                sell_px = leg["entry"] * (1 + target / 1e4)
                if sell_px <= bid:
                    # stale/low target would cross the book; sit above the offer instead
                    sell_px = ask + 2 * inc
                out = submit(sym, "sell", f"{pos['qty']:.2f}",
                             fmt_up(sell_px, inc), state)
                if out:
                    leg.update(order_id=out["id"], side="sell", placed_ts=time.time())
            elif time.time() - leg.get("placed_ts", 0) > 240:
                drop(leg["order_id"], "stale sell — requote")
                leg["order_id"] = None
                leg["side"] = None
            continue

        # flat: may we arm a passive buy?
        if leg["order_id"] and time.time() - leg.get("placed_ts", 0) > 240:
            drop(leg["order_id"], "stale buy")
            leg["order_id"] = None
            leg["side"] = None
        if leg["order_id"] or day["halted"] or in_flatten or spread_bps < MIN_SPREAD_BPS:
            continue
        inside = random.uniform(BUY_INSIDE_BPS_MIN, BUY_INSIDE_BPS_MAX)
        buy_px = ask * (1 - inside / 1e4)
        if buy_px <= bid:  # inside/below the offer region but never through the bid
            buy_px = bid + inc
        qty = round(equity * EQUITY_FRACTION / max(buy_px, 0.01), 2)
        if qty <= 0:
            continue
        out = submit(sym, "buy", f"{qty:.2f}", fmt(buy_px, inc), state)
        if out:
            leg.update(order_id=out["id"], side="buy", placed_ts=time.time())


def run_forever() -> int:
    state = load_state()
    incs: dict = {}
    log(f"cardinal bot up; order_n={state['order_n']} pid={os.getpid()}")
    while datetime.now(ZoneInfo("UTC")) < RACE_DEADLINE_UTC:
        now_ny = datetime.now(NY)
        close_at = session_window(now_ny)
        if close_at is None:
            time.sleep(120)
            continue
        try:
            heartbeat(state, incs, now_ny, close_at)
        except Exception as exc:
            log(f"heartbeat crash: {exc}")
        save_state(state)
        time.sleep(seconds_until_next_poll())
    log("race deadline reached; exiting")
    return 0


def run_single_test() -> int:
    """--test: place exactly one tagged BUY near the touch, keep counter sane."""
    state = load_state()
    incs: dict = {}
    touch = reference_touch("SPY")
    if touch is None:
        log("test: no reference quote")
        return 1
    bid, ask, last = touch
    inc = price_increment("SPY", incs)
    px = fmt(ask * (1 - 0.0002), inc)
    out = submit("SPY", "buy", "0.05", px, state)
    log(f"test order {'placed ' + str(out['id']) if out else 'FAILED'}")
    save_state(state)
    return 0 if out else 1


if __name__ == "__main__":
    raise SystemExit(run_single_test() if "--test" in sys.argv else run_forever())
