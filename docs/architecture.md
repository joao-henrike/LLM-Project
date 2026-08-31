# Architecture

## Components

| Service      | Role                                                              | Tech                                   |
| ------------ | ------------------------------------------------------------------ | --------------------------------------- |
| `collector`  | Ingests raw logs (HTTP POST or file watch), calls the ML service, writes `raw_logs` + `processed_logs` | FastAPI, watchdog, asyncpg, httpx |
| `ml-service` | Stateless enrichment: embedding + clustering + severity + entity extraction | FastAPI, sentence-transformers, scikit-learn |
| `postgres`   | System of record for the app (`raw_logs`, `processed_logs`, `ai_results`) *and* n8n's own internal storage, in a separate database | PostgreSQL 17 |
| `n8n`        | Polls for unanalyzed logs, calls Gemini, stores the result, alerts on high criticality | n8n |

## Diagram

```mermaid
flowchart LR
    subgraph ingest["Ingestion"]
        src["Log source\napp / file / syslog"] -->|"POST /logs"| col["collector\n(FastAPI + watchdog)"]
    end

    col -->|"1 INSERT"| raw[("raw_logs")]
    col -->|"2 POST /process"| ml["ml-service\n(embeddings + clustering)"]
    ml -->|"embedding, cluster_id,\nseverity, entities"| col
    col -->|"3 INSERT status=pending"| proc[("processed_logs")]

    subgraph orch["n8n — every 10s"]
        trig["Schedule Trigger"] --> claim["Claim batch\nUPDATE ... FOR UPDATE SKIP LOCKED"]
        claim --> gemini["Call Gemini\n(Interactions API,\nstructured JSON output)"]
        gemini --> parse["Parse response"]
        parse --> ins[("INSERT ai_results")]
        ins --> done["UPDATE status='done'"]
        done --> crit{"criticality\nhigh/critical?"}
        crit -- yes --> slack["Slack alert\n(optional, disabled by default)"]
    end

    proc -.->|"status='pending'"| claim
```

## Data flow, step by step

1. **A log arrives** at the collector, either via `POST /logs` or as a new
   line appended to a watched file.
2. The collector **writes the raw log to `raw_logs` first**, before doing
   anything else. This table is the source of truth — nothing downstream can
   ever cause data loss here.
3. The collector calls `ml-service`'s `POST /process` with that one log line.
   The ML service embeds it (`sentence-transformers`), assigns a
   `cluster_id` + `severity` from the trained clusterer, extracts entities
   (IPs, URLs, UUIDs, timestamps, etc.) via regex, and returns all of it.
4. The collector writes the enriched result to `processed_logs` with
   `status = 'pending'`. If step 3 failed (ML service down, timeout), the
   collector still returns successfully to the caller — the raw log is safe,
   and a fresh scrape/backfill can re-run the ML step later.
5. **n8n polls** `processed_logs` every 10 seconds. Its claim query is a
   single atomic `UPDATE ... WHERE status IN (...) ORDER BY ... LIMIT 20 FOR
   UPDATE SKIP LOCKED RETURNING ...` — see [Why a status column, not a
   boolean](#why-a-status-column-not-a-boolean-flag) below for why this
   specific shape.
6. For each claimed row, n8n calls **Gemini's Interactions API**
   (`gemini-3.5-flash-lite` by default) with `response_format` set to
   enforce a JSON schema (`summary`, `recommended_action`, `criticality`)
   server-side — the workflow doesn't have to hope the model "behaves" and
   returns clean JSON, Gemini enforces the shape itself.
7. The parsed result is written to `ai_results`, and the row's `status` is
   flipped to `'done'`.
8. If `criticality` is `high` or `critical`, n8n can fire a Slack webhook
   (wired up but disabled by default, so the pipeline works out of the box
   without a Slack dependency).

## Why a status column, not a boolean flag

An earlier, simpler design used a plain `analyzed BOOLEAN` column on
`processed_logs`, flipped to `true` the moment n8n picked a row up. That has
a real reliability gap: if the Gemini call then fails (timeout, quota,
network blip, n8n restart mid-run), the row is permanently stuck — `true`
forever, never retried, silently missing from `ai_results`.

The `status` enum (`pending` / `processing` / `done` / `error`) plus a
`claimed_at` timestamp fixes this with one extra clause in the claim query:

```sql
WHERE status = 'pending'
   OR (status = 'processing' AND claimed_at < now() - interval '5 minutes')
```

Any row that's been sitting in `'processing'` for more than 5 minutes gets
reclaimed automatically on the next poll. This means the system self-heals
from n8n crashing mid-batch, a Gemini outage, or basically any failure mode,
without needing a separate explicit error-handling branch wired into the
workflow — at the cost of up to a 5-minute delay before a failed item is
retried. If you need faster recovery than that, wire an [n8n Error
Workflow](https://docs.n8n.io/flow-logic/error-handling/) that resets the
row's `status` back to `'pending'` immediately on failure, and shorten the
interval above.

`FOR UPDATE SKIP LOCKED` is what makes the claim safe under concurrency: if
two schedule-trigger executions ever overlap (e.g. a slow Gemini call
delays one run into the next tick), the second one simply skips whatever
rows the first has already locked, instead of blocking on them or double
processing them.

## Why the collector calls the ML service directly (not via n8n)

The spec leaves this open, so here's the reasoning: clustering/severity/
entity extraction is cheap, local, and should happen at ingestion time so
`processed_logs` is immediately queryable and useful even before Gemini ever
sees a log line (dashboards, alerting on `severity`/`cluster_id` alone,
etc.). Gemini analysis is comparatively slow and worth decoupling — that's
exactly what the `processed_logs` → n8n poll boundary is for. Putting the ML
call inside n8n too would work, but it would make the *first* enrichment
step (which should be near-instant) subject to the same 10-second poll
latency as the *expensive* step, for no real benefit.

## KMeans vs. DBSCAN for the clusterer

Both are supported by `ml-service/app/train.py`, but they serve different
purposes:

- **KMeans** has a native `.predict()` for new, unseen points — this is what
  you want for the running service's real-time inference path, and it's the
  default.
- **DBSCAN** has no such thing (it's transductive: it only labels the points
  it was fit on). For inference on new points, `clustering.py` falls back to
  "nearest centroid of a discovered cluster." DBSCAN is genuinely useful for
  the *offline exploration* phase — it doesn't require you to guess `k` up
  front, and it naturally separates outliers ("noise") — but for the
  always-on inference path, KMeans is the more predictable, better-suited
  choice.

## Hot-reloading the trained model

`MODEL_PATH` (default `/app/models/clusterer.pkl`) lives on the `ml_model`
Docker **volume**, not inside the image. `clustering.py` checks the file's
`mtime` on every request and only re-unpickles it when it has actually
changed. So retraining is just:

```bash
docker compose run --rm ml-service python app/train.py \
    --input /app/sample_logs.txt --output /app/models/clusterer.pkl --algorithm kmeans --k 8
```

...and the **running** container picks up the new model on its very next
request — no rebuild, no restart.
