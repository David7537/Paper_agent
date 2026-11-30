"""PostgreSQL: bitácora de cada interacción y consultas agregadas para /admin."""
import json
from typing import Any

import asyncpg

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS interactions (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id  TEXT,
    mode             TEXT NOT NULL,            -- 'chat' | 'single'
    backend          TEXT NOT NULL,            -- 'ollama' | 'vllm'
    model            TEXT NOT NULL,
    question         TEXT NOT NULL,
    answer           TEXT,
    input_tokens     INTEGER DEFAULT 0,
    output_tokens    INTEGER DEFAULT 0,
    requests         INTEGER DEFAULT 0,        -- llamadas al LLM dentro de la corrida del agente
    tool_calls       INTEGER DEFAULT 0,
    latency_ms       INTEGER DEFAULT 0,        -- tiempo total de la petición
    retrieval_ms     INTEGER DEFAULT 0,        -- tiempo en embeddings + OpenSearch + rerank
    llm_ms           INTEGER DEFAULT 0,        -- latency - retrieval (aprox.)
    cache_hit        BOOLEAN DEFAULT FALSE,
    sources          JSONB DEFAULT '[]'::jsonb,
    error            TEXT,
    feedback         SMALLINT,                 -- 1 = útil, -1 = no útil
    client_ip        TEXT,
    created_at       TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_interactions_created ON interactions (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_interactions_conv ON interactions (conversation_id);
"""


class Database:
    def __init__(self, dsn: str):
        self.dsn = dsn
        self.pool: asyncpg.Pool | None = None

    async def connect(self) -> None:
        self.pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=10)
        async with self.pool.acquire() as con:
            await con.execute(SCHEMA)

    async def close(self) -> None:
        if self.pool:
            await self.pool.close()

    async def log_interaction(self, row: dict[str, Any]) -> str:
        assert self.pool
        q = """
        INSERT INTO interactions (conversation_id, mode, backend, model, question, answer,
            input_tokens, output_tokens, requests, tool_calls, latency_ms, retrieval_ms, llm_ms,
            cache_hit, sources, error, client_ip)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15::jsonb,$16,$17)
        RETURNING id
        """
        async with self.pool.acquire() as con:
            rid = await con.fetchval(
                q,
                row.get("conversation_id"), row["mode"], row["backend"], row["model"],
                row["question"], row.get("answer"),
                row.get("input_tokens", 0), row.get("output_tokens", 0),
                row.get("requests", 0), row.get("tool_calls", 0),
                row.get("latency_ms", 0), row.get("retrieval_ms", 0), row.get("llm_ms", 0),
                row.get("cache_hit", False), json.dumps(row.get("sources", [])),
                row.get("error"), row.get("client_ip"),
            )
        return str(rid)

    async def set_feedback(self, interaction_id: str, value: int) -> bool:
        assert self.pool
        async with self.pool.acquire() as con:
            res = await con.execute(
                "UPDATE interactions SET feedback=$2 WHERE id=$1::uuid", interaction_id, value
            )
        return res.endswith("1")

    # ------------------------------------------------------------------ admin
    async def stats(self, days: int) -> dict[str, Any]:
        assert self.pool
        since = f"now() - interval '{int(days)} days'"
        async with self.pool.acquire() as con:
            totals = await con.fetchrow(f"""
                SELECT count(*)                                   AS interactions,
                       count(DISTINCT conversation_id)            AS conversations,
                       coalesce(avg(latency_ms),0)::int           AS avg_latency_ms,
                       coalesce(percentile_cont(0.5)  WITHIN GROUP (ORDER BY latency_ms),0)::int AS p50_latency_ms,
                       coalesce(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms),0)::int AS p95_latency_ms,
                       coalesce(avg(retrieval_ms),0)::int         AS avg_retrieval_ms,
                       coalesce(avg(llm_ms) FILTER (WHERE NOT cache_hit),0)::int AS avg_llm_ms,
                       coalesce(sum(input_tokens),0)::bigint      AS total_input_tokens,
                       coalesce(sum(output_tokens),0)::bigint     AS total_output_tokens,
                       coalesce(avg(input_tokens)  FILTER (WHERE NOT cache_hit),0)::int AS avg_input_tokens,
                       coalesce(avg(output_tokens) FILTER (WHERE NOT cache_hit),0)::int AS avg_output_tokens,
                       coalesce(avg(tool_calls)    FILTER (WHERE NOT cache_hit),0)::float AS avg_tool_calls,
                       coalesce(avg(cache_hit::int),0)::float     AS cache_hit_rate,
                       coalesce(avg((error IS NOT NULL)::int),0)::float AS error_rate,
                       count(*) FILTER (WHERE feedback = 1)       AS feedback_up,
                       count(*) FILTER (WHERE feedback = -1)      AS feedback_down
                FROM interactions WHERE created_at >= {since}
            """)
            by_model = await con.fetch(f"""
                SELECT backend, model, count(*) AS n,
                       avg(latency_ms)::int AS avg_latency_ms,
                       avg(input_tokens)::int AS avg_input_tokens,
                       avg(output_tokens)::int AS avg_output_tokens,
                       CASE WHEN sum(llm_ms) > 0
                            THEN (sum(output_tokens) / (sum(llm_ms)/1000.0))::float ELSE 0 END AS tokens_per_s
                FROM interactions
                WHERE created_at >= {since} AND NOT cache_hit AND error IS NULL
                GROUP BY backend, model ORDER BY n DESC
            """)
            by_mode = await con.fetch(f"""
                SELECT mode, count(*) AS n FROM interactions
                WHERE created_at >= {since} GROUP BY mode
            """)
            bucket = "hour" if days <= 2 else "day"
            series = await con.fetch(f"""
                SELECT date_trunc('{bucket}', created_at) AS t,
                       count(*) AS n,
                       avg(latency_ms)::int AS avg_latency_ms,
                       coalesce(sum(input_tokens),0)::bigint AS input_tokens,
                       coalesce(sum(output_tokens),0)::bigint AS output_tokens
                FROM interactions WHERE created_at >= {since}
                GROUP BY 1 ORDER BY 1
            """)
            top_sources = await con.fetch(f"""
                SELECT s->>'section' AS section, count(*) AS n
                FROM interactions, jsonb_array_elements(sources) s
                WHERE created_at >= {since}
                GROUP BY 1 ORDER BY n DESC LIMIT 8
            """)
        return {
            "totals": dict(totals),
            "by_model": [dict(r) for r in by_model],
            "by_mode": [dict(r) for r in by_mode],
            "series": [{**dict(r), "t": r["t"].isoformat()} for r in series],
            "bucket": bucket,
            "top_sections": [dict(r) for r in top_sources],
        }

    async def list_interactions(self, limit: int, offset: int, q: str | None) -> dict[str, Any]:
        assert self.pool
        where, args = "", []
        if q:
            where = "WHERE question ILIKE $3 OR answer ILIKE $3"
            args = [f"%{q}%"]
        async with self.pool.acquire() as con:
            rows = await con.fetch(f"""
                SELECT id, conversation_id, mode, backend, model, question, answer,
                       input_tokens, output_tokens, requests, tool_calls, latency_ms,
                       retrieval_ms, llm_ms, cache_hit, sources, error, feedback, created_at
                FROM interactions {where}
                ORDER BY created_at DESC LIMIT $1 OFFSET $2
            """, limit, offset, *args)
            total = await con.fetchval(
                f"SELECT count(*) FROM interactions {where.replace('$3', '$1')}", *args
            )
        items = []
        for r in rows:
            d = dict(r)
            d["id"] = str(d["id"])
            d["created_at"] = d["created_at"].isoformat()
            d["sources"] = json.loads(d["sources"]) if isinstance(d["sources"], str) else d["sources"]
            items.append(d)
        return {"items": items, "total": total}
