#!/usr/bin/env python3
"""
Start the real-time dashboard.

Usage:
  python3 run_dashboard.py             # default: 0.0.0.0:8080
  python3 run_dashboard.py --port 9090
  python3 run_dashboard.py --host 127.0.0.1 --port 8080
"""
import argparse
import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Forex Bot — Live Dashboard")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", default=8080, type=int, help="Port (default: 8080)")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload (dev mode)")
    args = parser.parse_args()

    print(f"\n  Forex Bot Dashboard → http://localhost:{args.port}\n")
    uvicorn.run(
        "dashboard.app:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )


if __name__ == "__main__":
    main()
