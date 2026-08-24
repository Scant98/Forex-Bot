"""
Mode manager — kept for dashboard display compatibility.
The bot always runs in 'auto' mode; this file is no longer used
to control trading behavior.
"""
import json
from pathlib import Path

MODE_PATH = Path(__file__).parent.parent / "data" / "trading_mode.json"


def get_mode() -> str:
    return "auto"


def set_mode(mode: str) -> bool:
    # Writes are silently ignored — mode is always auto
    return True
