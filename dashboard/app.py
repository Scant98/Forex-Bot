"""
Dashboard FastAPI application.

Endpoints:
  GET /          — HTML dashboard (single-page)
  GET /stream    — SSE stream: pushes JSON payload every 5 seconds
  GET /api/data  — REST snapshot (used on initial page load)

Run with:  uvicorn dashboard.app:app --host 0.0.0.0 --port 8080
"""
import asyncio
import json
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse

from dashboard.data_provider import get_dashboard_data, get_report_data
from core.mode_manager import get_mode, set_mode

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
    return {"mode": get_mode()}


@app.post("/api/mode", response_class=JSONResponse)
async def api_set_mode(body: dict):
    mode = body.get("mode", "normal")
    ok   = set_mode(mode)
    return {"mode": get_mode(), "ok": ok}


@app.get("/stream")
async def stream():
    async def event_generator():
        while True:
            try:
                payload = get_dashboard_data()
                yield f"data: {json.dumps(payload)}\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'error': str(e)})}\n\n"
            await asyncio.sleep(5)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control":    "no-cache",
            "X-Accel-Buffering": "no",
            "Connection":       "keep-alive",
        },
    )
