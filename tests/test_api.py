"""Regression and telemetry verification tests for v1 vs v2 endpoints."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.telemetry import clear_spans, get_finished_spans


def test_v1_and_v2_return_identical_payloads() -> None:
    with TestClient(app) as client:
        r1 = client.get("/v1/users/summary?limit=25")
        r2 = client.get("/v2/users/summary?limit=25")

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json()["count"] == 25
    assert r1.json()["items"] == r2.json()["items"]


def test_v2_eliminates_n_plus_one_span_explosion() -> None:
    with TestClient(app) as client:
        clear_spans()
        r1 = client.get("/v1/users/summary?limit=20")
        assert r1.status_code == 200
        v1_spans = [s for s in get_finished_spans() if s.name.startswith(("db.", "cpu."))]

        clear_spans()
        r2 = client.get("/v2/users/summary?limit=20")
        assert r2.status_code == 200
        v2_spans = [s for s in get_finished_spans() if s.name.startswith(("db.", "cpu."))]

    # v1 runs 1 user query + 20 order queries + 20 digest spans = 41 custom spans
    assert len(v1_spans) == 41
    # v2 runs 1 batched JOIN query + 1 offloaded digest batch = 2 custom spans
    assert len(v2_spans) == 2
