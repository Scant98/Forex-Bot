"""
Prints a formatted backtest report to terminal and optionally saves to CSV/PNG.
"""
import subprocess
import pandas as pd
import matplotlib
matplotlib.use("Agg")   # non-interactive backend — works without a display
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
from pathlib import Path
from backtesting.trade_simulator import BacktestTrade


_LINE = "─" * 60


def print_report(metrics: dict, symbol: str, date_from: str, date_to: str) -> None:
    if "error" in metrics:
        print(f"\n  No results: {metrics['error']}\n")
        return

    pf_str = f"{metrics['profit_factor']:.3f}" if metrics["profit_factor"] != float("inf") else "∞"

    print(f"\n{'═' * 60}")
    print(f"  BACKTEST REPORT — {symbol}  ({date_from} → {date_to})")
    print(f"{'═' * 60}")
    print(f"  Total Trades      : {metrics['total_trades']}")
    print(f"  Win Rate          : {metrics['win_rate_pct']:.1f}%  ({metrics['wins']}W / {metrics['losses']}L)")
    print(f"  TP / SL / Timeout : {metrics['tp_count']} / {metrics['sl_count']} / {metrics['timeout_count']}")
    print(_LINE)
    print(f"  Avg Win  (pips)   : +{metrics['avg_win_pips']:.1f}")
    print(f"  Avg Loss (pips)   : {metrics['avg_loss_pips']:.1f}")
    print(f"  Net Pips          : {metrics['net_pips']:+.1f}")
    print(f"  Expectancy (pips) : {metrics['expectancy_pips']:+.2f} per trade")
    print(_LINE)
    print(f"  Profit Factor     : {pf_str}")
    print(f"  Sharpe Ratio      : {metrics['sharpe_ratio']:.3f}")
    print(f"  Max Drawdown      : {metrics['max_drawdown_pct']:.2f}%")
    print(f"  Total Return      : {metrics['total_return_pct']:+.2f}%")
    print(_LINE)
    print(f"  Starting Balance  : ${metrics['initial_balance']:,.2f}")
    print(f"  Final Balance     : ${metrics['final_balance']:,.2f}")
    print(f"  Avg Trade Duration: {metrics['avg_trade_hours']:.1f} hours")
    print(f"{'═' * 60}\n")


def save_trades_csv(trades: list[BacktestTrade], path: str) -> None:
    if not trades:
        return
    rows = []
    for t in trades:
        rows.append({
            "symbol":      t.symbol,
            "direction":   t.direction,
            "entry_time":  t.entry_time,
            "entry_price": t.entry_price,
            "sl":          t.sl,
            "tp":          t.tp,
            "lot_size":    t.lot_size,
            "score":       t.score,
            "exit_time":   t.exit_time,
            "exit_price":  t.exit_price,
            "outcome":     t.outcome,
            "pnl_pips":    round(t.pnl_pips, 2),
            "reasons":     " | ".join(t.reasons),
        })
    df = pd.DataFrame(rows)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    print(f"  Trade log saved → {path}")


def save_equity_curve_csv(metrics: dict, path: str) -> None:
    curve = metrics.get("equity_curve", [])
    if not curve:
        return
    df = pd.DataFrame({"trade_number": range(1, len(curve) + 1), "equity": curve})
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    print(f"  Equity curve saved → {path}")


def plot_equity_curve(
    metrics: dict,
    trades: list[BacktestTrade],
    symbol: str,
    date_from: str,
    date_to: str,
    path: str,
    show: bool = False,
) -> None:
    curve = metrics.get("equity_curve", [])
    if not curve:
        return

    xs      = list(range(1, len(curve) + 1))
    initial = metrics["initial_balance"]

    # Running peak for drawdown shading
    peak    = [initial]
    for v in curve:
        peak.append(max(peak[-1], v))
    peak = peak[1:]

    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(12, 7),
        gridspec_kw={"height_ratios": [3, 1]},
        facecolor="#0f1117",
    )
    fig.suptitle(
        f"Equity Curve — {symbol}  ({date_from} → {date_to})",
        color="white", fontsize=13, fontweight="bold", y=0.98,
    )

    # ── Top panel: equity line + drawdown fill ────────────────────────────────
    ax1.set_facecolor("#0f1117")
    ax1.plot(xs, curve, color="#00c8ff", linewidth=1.5, label="Equity")
    ax1.plot(xs, peak,  color="#444",    linewidth=0.8, linestyle="--", label="Peak")
    ax1.axhline(initial, color="#888", linewidth=0.7, linestyle=":")
    ax1.fill_between(xs, curve, peak, where=[c < p for c, p in zip(curve, peak)],
                     color="#ff4444", alpha=0.25, label="Drawdown")

    # Colour individual trade dots by outcome
    for i, t in enumerate(trades):
        colour = "#00e676" if t.outcome == "TP" else ("#ff5252" if t.outcome == "SL" else "#ffb300")
        ax1.scatter(i + 1, curve[i], color=colour, s=18, zorder=5)

    ax1.yaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f"${v:,.0f}"))
    ax1.set_ylabel("Balance (USD)", color="white")
    ax1.tick_params(colors="white")
    ax1.spines[:].set_color("#333")
    ax1.legend(facecolor="#1a1d27", labelcolor="white", fontsize=8, loc="upper left")

    # Stats annotation box
    pf  = f"{metrics['profit_factor']:.2f}" if metrics["profit_factor"] != float("inf") else "∞"
    ann = (
        f"Trades: {metrics['total_trades']}   Win: {metrics['win_rate_pct']:.1f}%\n"
        f"Net pips: {metrics['net_pips']:+.0f}   PF: {pf}   Sharpe: {metrics['sharpe_ratio']:.2f}\n"
        f"Max DD: {metrics['max_drawdown_pct']:.1f}%   Return: {metrics['total_return_pct']:+.1f}%"
    )
    ax1.text(
        0.99, 0.04, ann, transform=ax1.transAxes,
        ha="right", va="bottom", fontsize=8, color="white",
        bbox=dict(boxstyle="round,pad=0.4", facecolor="#1a1d27", edgecolor="#444"),
    )

    # ── Bottom panel: per-trade P&L bar chart ────────────────────────────────
    ax2.set_facecolor("#0f1117")
    pnls    = [t.pnl_pips for t in trades]
    colours = ["#00e676" if p > 0 else "#ff5252" for p in pnls]
    ax2.bar(xs, pnls, color=colours, width=0.7)
    ax2.axhline(0, color="#888", linewidth=0.7)
    ax2.set_xlabel("Trade #", color="white")
    ax2.set_ylabel("Pips", color="white")
    ax2.tick_params(colors="white")
    ax2.spines[:].set_color("#333")

    plt.tight_layout(rect=[0, 0, 1, 0.96])
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"  Equity chart saved → {path}")
    if show:
        subprocess.Popen(["xdg-open", path])
