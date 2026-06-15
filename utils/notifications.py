import requests
from utils.logger import logger
from config.settings import (
    TELEGRAM_TOKEN, TELEGRAM_CHAT_ID,
    GREENAPI_URL, GREENAPI_INSTANCE, GREENAPI_TOKEN, GREENAPI_PHONE,
)


def send_telegram(message: str) -> bool:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try:
        resp = requests.post(
            url,
            json={"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "HTML"},
            timeout=10,
        )
        return resp.status_code == 200
    except Exception as e:
        logger.warning(f"Telegram notification failed: {e}")
        return False


def send_whatsapp(message: str) -> bool:
    if not GREENAPI_URL or not GREENAPI_INSTANCE or not GREENAPI_TOKEN or not GREENAPI_PHONE:
        return False
    url = f"{GREENAPI_URL}/waInstance{GREENAPI_INSTANCE}/sendMessage/{GREENAPI_TOKEN}"
    chat_id = f"{GREENAPI_PHONE}@c.us"
    try:
        resp = requests.post(
            url,
            json={"chatId": chat_id, "message": message},
            timeout=10,
        )
        if resp.status_code == 200:
            return True
        logger.warning(f"WhatsApp notification failed: {resp.status_code} {resp.text}")
        return False
    except Exception as e:
        logger.warning(f"WhatsApp notification failed: {e}")
        return False


def notify(message: str, plain: str = "") -> None:
    """Send to all configured channels. plain= is for WhatsApp (no HTML tags)."""
    send_telegram(message)
    send_whatsapp(plain or message)


def notify_trade_open(symbol: str, direction: str, entry: float, sl: float, tp: float, score: float) -> None:
    arrow = "📈" if direction == "BUY" else "📉"
    plain = (
        f"{arrow} TRADE OPEN\n"
        f"Symbol:  {symbol}\n"
        f"Direction: {direction}\n"
        f"Entry:   {entry:.5f}\n"
        f"SL:      {sl:.5f}\n"
        f"TP:      {tp:.5f}\n"
        f"Score:   {score}"
    )
    html = plain.replace("TRADE OPEN", "<b>TRADE OPEN</b>")
    logger.info(f"TRADE OPEN | {symbol} {direction} @ {entry:.5f} SL={sl:.5f} TP={tp:.5f} score={score}")
    notify(html, plain)


def notify_trade_close(symbol: str, direction: str, outcome: str, pnl_pips: float, pnl_usd: float = 0.0) -> None:
    if outcome == "TP":
        emoji = "✅"
    elif outcome == "SL":
        emoji = "❌"
    else:
        emoji = "🔵"
    plain = (
        f"{emoji} TRADE CLOSED — {outcome}\n"
        f"Symbol:    {symbol}\n"
        f"Direction: {direction}\n"
        f"Pips:      {pnl_pips:+.1f}\n"
        f"P&L:       ${pnl_usd:+.2f}"
    )
    html = plain.replace(f"TRADE CLOSED — {outcome}", f"<b>TRADE CLOSED — {outcome}</b>")
    logger.info(f"TRADE CLOSE | {symbol} {outcome} pips={pnl_pips:+.1f} usd=${pnl_usd:+.2f}")
    notify(html, plain)


def notify_bot_alert(message: str) -> None:
    plain = f"⚠️ BOT ALERT\n{message}"
    html  = f"⚠️ <b>BOT ALERT</b>\n{message}"
    logger.warning(f"ALERT | {message}")
    notify(html, plain)


def notify_daily_loss_limit() -> None:
    plain = "🛑 DAILY LOSS LIMIT HIT\nBot has paused trading for today."
    html  = "🛑 <b>DAILY LOSS LIMIT HIT</b>\nBot has paused trading for today."
    logger.warning("Daily loss limit reached — notifications sent")
    notify(html, plain)
