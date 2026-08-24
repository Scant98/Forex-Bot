"""
Aggregates all data sources into a single dict that the SSE stream sends
to the browser every 5 seconds.

Sources (all file-based — no MT5 dependency):
  data/live_state.json     — written by the bot every cycle
  data/trade_journal.db    — trade history, signal performance
  data/adaptive_config.json — learned signal weights, lessons
"""
import json
from datetime import datetime, timezone
from pathlib import Path

BASE       = Path(__file__).parent.parent / "data"
STATE      = BASE / "live_state.json"
ACFG       = BASE / "adaptive_config.json"
MODE_FILE  = BASE / "trading_mode.json"


def _get_current_mode() -> str:
    return "auto"

SIGNAL_LABELS = {
    "market_structure": "Market Structure",
    "mtf_bos":          "MTF BOS",
    "order_block":      "Order Block",
    "fvg":              "Fair Value Gap",
    "breaker":          "Breaker Block",
    "liquidity_sweep":  "Liquidity Sweep",
    "rsi":              "RSI",
    "ma_trend":         "MA Trend",
    "breakout":         "Breakout",
    "divergence":       "Divergence",
    "adx":              "ADX",
    "supertrend":       "Supertrend",
    "ote":              "OTE Zone",
    "pattern":          "Candle Pattern",
    "currency_strength":"Ccy Strength",
    "news_sentiment":   "News Sentiment",
    # Scalping-specific signals
    "vwap":             "VWAP",
    "ema_ribbon":       "EMA Ribbon",
    "volume_spike":     "Volume Spike",
}


def _read_json(path: Path) -> dict:
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}


def _current_account_login() -> int:
    """Return the MT5 account login from the live state, or 0 if unavailable."""
    live = _read_json(STATE)
    return live.get("account", {}).get("login", 0)


def _journal_data() -> dict:
    """Pull recent trades and overall stats from SQLite journal, filtered by current account."""
    db_path = BASE / "trade_journal.db"
    if not db_path.exists():
        return {"recent_trades": [], "perf": {}, "equity_curve": [], "signal_perf": {}}

    import sqlite3
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row

    account = _current_account_login()
    # Filter by account when known; fall back to unfiltered only if account is 0.
    # Deliberately excludes NULL — those are demo_bot.py seed rows, never real trades.
    acct_filter = "AND account = ?" if account else ""
    acct_params = (account,) if account else ()

    # Recent trades
    rows = conn.execute(
        f"SELECT * FROM trades WHERE status='CLOSED' {acct_filter} ORDER BY COALESCE(exit_time, created_at, entry_time) DESC LIMIT 20",
        acct_params,
    ).fetchall()
    recent = [dict(r) for r in rows]

    # Overall stats
    row = conn.execute(
        f"""SELECT COUNT(*) total,
                  SUM(CASE WHEN outcome='TP' THEN 1 ELSE 0 END) wins,
                  SUM(CASE WHEN outcome='SL' THEN 1 ELSE 0 END) losses,
                  SUM(pnl_pips) net_pips,
                  AVG(pnl_pips) avg_pips,
                  SUM(pnl_usd) net_usd
           FROM trades WHERE status='CLOSED' {acct_filter}""",
        acct_params,
    ).fetchone()
    total  = row["total"] or 0
    wins   = row["wins"]  or 0
    losses = row["losses"] or 0
    gross_profit = conn.execute(
        f"SELECT SUM(pnl_pips) FROM trades WHERE status='CLOSED' AND pnl_pips > 0 {acct_filter}",
        acct_params,
    ).fetchone()[0] or 0
    gross_loss = abs(conn.execute(
        f"SELECT SUM(pnl_pips) FROM trades WHERE status='CLOSED' AND pnl_pips < 0 {acct_filter}",
        acct_params,
    ).fetchone()[0] or 0)
    gross_profit_usd = conn.execute(
        f"SELECT SUM(pnl_usd) FROM trades WHERE status='CLOSED' AND pnl_usd > 0 {acct_filter}",
        acct_params,
    ).fetchone()[0] or 0
    gross_loss_usd = abs(conn.execute(
        f"SELECT SUM(pnl_usd) FROM trades WHERE status='CLOSED' AND pnl_usd < 0 {acct_filter}",
        acct_params,
    ).fetchone()[0] or 0)

    perf = {
        "total_trades":  total,
        "wins":          wins,
        "losses":        losses,
        "win_rate":      round(wins / total, 4) if total > 0 else 0,
        "net_pips":      round(row["net_pips"] or 0, 1),
        "avg_pips":      round(row["avg_pips"] or 0, 2),
        "net_usd":       round(row["net_usd"] or 0, 2),
        "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss > 0 else 0,
        "profit_factor_usd": round(gross_profit_usd / gross_loss_usd, 2) if gross_loss_usd > 0 else 0,
    }

    # Equity curve (last 50 closed trades), starting from current account balance
    live_balance = _read_json(STATE).get("account", {}).get("balance", 0.0)
    curve_rows = conn.execute(
        f"SELECT pnl_pips FROM trades WHERE status='CLOSED' {acct_filter} ORDER BY COALESCE(exit_time, created_at) ASC LIMIT 50",
        acct_params,
    ).fetchall()
    # Reconstruct balance history: work backwards from current balance
    pips_list = [r["pnl_pips"] or 0 for r in curve_rows]
    running = live_balance - sum(pips_list)  # starting balance before these trades
    equity_curve = []
    for pips in pips_list:
        running += pips
        equity_curve.append(round(running, 2))

    # Signal performance
    sp_rows = conn.execute("SELECT * FROM signal_performance").fetchall()
    signal_perf = {}
    for r in sp_rows:
        n = r["total_trades"] or 0
        w = r["wins"] or 0
        signal_perf[r["signal_name"]] = {
            "total": n,
            "wins":  w,
            "win_rate": round(w / n, 3) if n > 0 else 0,
        }

    # Session performance: classify by UTC hour of entry
    # London = 07-11, NY = 13-21, Asian = 22-06
    session_perf = {"London": {"wins": 0, "total": 0}, "New York": {"wins": 0, "total": 0}, "Asian": {"wins": 0, "total": 0}}
    sess_rows = conn.execute(
        f"SELECT entry_time, outcome FROM trades WHERE status='CLOSED' {acct_filter}",
        acct_params,
    ).fetchall()
    for r in sess_rows:
        if not r["entry_time"]:
            continue
        try:
            hour = int(r["entry_time"][11:13])
        except (ValueError, IndexError):
            continue
        if 7 <= hour < 12:
            sess = "London"
        elif 13 <= hour < 22:
            sess = "New York"
        else:
            sess = "Asian"
        session_perf[sess]["total"] += 1
        if r["outcome"] == "TP":
            session_perf[sess]["wins"] += 1
    for s, d in session_perf.items():
        d["win_rate"] = round(d["wins"] / d["total"], 3) if d["total"] > 0 else 0

    # Symbol performance breakdown
    sym_perf_rows = conn.execute(
        f"""SELECT symbol,
                   COUNT(*) total,
                   SUM(CASE WHEN outcome='TP' THEN 1 ELSE 0 END) wins,
                   SUM(pnl_pips) net_pips
            FROM trades WHERE status='CLOSED' {acct_filter}
            GROUP BY symbol ORDER BY net_pips DESC""",
        acct_params,
    ).fetchall()
    symbol_perf = {}
    for r in sym_perf_rows:
        n = r["total"] or 0
        w = r["wins"] or 0
        symbol_perf[r["symbol"]] = {
            "total":    n,
            "wins":     w,
            "win_rate": round(w / n, 3) if n > 0 else 0,
            "net_pips": round(r["net_pips"] or 0, 1),
        }

    conn.close()

    # Prepend live open positions so the user sees active trades immediately.
    # Pull them from live_state.json (written by the bot every cycle).
    live_positions = _read_json(STATE).get("open_positions", [])
    open_rows = [
        {
            "ticket":           p.get("ticket"),
            "symbol":           p.get("symbol"),
            "direction":        p.get("type"),
            "status":           "OPEN",
            "entry_time":       None,
            "exit_time":        None,
            "entry_price":      p.get("open_price"),
            "exit_price":       None,
            "sl":               p.get("sl"),
            "tp":               p.get("tp"),
            "lot_size":         p.get("volume"),
            "confluence_score": None,
            "outcome":          "OPEN",
            "pnl_pips":         p.get("profit"),   # floating profit in account currency
            "lesson":           "",
        }
        for p in live_positions
    ]

    return {
        "recent_trades": open_rows + recent,
        "perf":          perf,
        "equity_curve":  equity_curve,
        "signal_perf":   signal_perf,
        "session_perf":  session_perf,
        "symbol_perf":   symbol_perf,
    }


def get_report_data(period: str = "daily") -> dict:
    """Return trade report for the given period: daily | weekly | monthly | yearly."""
    db_path = BASE / "trade_journal.db"
    if not db_path.exists():
        return {"trades": [], "stats": {}, "equity_curve": [], "period": period}

    import sqlite3
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row

    account = _current_account_login()
    acct_filter = "AND account = ?" if account else ""
    acct_params = (account,) if account else ()

    # Use exit_time (when the trade actually closed) for period filtering.
    # created_at is when the journal row was inserted, not when MT5 closed it.
    period_filter = {
        "daily":   "AND date(exit_time) = date('now')",
        "weekly":  "AND exit_time >= date('now', '-7 days')",
        "monthly": "AND strftime('%Y-%m', exit_time) = strftime('%Y-%m', 'now')",
        "yearly":  "AND strftime('%Y', exit_time) = strftime('%Y', 'now')",
    }.get(period, "AND date(exit_time) = date('now')")

    where = f"status='CLOSED' {period_filter} {acct_filter}"

    trades = [dict(r) for r in conn.execute(
        f"SELECT * FROM trades WHERE {where} ORDER BY COALESCE(exit_time, created_at) DESC",
        acct_params,
    ).fetchall()]

    row = conn.execute(
        f"""SELECT COUNT(*) total,
                   SUM(CASE WHEN outcome='TP' THEN 1 ELSE 0 END) wins,
                   SUM(CASE WHEN outcome='SL' THEN 1 ELSE 0 END) losses,
                   SUM(pnl_pips) net_pips,
                   AVG(pnl_pips) avg_pips,
                   SUM(pnl_usd) net_usd,
                   AVG(pnl_usd) avg_usd
            FROM trades WHERE {where}""",
        acct_params,
    ).fetchone()

    total  = row["total"] or 0
    wins   = row["wins"]  or 0
    losses = row["losses"] or 0

    gp = conn.execute(
        f"SELECT SUM(pnl_pips) FROM trades WHERE {where} AND pnl_pips > 0", acct_params
    ).fetchone()[0] or 0
    gl = abs(conn.execute(
        f"SELECT SUM(pnl_pips) FROM trades WHERE {where} AND pnl_pips < 0", acct_params
    ).fetchone()[0] or 0)

    # Symbol breakdown
    sym_rows = conn.execute(
        f"""SELECT symbol,
                   COUNT(*) total,
                   SUM(CASE WHEN outcome='TP' THEN 1 ELSE 0 END) wins,
                   SUM(pnl_pips) net_pips
            FROM trades WHERE {where}
            GROUP BY symbol ORDER BY net_pips DESC""",
        acct_params,
    ).fetchall()

    # Equity curve for the period, ordered by exit time (when trade actually closed)
    curve_rows = conn.execute(
        f"SELECT pnl_pips, exit_time FROM trades WHERE {where} ORDER BY exit_time ASC",
        acct_params,
    ).fetchall()
    live_balance = _read_json(STATE).get("account", {}).get("balance", 0.0)
    pips_list = [r["pnl_pips"] or 0 for r in curve_rows]
    running = live_balance - sum(pips_list)
    equity_curve = []
    curve_labels = []
    for r, pips in zip(curve_rows, pips_list):
        running += pips
        equity_curve.append(round(running, 2))
        curve_labels.append((r["exit_time"] or "")[:16])

    conn.close()
    return {
        "period":       period,
        "trades":       trades,
        "equity_curve": equity_curve,
        "curve_labels": curve_labels,
        "symbol_breakdown": [dict(r) for r in sym_rows],
        "stats": {
            "total_trades":  total,
            "wins":          wins,
            "losses":        losses,
            "win_rate":      round(wins / total, 4) if total > 0 else 0,
            "net_pips":      round(row["net_pips"] or 0, 1),
            "avg_pips":      round(row["avg_pips"] or 0, 2),
            "net_usd":       round(row["net_usd"] or 0, 2),
            "avg_usd":       round(row["avg_usd"] or 0, 2),
            "profit_factor": round(gp / gl, 2) if gl > 0 else 0,
        },
    }


def _daily_pnl(recent_trades: list[dict]) -> dict:
    """Return today's closed-trade P&L stats from the recent_trades list."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    pips = 0.0
    usd  = 0.0
    wins = 0
    losses = 0
    for t in recent_trades:
        if t.get("status") != "CLOSED":
            continue
        ts = t.get("exit_time") or t.get("entry_time") or ""
        if not ts.startswith(today):
            continue
        pips += t.get("pnl_pips") or 0
        usd  += t.get("pnl_usd")  or 0
        if t.get("outcome") == "TP":
            wins += 1
        elif t.get("outcome") == "SL":
            losses += 1
    return {"pips": round(pips, 1), "usd": round(usd, 2), "wins": wins, "losses": losses}


def get_dashboard_data() -> dict:
    """Combine all sources into the payload the browser receives."""
    live    = _read_json(STATE)
    acfg    = _read_json(ACFG)
    journal = _journal_data()

    signal_weights = acfg.get("signal_weights", {})

    # Format signal weights for the chart (labelled, sorted by weight)
    weights_sorted = sorted(
        [(SIGNAL_LABELS.get(k, k), v) for k, v in signal_weights.items()],
        key=lambda x: x[1], reverse=True,
    )

    # Daily P&L: sum of closed trade profits today
    daily_pnl = _daily_pnl(journal["recent_trades"])

    return {
        "ts":             datetime.now(timezone.utc).isoformat(),
        "bot_running":    live.get("bot_running", False),
        "account":        live.get("account", {}),
        "open_positions": live.get("open_positions", []),
        "signal_scores":  live.get("signal_scores", {}),
        "regime":         live.get("regime", "—"),
        "in_kill_zone":   live.get("in_kill_zone", False),
        "session":        live.get("session", "—"),
        "consecutive_losses": live.get("consecutive_losses", 0),
        "paused":         live.get("paused", False),
        "updated_at":     live.get("updated_at", ""),
        "perf":           journal["perf"],
        "equity_curve":   journal["equity_curve"],
        "recent_trades":  journal["recent_trades"],
        "signal_perf":    journal["signal_perf"],
        "signal_weights": {
            "labels": [w[0] for w in weights_sorted],
            "values": [w[1] for w in weights_sorted],
        },
        "mode":                     _get_current_mode(),
        "lessons":                  acfg.get("recent_lessons", [])[:6],
        "session_perf":             journal.get("session_perf", {}),
        "symbol_perf":              journal.get("symbol_perf", {}),
        "symbol_cooldowns":         live.get("symbol_cooldowns", {}),
        "daily_pnl":                daily_pnl,
        "daily_profit_target_usd":  live.get("daily_profit_target_usd", 50.0),
        "daily_loss_limit_usd":     live.get("daily_loss_limit_usd", 10.0),
    }
