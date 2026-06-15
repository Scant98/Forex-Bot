#!/usr/bin/env python3
"""
Demo bot — simulates the trading bot without an MT5 connection.
Writes realistic fake data to data/live_state.json every 15 seconds
so the dashboard can be tested on Linux.

Run alongside the dashboard:
  Terminal 1:  python3 demo_bot.py
  Terminal 2:  python3 run_dashboard.py
  Browser:     http://localhost:8080
"""
import json
import math
import random
import signal
import sqlite3
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

DATA = Path("data")
DATA.mkdir(exist_ok=True)
STATE  = DATA / "live_state.json"
DB     = DATA / "trade_journal.db"
ACFG   = DATA / "adaptive_config.json"

SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "XAUUSD"]
SESSIONS = ["London", "NY / Overlap", "Asian"]
REGIMES  = ["trending", "ranging", "normal", "volatile"]

_running = True


def stop(sig, frame):
    global _running
    _running = False


signal.signal(signal.SIGINT,  stop)
signal.signal(signal.SIGTERM, stop)


# ── SQLite setup ─────────────────────────────────────────────────────────────
def init_db():
    conn = sqlite3.connect(str(DB))
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ticket INTEGER,
        symbol TEXT,
        direction TEXT,
        entry_price REAL,
        exit_price  REAL,
        sl REAL, tp REAL,
        lot_size REAL,
        confluence_score REAL,
        regime TEXT,
        outcome TEXT,
        pnl_pips REAL,
        lesson TEXT,
        status TEXT DEFAULT 'CLOSED',
        created_at TEXT,
        exit_time  TEXT
    );
    CREATE TABLE IF NOT EXISTS signal_performance (
        signal_name TEXT PRIMARY KEY,
        total_trades INTEGER DEFAULT 0,
        wins         INTEGER DEFAULT 0
    );
    """)
    conn.commit()
    conn.close()


def seed_trades(n=25):
    """Seed some historical trades so the dashboard isn't empty."""
    conn = sqlite3.connect(str(DB))
    existing = conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0]
    if existing >= n:
        conn.close()
        return

    lessons = [
        "SWEEP_PLUS_OB: Liquidity sweep confirmed by order block",
        "HIGH_CONFLUENCE: Score >= 10 — strong multi-signal setup",
        "OTE_PLUS_OB: OTE zone aligning with order block",
        "RANGING_MARKET: ADX < 20, MA/breakout unreliable",
        "WEAK_CONFLUENCE: Score too low, entry marginal",
        "STANDARD_WIN: Clean setup with good RR",
        "FALSE_SWEEP: Sweep without confirming OB — avoided next time",
        "COUNTER_STRUCTURE: Traded against HTF bias",
    ]
    signals = ["market_structure","order_block","fvg","liquidity_sweep","rsi",
               "ma_trend","breakout","ote","pattern","divergence","adx","supertrend",
               "breaker","currency_strength","news_sentiment"]

    win_count = {s: 0 for s in signals}
    total_count = {s: 0 for s in signals}
    balance = 10_000.0
    now = datetime.now(timezone.utc)

    for i in range(n):
        sym = random.choice(SYMBOLS)
        direction = random.choice(["BUY", "SELL"])
        outcome   = "TP" if random.random() < 0.58 else "SL"
        pips      = random.uniform(15, 45) if outcome == "TP" else random.uniform(-25, -8)
        score     = random.uniform(7.5, 14.0) if outcome == "TP" else random.uniform(6.5, 10.0)
        lesson    = random.choice(lessons)
        ts        = (now - timedelta(hours=(n - i) * 4)).isoformat()
        exit_ts   = (now - timedelta(hours=(n - i) * 4 - 2)).isoformat()
        base      = {"EURUSD": 1.085, "GBPUSD": 1.27, "USDJPY": 149.5,
                     "AUDUSD": 0.654, "USDCAD": 1.36, "XAUUSD": 2320.0}[sym]
        entry     = base + random.uniform(-0.002, 0.002)
        sl        = entry - 0.002 if direction == "BUY" else entry + 0.002
        tp        = entry + 0.004 if direction == "BUY" else entry - 0.004
        balance  += pips * 0.5

        conn.execute("""
        INSERT INTO trades
          (ticket,symbol,direction,entry_price,exit_price,sl,tp,lot_size,
           confluence_score,regime,outcome,pnl_pips,lesson,status,created_at,exit_time)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'CLOSED',?,?)
        """, (
            10000 + i, sym, direction, round(entry, 5), round(entry + pips * 0.00001, 5),
            round(sl, 5), round(tp, 5), 0.10, round(score, 2),
            random.choice(REGIMES), outcome, round(pips, 1), lesson, ts, exit_ts
        ))

        # tally signal performance (random fired signals)
        fired = random.sample(signals, k=random.randint(3, 8))
        for s in fired:
            total_count[s] += 1
            if outcome == "TP":
                win_count[s] += 1

    for s in signals:
        conn.execute("""
        INSERT INTO signal_performance (signal_name, total_trades, wins)
        VALUES (?, ?, ?)
        ON CONFLICT(signal_name) DO UPDATE SET
          total_trades = total_trades + excluded.total_trades,
          wins = wins + excluded.wins
        """, (s, total_count[s], win_count[s]))

    conn.commit()
    conn.close()
    print(f"  Seeded {n} demo trades into {DB}")


def seed_adaptive_cfg():
    """Write a realistic adaptive_config.json if it doesn't exist."""
    if ACFG.exists():
        return
    weights = {
        "market_structure": 1.4, "order_block": 1.3, "fvg": 1.1,
        "liquidity_sweep": 1.2, "rsi": 0.9, "ma_trend": 0.8,
        "breakout": 0.7, "ote": 1.5, "pattern": 0.8, "divergence": 0.6,
        "adx": 1.0, "supertrend": 1.0, "breaker": 1.3,
        "currency_strength": 0.9, "news_sentiment": 1.1,
    }
    lessons = [
        f"{(datetime.now(timezone.utc) - timedelta(hours=i*6)).strftime('%Y-%m-%d %H:%M')} — "
        + random.choice([
            "OTE_PLUS_OB: Entry in OTE zone with OB confirmation is high-probability",
            "SWEEP_PLUS_OB: Sweep followed by OB reaction — best setup",
            "HIGH_CONFLUENCE: Score ≥ 10 strongly correlates with wins",
            "RANGING_MARKET: Avoided MA/breakout signals in low-ADX environment",
            "WEAK_CONFLUENCE: Raising min threshold saved a bad trade",
        ])
        for i in range(6)
    ]
    cfg = {
        "confluence_min": 7,
        "signal_weights": weights,
        "recent_lessons": lessons,
        "win_rate": 0.58,
    }
    ACFG.write_text(json.dumps(cfg, indent=2))
    print(f"  Seeded {ACFG}")


# ── Fake live state ───────────────────────────────────────────────────────────
_tick = 0
_balance = 10_247.35
_open_positions = []
_consecutive_losses = 0


def make_state():
    global _tick, _balance, _open_positions, _consecutive_losses

    _tick += 1
    hour = datetime.now(timezone.utc).hour
    in_kz = (0 <= hour < 3) or (7 <= hour < 10) or (12 <= hour < 16)
    session = ("Asian" if 0 <= hour < 3 else
               "London" if 7 <= hour < 10 else
               "NY / Overlap" if 12 <= hour < 16 else "Off-session")
    regime = REGIMES[(_tick // 4) % len(REGIMES)]

    # Slowly drift balance
    _balance += random.gauss(0, 12)
    floating = sum(p.get("profit", 0) for p in _open_positions)

    # Occasionally add/remove a position
    if len(_open_positions) < 2 and random.random() < 0.25:
        sym = random.choice(SYMBOLS)
        d   = random.choice(["BUY", "SELL"])
        base = {"EURUSD": 1.085, "GBPUSD": 1.27, "USDJPY": 149.5,
                "AUDUSD": 0.654, "USDCAD": 1.36, "XAUUSD": 2320.0}[sym]
        entry = base + random.uniform(-0.001, 0.001)
        _open_positions.append({
            "ticket": random.randint(20000, 29999),
            "symbol": sym,
            "type": d,
            "volume": 0.10,
            "open_price": round(entry, 5),
            "current_price": round(entry + random.uniform(-0.0005, 0.0010), 5),
            "sl": round(entry - 0.002 if d == "BUY" else entry + 0.002, 5),
            "tp": round(entry + 0.004 if d == "BUY" else entry - 0.004, 5),
            "profit": round(random.uniform(-25, 40), 2),
            "score": round(random.uniform(7.5, 13.0), 1),
            "open_time": (datetime.now(timezone.utc) - timedelta(minutes=random.randint(10, 180))).isoformat(),
        })
    elif _open_positions and random.random() < 0.15:
        _open_positions.pop(0)

    # Update floating P&L on open positions
    for p in _open_positions:
        p["profit"] = round(p["profit"] + random.gauss(0, 1.5), 2)
        p["current_price"] = round(p["open_price"] + random.uniform(-0.001, 0.002), 5)

    # Confluence scores — vary with sine waves to look alive
    scores = {}
    for i, sym in enumerate(SYMBOLS):
        phase = _tick * 0.3 + i * 1.1
        buy  = round(max(0, 5 + 4 * math.sin(phase)), 2)
        sell = round(max(0, 5 + 4 * math.cos(phase + 0.8)), 2)
        scores[sym] = {"BUY": buy, "SELL": sell}

    state = {
        "updated_at":     datetime.now(timezone.utc).isoformat(),
        "bot_running":    True,
        "account": {
            "balance":     round(_balance, 2),
            "equity":      round(_balance + floating, 2),
            "margin":      round(max(0, floating * -0.1), 2),
            "free_margin": round(_balance * 0.85, 2),
            "currency":    "USD",
            "leverage":    100,
        },
        "open_positions":     _open_positions,
        "signal_scores":      scores,
        "regime":             regime,
        "in_kill_zone":       in_kz,
        "session":            session,
        "consecutive_losses": _consecutive_losses,
        "paused":             _consecutive_losses >= 5,
    }

    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(STATE)


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    print("\n  Forex Bot — DEMO MODE (no MT5 required)")
    print("  Writing live state every 15 s → data/live_state.json")
    print("  Start the dashboard:  python3 run_dashboard.py")
    print("  Then open:            http://localhost:8080")
    print("  Press Ctrl+C to stop.\n")

    init_db()
    seed_trades(30)
    seed_adaptive_cfg()

    while _running:
        make_state()
        print(f"  [{datetime.now().strftime('%H:%M:%S')}] state written  "
              f"balance={_balance:.2f}  positions={len(_open_positions)}  regime={REGIMES[(_tick//4)%4]}")
        for _ in range(15):
            if not _running:
                break
            time.sleep(1)

    # Mark stopped
    if STATE.exists():
        s = json.loads(STATE.read_text())
        s["bot_running"] = False
        STATE.write_text(json.dumps(s))
    print("\n  Demo bot stopped.")


if __name__ == "__main__":
    main()
