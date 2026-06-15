"""
Persistent trade journal backed by SQLite.

Stores every trade the bot takes — both entry context (signals that fired,
market regime, confluence score) and exit outcome (SL/TP/manual, pnl, lesson).

This is the ground truth the learning system reads to improve itself.
The DB file lives at data/trade_journal.db and survives bot restarts.
"""
import sqlite3
import json
from datetime import datetime, timezone
from pathlib import Path
from utils.logger import logger

DB_PATH = Path(__file__).parent.parent / "data" / "trade_journal.db"

# All signals tracked — must match the keys used in confluence.py signals_fired dict
SIGNAL_KEYS = [
    "market_structure", "mtf_bos", "order_block", "fvg", "breaker",
    "liquidity_sweep", "rsi", "ma_trend", "breakout", "divergence",
    "adx", "supertrend", "ote", "pattern", "currency_strength", "news_sentiment",
    # Scalping-specific signals (added to track performance independently)
    "vwap", "ema_ribbon", "volume_spike",
]

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS trades (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket          INTEGER UNIQUE,
    account         INTEGER,
    symbol          TEXT NOT NULL,
    direction       TEXT NOT NULL,
    status          TEXT DEFAULT 'OPEN',
    entry_time      TEXT,
    entry_price     REAL,
    sl              REAL,
    tp              REAL,
    lot_size        REAL,
    confluence_score INTEGER,
    {", ".join(f"sig_{k} INTEGER DEFAULT 0" for k in SIGNAL_KEYS)},
    htf_trend       TEXT,
    regime          TEXT,
    reasons         TEXT,
    exit_time       TEXT,
    exit_price      REAL,
    outcome         TEXT,
    pnl_pips        REAL,
    lesson          TEXT,
    pnl_usd         REAL,
    created_at      TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS signal_performance (
    signal_name  TEXT PRIMARY KEY,
    total_trades INTEGER DEFAULT 0,
    wins         INTEGER DEFAULT 0,
    weight       REAL    DEFAULT 1.0,
    last_updated TEXT    DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS regime_performance (
    regime       TEXT PRIMARY KEY,
    total_trades INTEGER DEFAULT 0,
    wins         INTEGER DEFAULT 0,
    last_updated TEXT    DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS lessons (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id     INTEGER,
    symbol       TEXT,
    regime       TEXT,
    outcome      TEXT,
    description  TEXT,
    created_at   TEXT DEFAULT (datetime('now')),
    FOREIGN KEY (trade_id) REFERENCES trades(id)
);
"""


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)
    # migrate: add missing columns if they don't exist yet
    trades_cols = {r[1] for r in conn.execute("PRAGMA table_info(trades)").fetchall()}
    if "account" not in trades_cols:
        conn.execute("ALTER TABLE trades ADD COLUMN account INTEGER")
    if "pnl_usd" not in trades_cols:
        conn.execute("ALTER TABLE trades ADD COLUMN pnl_usd REAL")
    # Auto-add any signal columns not yet in the schema
    for _sig in SIGNAL_KEYS:
        col = f"sig_{_sig}"
        if col not in trades_cols:
            conn.execute(f"ALTER TABLE trades ADD COLUMN {col} INTEGER DEFAULT 0")
    # Ensure signal_performance rows exist for all signals
    for _sig in SIGNAL_KEYS:
        conn.execute(
            "INSERT OR IGNORE INTO signal_performance (signal_name, total_trades, wins) VALUES (?, 0, 0)",
            (_sig,),
        )

    sp_cols = {r[1] for r in conn.execute("PRAGMA table_info(signal_performance)").fetchall()}
    if "last_updated" not in sp_cols:
        conn.execute("ALTER TABLE signal_performance ADD COLUMN last_updated TEXT")

    rp_cols = {r[1] for r in conn.execute("PRAGMA table_info(regime_performance)").fetchall()}
    if "last_updated" not in rp_cols:
        conn.execute("ALTER TABLE regime_performance ADD COLUMN last_updated TEXT")

    conn.commit()
    return conn


def record_entry(
    ticket:          int,
    symbol:          str,
    direction:       str,
    entry_price:     float,
    sl:              float,
    tp:              float,
    lot_size:        float,
    score:           int,
    signals_fired:   dict,
    htf_trend:       str,
    regime:          str,
    reasons:         list[str],
    account:         int = 0,
) -> int:
    """Insert an open trade record. Returns the row id."""
    conn = _connect()
    sig_cols = ", ".join(f"sig_{k}" for k in SIGNAL_KEYS)
    sig_vals = ", ".join(str(signals_fired.get(k, 0)) for k in SIGNAL_KEYS)
    now_iso  = datetime.now(timezone.utc).isoformat()
    try:
        cur = conn.execute(
            f"""
            INSERT OR IGNORE INTO trades
              (ticket, account, symbol, direction, status, entry_time, entry_price,
               sl, tp, lot_size, confluence_score,
               {sig_cols}, htf_trend, regime, reasons, created_at)
            VALUES
              (?, ?, ?, ?, 'OPEN', ?, ?, ?, ?, ?, ?,
               {sig_vals}, ?, ?, ?, ?)
            """,
            (ticket, account, symbol, direction,
             now_iso,
             entry_price, sl, tp, lot_size, score,
             htf_trend, regime, " | ".join(reasons), now_iso),
        )
        conn.commit()
        row_id = cur.lastrowid
        logger.debug(f"[JOURNAL] Entry recorded: {symbol} {direction} ticket={ticket} id={row_id}")
        return row_id or 0
    finally:
        conn.close()


def record_exit(
    ticket:     int,
    exit_price: float,
    exit_time:  str,
    outcome:    str,
    pnl_pips:   float,
    lesson:     str = "",
    pnl_usd:    float = 0.0,
) -> None:
    """Update a trade record with its exit data."""
    conn = _connect()
    try:
        conn.execute(
            """
            UPDATE trades SET
              status='CLOSED', exit_price=?, exit_time=?,
              outcome=?, pnl_pips=?, pnl_usd=?, lesson=?
            WHERE ticket=?
            """,
            (exit_price, exit_time, outcome, pnl_pips, pnl_usd, lesson, ticket),
        )
        conn.commit()
        logger.debug(f"[JOURNAL] Exit recorded: ticket={ticket} {outcome} {pnl_pips:+.1f}pips ${pnl_usd:+.2f}")
    finally:
        conn.close()


def save_lesson(trade_id: int, symbol: str, regime: str, outcome: str, description: str) -> None:
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO lessons (trade_id, symbol, regime, outcome, description) VALUES (?,?,?,?,?)",
            (trade_id, symbol, regime, outcome, description),
        )
        conn.commit()
    finally:
        conn.close()


def update_signal_performance(signal_name: str, won: bool) -> None:
    conn = _connect()
    try:
        conn.execute(
            """
            INSERT INTO signal_performance (signal_name, total_trades, wins)
            VALUES (?, 1, ?)
            ON CONFLICT(signal_name) DO UPDATE SET
              total_trades = total_trades + 1,
              wins         = wins + ?,
              last_updated = datetime('now')
            """,
            (signal_name, 1 if won else 0, 1 if won else 0),
        )
        conn.commit()
    finally:
        conn.close()


def update_regime_performance(regime: str, won: bool) -> None:
    conn = _connect()
    try:
        conn.execute(
            """
            INSERT INTO regime_performance (regime, total_trades, wins)
            VALUES (?, 1, ?)
            ON CONFLICT(regime) DO UPDATE SET
              total_trades = total_trades + 1,
              wins         = wins + ?,
              last_updated = datetime('now')
            """,
            (regime, 1 if won else 0, 1 if won else 0),
        )
        conn.commit()
    finally:
        conn.close()


def get_open_ticket_ids() -> list[int]:
    conn = _connect()
    try:
        rows = conn.execute("SELECT ticket FROM trades WHERE status='OPEN'").fetchall()
        return [r["ticket"] for r in rows]
    finally:
        conn.close()


def get_trade_by_ticket(ticket: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM trades WHERE ticket=?", (ticket,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_signal_performance() -> dict[str, dict]:
    conn = _connect()
    try:
        rows = conn.execute("SELECT * FROM signal_performance").fetchall()
        return {r["signal_name"]: dict(r) for r in rows}
    finally:
        conn.close()


def get_regime_performance() -> dict[str, dict]:
    conn = _connect()
    try:
        rows = conn.execute("SELECT * FROM regime_performance").fetchall()
        return {r["regime"]: dict(r) for r in rows}
    finally:
        conn.close()


def get_recent_trades(n: int = 50) -> list[dict]:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM trades WHERE status='CLOSED' ORDER BY created_at DESC LIMIT ?", (n,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_symbol_stats(symbol: str) -> dict:
    """Return win-rate and trade count for a specific symbol (all-time)."""
    conn = _connect()
    try:
        row = conn.execute(
            """SELECT COUNT(*) total,
                      SUM(CASE WHEN outcome='TP' THEN 1 ELSE 0 END) wins
               FROM trades WHERE status='CLOSED' AND symbol=?""",
            (symbol,),
        ).fetchone()
        total = row["total"] or 0
        wins  = row["wins"]  or 0
        return {"total": total, "win_rate": wins / total if total > 0 else 0.5}
    finally:
        conn.close()


def get_consecutive_losses() -> int:
    """Count consecutive SL outcomes from most recent trade backward."""
    trades = get_recent_trades(20)
    count = 0
    for t in trades:
        if t.get("outcome") == "SL":
            count += 1
        else:
            break
    return count


def get_symbol_consecutive_losses(symbol: str) -> int:
    """Count consecutive SL outcomes for a specific symbol (most recent first)."""
    conn = _connect()
    try:
        rows = conn.execute(
            """SELECT outcome FROM trades
               WHERE symbol=? AND status='CLOSED'
               ORDER BY COALESCE(exit_time, entry_time) DESC LIMIT 10""",
            (symbol,),
        ).fetchall()
        count = 0
        for r in rows:
            if r["outcome"] == "SL":
                count += 1
            else:
                break
        return count
    finally:
        conn.close()


def get_overall_stats() -> dict:
    conn = _connect()
    try:
        row = conn.execute(
            """SELECT COUNT(*) as total,
                      SUM(CASE WHEN outcome='TP' THEN 1 ELSE 0 END) as wins,
                      SUM(CASE WHEN outcome='SL' THEN 1 ELSE 0 END) as losses,
                      AVG(pnl_pips) as avg_pips
               FROM trades WHERE status='CLOSED'"""
        ).fetchone()
        total  = row["total"] or 0
        wins   = row["wins"]  or 0
        return {
            "total": total,
            "wins":  wins,
            "losses": row["losses"] or 0,
            "win_rate": wins / total if total > 0 else 0.5,
            "avg_pips": row["avg_pips"] or 0.0,
        }
    finally:
        conn.close()


def get_recent_lessons(n: int = 5) -> list[str]:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT description FROM lessons ORDER BY created_at DESC LIMIT ?", (n,)
        ).fetchall()
        return [r["description"] for r in rows]
    finally:
        conn.close()
