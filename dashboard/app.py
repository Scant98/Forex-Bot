"""
Dashboard FastAPI application.

Endpoints:
  GET /          — HTML dashboard (single-page)
  GET /stream    — SSE stream: pushes JSON payload every 3 seconds
  GET /api/data  — REST snapshot (used on initial page load)
  POST /api/reset — Wipe all trade data and learned state for a clean start

Run with:  uvicorn dashboard.app:app --host 0.0.0.0 --port 8080
"""
import asyncio
import json
import os
import sqlite3
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse

from dashboard.data_provider import get_dashboard_data, get_report_data

_DATA_DIR = Path(__file__).parent.parent / "data"

app = FastAPI(title="Forex Bot Dashboard", docs_url=None, redoc_url=None)

_HTML_PATH = Path(__file__).parent / "index.html"


@app.get("/", response_class=HTMLResponse)
async def root():
    return HTMLResponse(_HTML_PATH.read_text(encoding="utf-8"))


@app.get("/api/data", response_class=JSONResponse)
async def api_data():
    return get_dashboard_data()


@app.get("/api/report", response_class=JSONResponse)
async def api_report(period: str = "daily"):
    return get_report_data(period)


@app.get("/api/mode", response_class=JSONResponse)
async def api_get_mode():
    return {"mode": "auto"}


@app.post("/api/mode", response_class=JSONResponse)
async def api_set_mode(body: dict):
    return {"mode": "auto", "ok": True}


@app.post("/api/reset", response_class=JSONResponse)
async def api_reset():
    """Wipe all trade data and learned state so the bot can start fresh."""
    errors = []

    # Clear SQLite DB — drop and recreate tables
    db_path = _DATA_DIR / "trade_journal.db"
    if db_path.exists():
        try:
            conn = sqlite3.connect(str(db_path))
            cur = conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
            for (table,) in cur.fetchall():
                cur.execute(f"DELETE FROM {table}")
            conn.commit()
            conn.close()
        except Exception as e:
            errors.append(f"db: {e}")

    # Remove learned files
    for fname in ("adaptive_config.json", "ml_model.pkl", "ml_count.json"):
        p = _DATA_DIR / fname
        try:
            if p.exists():
                p.unlink()
        except Exception as e:
            errors.append(f"{fname}: {e}")

    if errors:
        return JSONResponse({"ok": False, "errors": errors}, status_code=500)
    return {"ok": True, "message": "All trade data cleared. Starting fresh."}


@app.get("/stream")
async def stream():
    async def event_generator():
        while True:
            try:
                payload = get_dashboard_data()
                yield f"data: {json.dumps(payload)}\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'error': str(e)})}\n\n"
            await asyncio.sleep(3)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control":    "no-cache",
            "X-Accel-Buffering": "no",
            "Connection":       "keep-alive",
        },
    )
