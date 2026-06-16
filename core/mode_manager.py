"""
Trading mode manager.
Modes: 'normal' | 'scalping'
The dashboard writes the mode; the bot reads it on every cycle.
"""
import json
from pathlib import Path

MODE_PATH = Path(__file__).parent.parent / "data" / "trading_mode.json"
VALID_MODES = {"normal", "scalping", "trail", "quick_dump"}


def get_mode() -> str:
    try:
        return json.loads(MODE_PATH.read_text()).get("mode", "normal")
    except Exception:
        return "normal"


def set_mode(mode: str) -> bool:
    if mode not in VALID_MODES:
        return False
    MODE_PATH.parent.mkdir(parents=True, exist_ok=True)
    MODE_PATH.write_text(json.dumps({"mode": mode}))
    return True
