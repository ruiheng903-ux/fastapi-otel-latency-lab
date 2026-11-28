"""FastAPI application comparing a naive blocking/N+1 endpoint against an optimized version."""

from __future__ import annotations

import asyncio
import hashlib
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Query
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from app.db import (
    fetch_user_order_stats_sync,
    fetch_user_summaries_batched,
    fetch_users_sync,
    init_db,
)
from app.telemetry import clear_spans, configure_telemetry, get_finished_spans, summarize_traces

tracer = configure_telemetry()


def compute_audit_digest(user_id: int, total_cents: int, order_count: int) -> str:
    """CPU-bound digest simulating synchronous signing/checksum work per record."""
    payload = f"{user_id}:{total_cents}:{order_count}".encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", payload, b"audit-salt-v1", 2_000).hex()[:16]


def compute_digests_batch(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compute audit digests for all rows (safe to offload to a worker thread)."""
    enriched: list[dict[str, Any]] = []
    for row in rows:
        enriched.append(
            {
                **row,
                "audit_digest": compute_audit_digest(
                    row["id"], row["total_cents"], row["order_count"]
                ),
            }
        )
    return enriched


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="FastAPI OpenTelemetry Latency Lab", lifespan=lifespan)
FastAPIInstrumentor.instrument_app(app)


@app.get("/v1/users/summary")
async def get_users_summary_v1(limit: int = Query(default=40, ge=1, le=200)) -> dict[str, Any]:
    """Naive implementation: blocking sqlite3 + N+1 queries + event-loop CPU blocking."""
    with tracer.start_as_current_span("db.fetch_users_sync") as span:
        span.set_attribute("db.system", "sqlite")
        span.set_attribute("db.query.pattern", "select_users")
        users = fetch_users_sync(limit)
        span.set_attribute("app.users.count", len(users))

    results: list[dict[str, Any]] = []
    for user in users:
        with tracer.start_as_current_span("db.fetch_user_orders_sync") as span:
            span.set_attribute("db.system", "sqlite")
            span.set_attribute("db.query.pattern", "n_plus_one")
            span.set_attribute("app.user.id", user["id"])
            stats = fetch_user_order_stats_sync(user["id"])

        with tracer.start_as_current_span("cpu.compute_audit_digest_blocking"):
            digest = compute_audit_digest(
                user["id"], stats["total_cents"], stats["order_count"]
            )

        results.append({**user, **stats, "audit_digest": digest})

    return {"version": "v1", "count": len(results), "items": results}


@app.get("/v2/users/summary")
async def get_users_summary_v2(limit: int = Query(default=40, ge=1, le=200)) -> dict[str, Any]:
    """Optimized implementation: single async JOIN query + offloaded CPU work."""
    with tracer.start_as_current_span("db.fetch_user_summaries_batched") as span:
        span.set_attribute("db.system", "sqlite")
        span.set_attribute("db.query.pattern", "batched_join")
        rows = await fetch_user_summaries_batched(limit)
        span.set_attribute("app.users.count", len(rows))

    with tracer.start_as_current_span("cpu.compute_audit_digests_offloaded") as span:
        span.set_attribute("app.batch.size", len(rows))
        results = await asyncio.to_thread(compute_digests_batch, rows)

    return {"version": "v2", "count": len(results), "items": results}


@app.get("/debug/traces")
async def debug_traces() -> dict[str, Any]:
    """Expose in-memory OpenTelemetry trace summary for the benchmark harness."""
    return summarize_traces(get_finished_spans())


@app.post("/debug/traces/reset")
async def reset_traces() -> dict[str, str]:
    """Reset in-memory spans before starting a new benchmark run."""
    clear_spans()
    return {"status": "cleared"}
