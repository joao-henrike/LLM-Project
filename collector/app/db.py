"""
Thin async data-access layer over PostgreSQL, using asyncpg directly (no ORM
— the write pattern here is simple enough that an ORM would add indirection
without buying much).
"""
import json
import os
from typing import Dict, List, Optional

import asyncpg

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://loguser:logpass@postgres:5432/logs_db"
)

_pool: Optional[asyncpg.Pool] = None


def _jsonb_encoder(value) -> bytes:
    # jsonb's *binary* wire format is a 1-byte version number (always 0x01
    # today) followed by the UTF-8 JSON payload — undocumented in asyncpg's
    # own docstrings, confirmed empirically against a live Postgres 16
    # instance while building this (format="text" silently returns raw JSON
    # *strings* instead of dicts for actual table columns, even though it
    # works for a literal ::jsonb cast — binary is the form that actually
    # round-trips a real column correctly).
    return b"\x01" + json.dumps(value).encode("utf-8")


def _jsonb_decoder(value: bytes):
    return json.loads(value[1:].decode("utf-8"))


async def _init_connection(conn: asyncpg.Connection) -> None:
    """Registered as init= on the pool so EVERY pooled connection gets this,
    not just ones we happen to acquire manually.

    Not a bug in the current code (the collector only ever writes
    `entities`, it never reads it back), but it would silently surprise the
    first bit of future code that queries processed_logs/ai_results
    directly (a dashboard endpoint, a one-off script) — cheap to fix once,
    here, rather than let it bite later.
    """
    await conn.set_type_codec(
        "jsonb",
        encoder=_jsonb_encoder,
        decoder=_jsonb_decoder,
        schema="pg_catalog",
        format="binary",
    )


async def init_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(
            DATABASE_URL, min_size=1, max_size=10, init=_init_connection
        )
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


async def get_pool() -> asyncpg.Pool:
    if _pool is None:
        return await init_pool()
    return _pool


async def insert_raw_log(text: str, source: str) -> int:
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "INSERT INTO raw_logs (source, raw_text) VALUES ($1, $2) RETURNING id",
            source,
            text,
        )
        return row["id"]


async def insert_processed_log(
    raw_log_id: Optional[int],
    text: str,
    embedding: List[float],
    cluster_id: Optional[int],
    severity: str,
    entities: Dict,
) -> int:
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO processed_logs
                (raw_log_id, raw_text, embedding, cluster_id, severity, entities, status)
            VALUES ($1, $2, $3, $4, $5, $6, 'pending')
            RETURNING id
            """,
            raw_log_id,
            text,
            embedding,
            cluster_id,
            severity,
            entities,  # dict in, dict out — see the jsonb codec in _init_connection
        )
        return row["id"]
