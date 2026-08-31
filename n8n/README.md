# n8n workflow — import & setup

## Import

1. Start the stack (`docker compose up -d`) and open n8n at
   `http://localhost:5678`.
2. **First time only:** n8n shows a setup wizard to create the owner
   account. n8n v1+ no longer uses `N8N_BASIC_AUTH_*` env vars for this —
   the account created here *is* your login. Do this immediately; until
   it's done, anyone who can reach port 5678 can claim ownership.
3. In the n8n editor: **Workflows → Import from File** → select
   `n8n/workflows/log-analysis-workflow.json`.
4. n8n will flag the credentials as unresolved (expected — credentials
   aren't exported in workflow JSON, by design, since they're encrypted per
   n8n-instance). Create the two below, then open each Postgres/HTTP Request
   node and (re)select the matching credential.

## Credential 1 — Postgres (`Log Analysis Postgres`)

**Credentials → New → Postgres**

| Field    | Value                              |
| -------- | ----------------------------------- |
| Host     | `postgres` (the Docker service name) |
| Port     | `5432`                              |
| Database | value of `POSTGRES_DB` in your `.env` (default `logs_db`) |
| User     | value of `POSTGRES_USER`            |
| Password | value of `POSTGRES_PASSWORD`        |
| SSL      | Disable (internal Docker network)   |

Name it exactly `Log Analysis Postgres` (or rename it and re-point the three
Postgres nodes — "Claim batch", "Insert ai_results", "Mark as done" — to
whatever you called it).

## Credential 2 — Gemini API (`Gemini API (Header Auth)`)

**Credentials → New → Header Auth**

| Field       | Value                                   |
| ----------- | ---------------------------------------- |
| Name        | Header Auth account name — anything      |
| Header Name | `x-goog-api-key`                         |
| Header Value| your Gemini API key ([get one](https://aistudio.google.com/apikey)) |

Name the credential `Gemini API (Header Auth)` to match the "Call Gemini"
node out of the box.

Why a header credential instead of an env var: it's encrypted at rest by
n8n (via `N8N_ENCRYPTION_KEY`) and never appears in the visible workflow
JSON, `docker inspect`, or process listings — unlike an environment
variable, which would.

## What the workflow does

See [`docs/architecture.md`](../docs/architecture.md) for the full diagram
and reasoning. In short: every 10 seconds it atomically claims a batch of
unanalyzed rows from `processed_logs`, sends each one to Gemini with a JSON
schema enforced via `response_format` (so parsing the reply is just reading
a field, not hoping the model formatted things correctly), stores the
result in `ai_results`, and — if you enable the last node — posts a Slack
alert for anything `criticality: high` or `critical`.

## Enabling Slack alerts (optional)

The last node, **"Slack alert (configure webhook)"**, is disabled by
default so the core pipeline works without any Slack setup:

1. Create an [Incoming
   Webhook](https://api.slack.com/messaging/webhooks) in your Slack
   workspace.
2. Open the node, replace the placeholder URL with your webhook URL.
3. Right-click the node → **Enable**.

## Version note

This JSON was built against a recent n8n release (Postgres node v2.5, HTTP
Request node v4.2, Code node v2, IF node v2.2). If your instance is on a
different version, n8n will generally prompt you to update individual
nodes on first open rather than failing to import — open each node once
after importing and confirm the parameters loaded as expected before
enabling the workflow.

## Adjusting the poll interval or batch size

- Poll interval: **Schedule Trigger** node → `Seconds Between Triggers`
  (default `10`).
- Batch size per poll: edit the `LIMIT 20` in the **Claim batch** node's
  query.
- Stale-claim recovery window: edit the `interval '5 minutes'` in the same
  query (see `docs/architecture.md` for why this exists).

## Keeping the committed JSON in sync (versioning workflow)

The file in this repo is a point-in-time export. Whenever you edit the
workflow in the n8n UI, re-export before committing, or the two drift apart.

**Simplest, always works — from the UI:** open the workflow → **⋮ menu →
Download** → overwrite `n8n/workflows/log-analysis-workflow.json` → commit.
**Import from File** does the reverse. This is plain workflow JSON, exactly
the format this repo uses.

**Scriptable — the Server CLI**, run inside the n8n container, also
produces plain JSON and works today:

```bash
docker compose exec n8n n8n export:workflow --all --output=/tmp/wf-export
docker cp log_n8n:/tmp/wf-export/<file>.json ./n8n/workflows/log-analysis-workflow.json

# round-trip check against a clean instance:
docker compose exec n8n n8n import:workflow --input=/workflows/log-analysis-workflow.json
```

(`/workflows` inside the container is the read-only bind mount of
`./n8n/workflows` already set up in `docker-compose.yml`.)

One thing to know before leaning on this long-term: n8n's own docs now
point new automation toward a newer `n8n-cli` package-based export/import
(bundling workflows into a `.n8np` file, not plain JSON) as [the recommended
path going forward](https://docs.n8n.io/build/manage-workflows/export-and-import),
noting the Server CLI commands above are likely to be deprecated eventually
(no date set yet). That newer path is still labeled Preview and outputs a
different file format than what's committed here, so this repo sticks with
plain JSON via the UI/Server CLI for now — check that doc if you want to
evaluate switching later.

A couple of things worth knowing about both JSON export paths above:

- **Credentials never round-trip.** Both intentionally omit credential
  *values* — only the `name`/`type` reference comes along, which is exactly
  why the two credentials above have to be (re)created per n8n instance,
  including a fresh one you spin up from this same repo.
- **IDs regenerate on the UI's "Download"**, but stay stable with the CLI's
  `--id=<workflowId>` export — if you're diffing JSON across commits, prefer
  the CLI path for less noisy diffs.


