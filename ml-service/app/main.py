"""
Log ML Service — FastAPI app.

POST /process is the one endpoint that matters. It accepts EITHER a single
log OR a list of logs under the same `logs` field (see ProcessRequest below),
normalizes to a list internally, and — critically — embeds the whole batch in
ONE call to the embedding model rather than looping per-item. Batching the
actual model.encode() call is what gives you the throughput; accepting a list
in the request schema is necessary but not sufficient on its own.
"""
import time
from typing import Dict, List, Optional, Union

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .clustering import predict_cluster
from .embeddings import embed
from .entities import extract_entities

app = FastAPI(title="Log ML Service", version="1.0.0")


class LogItem(BaseModel):
    id: Optional[int] = None
    text: str = Field(..., min_length=1)
    source: Optional[str] = None


class ProcessRequest(BaseModel):
    # A single object OR a list, under the same field name. The collector
    # sends a single item per ingested log (see collector/app/main.py);
    # train.py-style batch/backfill jobs can send a list of hundreds at once.
    logs: Union[LogItem, List[LogItem]]


class ProcessedLog(BaseModel):
    id: Optional[int]
    text: str
    embedding: List[float]
    cluster_id: Optional[int]
    severity: str
    entities: Dict[str, List[str]]


class ProcessResponse(BaseModel):
    results: List[ProcessedLog]
    count: int
    elapsed_ms: float


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/process", response_model=ProcessResponse)
def process(payload: ProcessRequest):
    items = payload.logs if isinstance(payload.logs, list) else [payload.logs]
    if not items:
        raise HTTPException(status_code=400, detail="No logs provided")

    start = time.perf_counter()

    texts = [item.text for item in items]
    embeddings = embed(texts)  # one batched call for the whole request

    results: List[ProcessedLog] = []
    for item, vector in zip(items, embeddings):
        cluster_id, severity = predict_cluster(vector)
        results.append(
            ProcessedLog(
                id=item.id,
                text=item.text,
                embedding=vector,
                cluster_id=cluster_id,
                severity=severity,
                entities=extract_entities(item.text),
            )
        )

    elapsed_ms = (time.perf_counter() - start) * 1000
    return ProcessResponse(results=results, count=len(results), elapsed_ms=elapsed_ms)
