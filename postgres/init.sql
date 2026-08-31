-- =============================================================================
-- init.sql — runs once, automatically, the first time the postgres container
-- starts with an empty data directory (docker-entrypoint-initdb.d convention).
-- =============================================================================

-- n8n keeps its own workflows/executions/credentials in Postgres. We give it a
-- separate database instead of sharing the app's schema, so n8n's internal
-- tables never collide with (or get confused with) our own tables below.
CREATE DATABASE n8n_db;

-- -----------------------------------------------------------------------------
-- raw_logs: exactly what the collector received, before any enrichment.
-- This table is the source of truth — it is never mutated after insert, so a
-- bug anywhere downstream (ML service, n8n, Gemini) can never lose data.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw_logs (
    id          SERIAL PRIMARY KEY,
    source      VARCHAR(255)      NOT NULL DEFAULT 'unknown',
    raw_text    TEXT              NOT NULL,
    received_at TIMESTAMPTZ       NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_raw_logs_received_at ON raw_logs (received_at);

-- -----------------------------------------------------------------------------
-- processed_logs: output of the ML service (embedding, cluster, severity,
-- entities) for each raw log. The `status` column drives the n8n polling
-- workflow — see docs/architecture.md for why this is a status enum instead
-- of a simple boolean.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS processed_logs (
    id           SERIAL PRIMARY KEY,
    raw_log_id   INTEGER REFERENCES raw_logs(id) ON DELETE CASCADE,
    raw_text     TEXT              NOT NULL,
    embedding    DOUBLE PRECISION[] NOT NULL,
    cluster_id   INTEGER,
    severity     VARCHAR(50)       NOT NULL DEFAULT 'unknown',
    entities     JSONB             NOT NULL DEFAULT '{}'::jsonb,
    status       VARCHAR(20)       NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'processing', 'done', 'error')),
    claimed_at   TIMESTAMPTZ,
    processed_at TIMESTAMPTZ       NOT NULL DEFAULT now()
);

-- Used by the n8n polling query: "give me pending rows, oldest first".
CREATE INDEX IF NOT EXISTS idx_processed_logs_status_time
    ON processed_logs (status, processed_at)
    WHERE status IN ('pending', 'processing');

CREATE INDEX IF NOT EXISTS idx_processed_logs_cluster ON processed_logs (cluster_id);
CREATE INDEX IF NOT EXISTS idx_processed_logs_severity ON processed_logs (severity);

-- -----------------------------------------------------------------------------
-- ai_results: Gemini's structured analysis of each processed log.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ai_results (
    id                 SERIAL PRIMARY KEY,
    processed_log_id   INTEGER REFERENCES processed_logs(id) ON DELETE CASCADE,
    summary            TEXT,
    recommended_action TEXT,
    criticality        VARCHAR(20) CHECK (criticality IN ('low', 'medium', 'high', 'critical')),
    raw_response       JSONB,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ai_results_processed_log_id ON ai_results (processed_log_id);
CREATE INDEX IF NOT EXISTS idx_ai_results_criticality ON ai_results (criticality);
