import math
from utils.logger import logger
from config.settings import RISK_PERCENT, MIN_RR_RATIO


def calculate_lot_size(
    account_balance: float,
    symbol_info: dict,
    sl_pips: float,
    risk_pct: float = RISK_PERCENT,
) -> float:
    """
    Returns lot size so that hitting the SL loses exactly risk_pct% of balance.
    pip_value = (point * contract_size) per lot for USD-quoted pairs.
    For JPY pairs or non-USD quote, broker already normalises via point value.
    """
    if sl_pips <= 0:
        return symbol_info.get("volume_min", 0.01)

    risk_amount = account_balance * (risk_pct / 100.0)
    point       = symbol_info.get("point", 0.0001)
    digits      = symbol_info.get("digits", 5)
    contract    = symbol_info.get("trade_contract_size", 100_000)

    # 1 pip = 10 points for 5-digit brokers, 1 point for 3-digit (JPY)
    pip_points = 10 if digits in (4, 5) else 1
    pip_value_per_lot = point * pip_points * contract  # in quote currency

    lot = risk_amount / (sl_pips * pip_value_per_lot)

    vol_min  = symbol_info.get("volume_min", 0.01)
    vol_max  = symbol_info.get("volume_max", 100.0)
    vol_step = symbol_info.get("volume_step", 0.01)

    lot = max(vol_min, min(vol_max, lot))
    lot = math.floor(lot / vol_step) * vol_step
    lot = round(lot, 2)
    logger.debug(f"Lot size: {lot} | risk={risk_amount:.2f} sl_pips={sl_pips:.1f}")
    return lot


def validate_rr(entry: float, sl: float, tp: float, direction: str) -> bool:
    if direction == "BUY":
        risk   = abs(entry - sl)
        reward = abs(tp - entry)
    else:
        risk   = abs(sl - entry)
        reward = abs(entry - tp)

    if risk == 0:
        return False
    rr = reward / risk
    valid = rr >= MIN_RR_RATIO
    logger.debug(f"RR check: reward={reward:.5f} risk={risk:.5f} RR={rr:.2f} valid={valid}")
    return valid


def pips(price_diff: float, symbol_info: dict) -> float:
    digits = symbol_info.get("digits", 5)
    point  = symbol_info.get("point", 0.0001)
    pip_points = 10 if digits in (4, 5) else 1
    return abs(price_diff) / (point * pip_points)
