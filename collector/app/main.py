"""
Log Collector — FastAPI app.

Two ways logs get in, one code path handles them both:
  1. POST /logs           — synchronous HTTP ingestion (REST API)
  2. watchdog file watch  — WATCH_DIR is monitored for appended lines

Both funnel into handle_incoming_log(), which:
  1. Persists the raw log to Postgres FIRST — this must never be lost, even
     if the ML service is down.
  2. Calls the ML service's /process to enrich it (embedding, cluster_id,
     severity, entities).
  3. Persists the processed/enriched log.

If step 2 or 3 fails, the raw log is still safely in `raw_logs` and can be
backfilled later — we intentionally never let an ML-service hiccup drop data.
"""
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .db import close_pool, init_pool, insert_processed_log, insert_raw_log
from .watcher import start_watcher

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("collector")

ML_SERVICE_URL = os.getenv("ML_SERVICE_URL", "http://ml-service:8000")


class IncomingLog(BaseModel):
    text: str = Field(..., min_length=1)
    source: Optional[str] = "unknown"


async def handle_incoming_log(text: str, source: str) -> dict:
    raw_id = await insert_raw_log(text, source)

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{ML_SERVICE_URL}/process",
                json={"logs": {"id": raw_id, "text": text, "source": source}},
            )
            resp.raise_for_status()
            result = resp.json()["results"][0]
    except httpx.HTTPError as exc:
        logger.error("ML service call failed for raw_log %s: %s", raw_id, exc)
        return {"raw_log_id": raw_id, "processed_log_id": None, "error": str(exc)}

    processed_id = await insert_processed_log(
        raw_log_id=raw_id,
        text=result["text"],
        embedding=result["embedding"],
        cluster_id=result["cluster_id"],
        severity=result["severity"],
        entities=result["entities"],
    )
    return {
        "raw_log_id": raw_id,
        "processed_log_id": processed_id,
        "cluster_id": result["cluster_id"],
        "severity": result["severity"],
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_pool()
    loop = asyncio.get_event_loop()

    async def on_line(text: str, source: str) -> None:
        await handle_incoming_log(text, source)

    observer = start_watcher(loop, on_line)
    app.state.observer = observer

    yield

    observer.stop()
    observer.join()
    await close_pool()


app = FastAPI(title="Log Collector", version="1.0.0", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/logs")
async def ingest_log(payload: IncomingLog):
    result = await handle_incoming_log(payload.text, payload.source or "unknown")
    if result.get("processed_log_id") is None:
        raise HTTPException(
            status_code=502,
            detail=f"ML enrichment failed (raw log {result['raw_log_id']} was still stored): {result.get('error')}",
        )
    return result
