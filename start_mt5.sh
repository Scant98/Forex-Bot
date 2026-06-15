#!/bin/bash
# Launches MetaTrader 5 under Wine with proper display settings.
# DXVK 2.7.1 is installed — DirectX is translated to Vulkan for real chart rendering.
# Virtual desktop at 1920x1080 prevents tiny UI on HiDPI screens.
# Run this first, log in, enable Algo Trading, THEN run start_bot.sh.

export WINEPREFIX=~/.wine_mt5
export WINEDEBUG=-all
export DISPLAY=${DISPLAY:-:0}

# DXVK uses Vulkan — disable async compile warnings
export DXVK_ASYNC=0
export DXVK_LOG_LEVEL=none

echo ""
echo "  Starting MetaTrader 5 (1920x1080 virtual desktop, DXVK enabled)..."
echo "  Charts should now render properly with candlesticks visible."
echo ""

wine explorer /desktop=MT5,1920x1080 "C:/Program Files/MetaTrader 5/terminal64.exe" &

echo "  MT5 is starting — wait ~10 seconds for it to fully open."
echo "  Once open:"
echo "    1. Charts should now show candlesticks (DXVK fixes black screens)"
echo "    2. Click the 'Algo Trading' button in the toolbar to enable AutoTrading"
echo "    3. Then run: ./start_bot.sh"
echo ""
