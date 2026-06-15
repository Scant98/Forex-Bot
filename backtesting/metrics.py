"""
Performance metrics computed from a list of BacktestTrade objects.
"""
import math
import pandas as pd
from backtesting.trade_simulator import BacktestTrade


def compute_metrics(trades: list[BacktestTrade], initial_balance: float = 10_000.0) -> dict:
    if not trades:
        return {"error": "No trades to analyse"}

    wins   = [t for t in trades if t.pnl_pips > 0]
    losses = [t for t in trades if t.pnl_pips <= 0]

    total       = len(trades)
    win_count   = len(wins)
    loss_count  = len(losses)
    win_rate    = win_count / total * 100

    avg_win  = sum(t.pnl_pips for t in wins)   / max(win_count, 1)
    avg_loss = sum(t.pnl_pips for t in losses) / max(loss_count, 1)

    gross_profit = sum(t.pnl_pips for t in wins)
    gross_loss   = abs(sum(t.pnl_pips for t in losses))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf")
    net_pips      = gross_profit - gross_loss

    # Expectancy: expected pips per trade
    expectancy = (win_rate / 100 * avg_win) + ((1 - win_rate / 100) * avg_loss)

    # Equity curve and drawdown
    equity  = initial_balance
    peak    = initial_balance
    max_dd  = 0.0
    equity_curve = []

    pip_value = 10.0  # approximate USD per pip per standard lot (1.0 lot)
    for t in trades:
        pnl = t.pnl_pips * pip_value * t.lot_size
        equity += pnl
        equity_curve.append(equity)
        if equity > peak:
            peak = equity
        dd = (peak - equity) / peak * 100
        if dd > max_dd:
            max_dd = dd

    final_balance = equity
    total_return  = (final_balance - initial_balance) / initial_balance * 100

    # Sharpe ratio (annualised, assumes ~250 trading days, avg 2 trades/day)
    pnl_series = pd.Series([t.pnl_pips for t in trades])
    sharpe = 0.0
    if pnl_series.std() > 0:
        sharpe = (pnl_series.mean() / pnl_series.std()) * math.sqrt(len(trades))

    # Outcome breakdown
    tp_count      = sum(1 for t in trades if t.outcome == "TP")
    sl_count      = sum(1 for t in trades if t.outcome == "SL")
    timeout_count = sum(1 for t in trades if t.outcome == "TIMEOUT")

    # Average trade duration
    durations = []
    for t in trades:
        if t.entry_time and t.exit_time:
            durations.append((t.exit_time - t.entry_time).total_seconds() / 3600)
    avg_duration_h = sum(durations) / len(durations) if durations else 0

    return {
        "total_trades":     total,
        "wins":             win_count,
        "losses":           loss_count,
        "win_rate_pct":     round(win_rate, 2),
        "tp_count":         tp_count,
        "sl_count":         sl_count,
        "timeout_count":    timeout_count,
        "avg_win_pips":     round(avg_win, 2),
        "avg_loss_pips":    round(avg_loss, 2),
        "profit_factor":    round(profit_factor, 3),
        "net_pips":         round(net_pips, 2),
        "expectancy_pips":  round(expectancy, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "total_return_pct": round(total_return, 2),
        "sharpe_ratio":     round(sharpe, 3),
        "initial_balance":  initial_balance,
        "final_balance":    round(final_balance, 2),
        "avg_trade_hours":  round(avg_duration_h, 1),
        "equity_curve":     equity_curve,
    }
