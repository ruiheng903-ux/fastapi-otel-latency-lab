# FastAPI OpenTelemetry Latency Lab

A self-contained, runnable laboratory demonstrating how **blocking database calls**, **N+1 queries**, and **event-loop CPU blocking** hide behind normal single-request timings in FastAPI—and how to catch and fix them using OpenTelemetry spans and concurrent load testing.

No Docker or external collector required: everything runs locally on Python 3.12 with SQLite (`sqlite3` vs `aiosqlite`) and OpenTelemetry's `InMemorySpanExporter`.

## Quickstart

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# 1. Verify v1 and v2 return identical payloads and compare span counts
pytest -v

# 2. Run the 20-request concurrent benchmark
python benchmark.py
```

To also print raw OpenTelemetry spans to stdout:

```bash
OTEL_EXPORTER_CONSOLE=1 uvicorn app.main:app --port 8000
```

## Verified Benchmark Results (20 Concurrent Requests, `limit=40`)

| Metric | `/v1/users/summary` (Naive) | `/v2/users/summary` (Optimized) | Improvement |
| :--- | ---: | ---: | ---: |
| **Total Wall Time** | 5,145.43 ms | 1,190.65 ms | **4.32x faster** |
| **p50 Latency** | 2,582.41 ms | 808.80 ms | **3.19x faster** |
| **p95 Latency** | 5,064.40 ms | 1,146.24 ms | **4.42x lower** |
| **Throughput** | 3.89 req/s | 16.80 req/s | **4.32x higher** |
| **Avg Spans / Trace** | 84.00 | 5.00 | **-94% span volume** |

## Project Layout

- `app/db.py` — Deterministic SQLite seeding (200 users, 4,000 orders), blocking N+1 helpers, and a single `aiosqlite` batched `LEFT JOIN` query.
- `app/telemetry.py` — OpenTelemetry `TracerProvider` setup with `InMemorySpanExporter` and trace waterfall summarizer.
- `app/main.py` — Instrumented FastAPI app exposing `/v1/users/summary` and `/v2/users/summary`.
- `tests/test_api.py` — Behavior-equivalence and span-count regression tests.
- `benchmark.py` — Reproducible concurrent benchmark harness using `uvicorn` and `httpx.AsyncClient`.
