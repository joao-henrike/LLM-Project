# Log Analysis System — Docker + ML + n8n + Gemini

An end-to-end log analysis pipeline: logs come in, get embedded and
clustered locally (no GPU, no external calls), then unanalyzed logs are
picked up by n8n and sent to Gemini for a structured summary, recommended
action, and criticality rating — with an optional Slack alert for anything
critical.

```
raw log → collector → ml-service (embed + cluster + severity + entities)
        → processed_logs → n8n (poll every 10s) → Gemini → ai_results
                                                          → Slack (if critical)
```

Full diagram and design rationale: [`docs/architecture.md`](docs/architecture.md).

![Architecture overview](docs/architecture-diagram.svg)

## Security and evaluation scope

Local embeddings and clustering do not require external inference calls. However, the configured n8n workflow sends selected logs to Gemini for analysis. Use synthetic or appropriately redacted logs; do not send credentials, personal data, or confidential operational logs to external providers without authorization. Treat model-generated recommendations as advisory and keep human review for incident response. The documented unit suites use mocks; they do not establish end-to-end accuracy, throughput or production reliability.

## Repository structure

```
.
├── collector/              # FastAPI service: HTTP ingestion + file watching
│   ├── app/
│   │   ├── main.py         # POST /logs, GET /health, ingestion orchestration
│   │   ├── db.py            # asyncpg data access layer
│   │   └── watcher.py       # watchdog file-watch → same ingestion path
│   ├── tests/
│   ├── requirements.txt
│   ├── requirements-dev.txt
│   └── Dockerfile
├── ml-service/              # FastAPI service: embeddings + clustering
│   ├── app/
│   │   ├── main.py          # POST /process (single log OR batch)
│   │   ├── embeddings.py    # sentence-transformers wrapper
│   │   ├── clustering.py    # hot-reloading clusterer + inference
│   │   ├── entities.py      # regex entity extraction
│   │   └── train.py         # offline training script (CLI)
│   ├── tests/
│   ├── sample_logs.txt      # example data for train.py
│   ├── requirements.txt
│   ├── requirements-dev.txt
│   └── Dockerfile
├── n8n/
│   ├── workflows/log-analysis-workflow.json
│   └── README.md            # import + credential setup instructions
├── postgres/
│   └── init.sql              # raw_logs, processed_logs, ai_results, n8n_db
├── docs/
│   └── architecture.md
├── docker-compose.yml
├── .env.example
└── .gitignore
```

## Prerequisites

- Docker + Docker Compose v2
- A [Gemini API key](https://aistudio.google.com/apikey) (the Gemini API
  has a free tier suitable for trying this out; check current limits at
  [ai.google.dev/gemini-api/docs/rate-limits](https://ai.google.dev/gemini-api/docs/rate-limits)
  before relying on it for continuous production monitoring)

## Quick start

```bash
git clone https://github.com/joao-henrike/LLM-Project.git
cd LLM-Project
cp .env.example .env

# Generate the two required n8n secrets and paste them into .env:
openssl rand -hex 32   # -> N8N_ENCRYPTION_KEY
openssl rand -hex 32   # -> N8N_JWT_SECRET
# Also set POSTGRES_PASSWORD in .env to something real.

docker compose up -d --build
```

Then:

1. **Train an initial clusterer** (uses the bundled `sample_logs.txt` —
   swap in your own logs later):

   ```bash
   docker compose run --rm ml-service python app/train.py \
       --input sample_logs.txt --output /app/models/clusterer.pkl \
       --algorithm kmeans --k 8
   ```

   This prompts you to label each discovered cluster's severity
   interactively (`info` / `warning` / `critical` / `ignore`, or press
   Enter for `info`). Pass `--auto-label` to skip that and label everything
   `unclassified` for a quick smoke test. See [Retraining](#retraining-the-clusterer)
   below for what happens next — no rebuild required.

2. **Import the n8n workflow** — open `http://localhost:5678`, create your
   owner account, then follow [`n8n/README.md`](n8n/README.md) to import
   the workflow and set up the two credentials (Postgres + Gemini).

3. **Send a test log:**

   ```bash
   curl -X POST http://localhost:8000/logs \
     -H "Content-Type: application/json" \
     -d '{"text": "ERROR Failed to connect to database at 10.0.4.15:5432 after 3 retries", "source": "smoke-test"}'
   ```

4. Within 10 seconds, n8n picks it up and calls Gemini. Check the result:

   ```bash
   docker compose exec postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
     -c "SELECT p.severity, p.cluster_id, a.criticality, a.summary FROM processed_logs p JOIN ai_results a ON a.processed_log_id = p.id ORDER BY a.created_at DESC LIMIT 5;"
   ```

## Usage

### Sending logs via HTTP

```bash
curl -X POST http://localhost:8000/logs \
  -H "Content-Type: application/json" \
  -d '{"text": "<log line>", "source": "my-app"}'
```

`source` is optional (defaults to `"unknown"`) and is just a free-text label
stored alongside the log — use it for the service/host/file the line came
from.

### Sending logs via file watching

Anything written into the `logs_input` volume (mounted at
`/var/log/watched` inside the `collector` container) is picked up
automatically. From the host:

```bash
docker compose exec collector sh -c 'echo "WARN disk at 85%" >> /var/log/watched/app.log'
```

In production, mount your real log directory at that same path in
`docker-compose.yml` instead of the named volume.

### Batch / backfill processing

`ml-service`'s `/process` endpoint accepts either one log or a list under
the same `logs` field — useful for backfilling a large batch without one
HTTP round-trip per line:

```bash
curl -X POST http://localhost:8001/process \
  -H "Content-Type: application/json" \
  -d '{"logs": [{"text": "line one"}, {"text": "line two"}, {"text": "line three"}]}'
```

### Retraining the clusterer

```bash
docker compose run --rm ml-service python app/train.py \
    --input /path/inside/container/to/your_logs.txt \
    --output /app/models/clusterer.pkl \
    --algorithm kmeans --k 10
```

Since `/app/models` is the `ml_model` volume (not baked into the image),
the **running** `ml-service` container picks up the new artifact on its
very next request — no `docker compose build`, no restart. See
[docs/architecture.md](docs/architecture.md#hot-reloading-the-trained-model).

## Running the tests

Each service ships its own test suite (mocked ML/HTTP calls — no live
Postgres, Gemini, or model download required):

```bash
cd ml-service && pip install -r requirements-dev.txt && pytest -v
cd collector  && pip install -r requirements-dev.txt && pytest -v
```

## Configuration reference

All variables live in `.env` (see `.env.example`):

| Variable                | Used by            | Notes                                          |
| ------------------------ | ------------------- | ------------------------------------------------ |
| `POSTGRES_USER`          | postgres, collector, n8n | —                                          |
| `POSTGRES_PASSWORD`      | postgres, collector, n8n | required — compose fails fast if unset      |
| `POSTGRES_DB`             | postgres, collector | app database name (default `logs_db`)          |
| `N8N_ENCRYPTION_KEY`     | n8n                 | required — `openssl rand -hex 32`               |
| `N8N_JWT_SECRET`         | n8n                 | required — `openssl rand -hex 32`               |
| `TZ`                      | n8n                 | default `America/Sao_Paulo`                     |
| `EMBEDDING_MODEL_NAME`   | ml-service (build + runtime) | default `all-MiniLM-L6-v2`; changing it re-downloads a model at build time |

The Gemini API key is **not** an env var here by design — see
[`n8n/README.md`](n8n/README.md) for why it's an n8n credential instead.

## Troubleshooting

- **`ml-service` fails to build / times out downloading the model** — the
  embedding model is baked into the image at build time (needs internet
  access to huggingface.co during `docker compose build`, not at runtime).
  If you're behind a restrictive proxy, build with `--build-arg
  HTTPS_PROXY=...` or pre-populate a local Hugging Face cache.
- **n8n can't reach Postgres** — double check the credential's Host is
  `postgres` (the Docker Compose service name), not `localhost`.
- **`processed_logs` rows stuck in `processing`** — self-heals after 5
  minutes (see [docs/architecture.md](docs/architecture.md#why-a-status-column-not-a-boolean-flag)).
  To reclaim immediately: `UPDATE processed_logs SET status='pending' WHERE status='processing';`
- **Gemini call returns 4xx** — almost always the API key (wrong header
  name/value in the n8n credential) or a decommissioned model string; check
  [ai.google.dev/gemini-api/docs/models](https://ai.google.dev/gemini-api/docs/models)
  for the current model list if you've changed the hardcoded model in the
  "Call Gemini" node.

## Possible enhancements (not included, to keep this focused)

- **CI**: a GitHub Actions workflow running both test suites and a
  `docker compose config` lint on every push.
- **pgvector**: `processed_logs.embedding` is a plain `float8[]` today;
  switching to the `pgvector` extension would enable SQL-native similarity
  search ("find logs like this one") on top of what's already stored.
- **n8n Error Workflow**: for faster-than-5-minutes recovery from a failed
  Gemini call — see the note in `docs/architecture.md`.
- **Structured JSON log parsing**: the collector currently treats every log
  as a plain string; if your sources emit structured JSON logs, parsing
  known fields (level, timestamp, service) before embedding would improve
  clustering quality.

## License

[MIT](LICENSE) — update the copyright line in `LICENSE` with your name before publishing.
