"""Concurrent load benchmark comparing /v1/users/summary vs /v2/users/summary."""

from __future__ import annotations

import asyncio
import json
import statistics
import subprocess
import sys
import time
from typing import Any

import httpx

BASE_URL = "http://127.0.0.1:8765"
CONCURRENCY = 20
LIMIT = 40


async def wait_for_server(client: httpx.AsyncClient, timeout_s: float = 15.0) -> None:
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        try:
            resp = await client.get(f"{BASE_URL}/debug/traces")
            if resp.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        await asyncio.sleep(0.2)
    raise RuntimeError("Uvicorn server did not start in time.")


async def run_batch(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    await client.post(f"{BASE_URL}/debug/traces/reset")

    async def single_request() -> float:
        t0 = time.perf_counter()
        resp = await client.get(f"{BASE_URL}{path}?limit={LIMIT}")
        resp.raise_for_status()
        return (time.perf_counter() - t0) * 1000.0

    batch_start = time.perf_counter()
    latencies_ms = await asyncio.gather(*(single_request() for _ in range(CONCURRENCY)))
    wall_ms = (time.perf_counter() - batch_start) * 1000.0

    trace_summary = (await client.get(f"{BASE_URL}/debug/traces")).json()
    sorted_lat = sorted(latencies_ms)
    p95_idx = min(len(sorted_lat) - 1, int(len(sorted_lat) * 0.95))

    return {
        "endpoint": path,
        "concurrency": CONCURRENCY,
        "limit": LIMIT,
        "wall_time_ms": round(wall_ms, 2),
        "p50_ms": round(statistics.median(sorted_lat), 2),
        "p95_ms": round(sorted_lat[p95_idx], 2),
        "max_ms": round(max(sorted_lat), 2),
        "rps": round(CONCURRENCY / (wall_ms / 1000.0), 2),
        "avg_spans_per_trace": trace_summary["avg_spans_per_trace"],
        "sample_waterfall": trace_summary["sample_waterfall"][:8],
    }


async def main() -> None:
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8765",
            "--log-level",
            "warning",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    try:
        async with httpx.AsyncClient(timeout=30.0, trust_env=False) as client:
            await wait_for_server(client)
            # Warmup request
            await client.get(f"{BASE_URL}/v2/users/summary?limit=5")

            v1 = await run_batch(client, "/v1/users/summary")
            v2 = await run_batch(client, "/v2/users/summary")
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()

    print("\n=== Concurrent Benchmark Results (20 concurrent requests, limit=40) ===")
    print(f"{'Metric':<24} {'v1 (Naive)':>16} {'v2 (Optimized)':>16} {'Improvement':>14}")
    print("-" * 74)
    speedup_wall = v1["wall_time_ms"] / v2["wall_time_ms"]
    speedup_p95 = v1["p95_ms"] / v2["p95_ms"]
    print(f"{'Total Wall Time (ms)':<24} {v1['wall_time_ms']:>16.2f} {v2['wall_time_ms']:>16.2f} {speedup_wall:>13.2f}x")
    print(f"{'p50 Latency (ms)':<24} {v1['p50_ms']:>16.2f} {v2['p50_ms']:>16.2f} {v1['p50_ms']/v2['p50_ms']:>13.2f}x")
    print(f"{'p95 Latency (ms)':<24} {v1['p95_ms']:>16.2f} {v2['p95_ms']:>16.2f} {speedup_p95:>13.2f}x")
    print(f"{'Max Latency (ms)':<24} {v1['max_ms']:>16.2f} {v2['max_ms']:>16.2f} {v1['max_ms']/v2['max_ms']:>13.2f}x")
    print(f"{'Throughput (req/s)':<24} {v1['rps']:>16.2f} {v2['rps']:>16.2f} {v2['rps']/v1['rps']:>13.2f}x")
    print(f"{'Avg Spans / Trace':<24} {v1['avg_spans_per_trace']:>16.2f} {v2['avg_spans_per_trace']:>16.2f} {'-' :>14}")

    print("\n=== Sample OpenTelemetry Waterfall (first 8 spans) ===")
    print("v1:", json.dumps(v1["sample_waterfall"], indent=2))
    print("v2:", json.dumps(v2["sample_waterfall"], indent=2))


if __name__ == "__main__":
    asyncio.run(main())
