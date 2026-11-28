"""OpenTelemetry setup with in-memory span inspection for local debugging and benchmarks."""

from __future__ import annotations

import os
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

_exporter = InMemorySpanExporter()
_configured = False


def configure_telemetry(service_name: str = "fastapi-latency-lab") -> trace.Tracer:
    """Configure OpenTelemetry once and return a tracer instance."""
    global _configured
    if not _configured:
        resource = Resource.create({"service.name": service_name})
        provider = TracerProvider(resource=resource)
        provider.add_span_processor(SimpleSpanProcessor(_exporter))
        if os.getenv("OTEL_EXPORTER_CONSOLE") == "1":
            provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
        trace.set_tracer_provider(provider)
        _configured = True
    return trace.get_tracer(service_name)


def get_finished_spans() -> list[ReadableSpan]:
    """Return all recorded spans from the in-memory exporter."""
    return list(_exporter.get_finished_spans())


def clear_spans() -> None:
    """Clear recorded spans between test or benchmark runs."""
    _exporter.clear()


def summarize_traces(spans: list[ReadableSpan]) -> dict[str, Any]:
    """Group spans by trace_id (excluding /debug endpoints) and compute trace stats."""
    traces: dict[str, list[ReadableSpan]] = {}
    for span in spans:
        tid = format(span.context.trace_id, "032x")
        traces.setdefault(tid, []).append(span)

    filtered_traces = {
        tid: sp_list
        for tid, sp_list in traces.items()
        if not any("/debug/traces" in (s.name or "") for s in sp_list)
    }

    if not filtered_traces:
        return {"trace_count": 0, "avg_spans_per_trace": 0.0, "sample_waterfall": []}

    span_counts = [len(s) for s in filtered_traces.values()]
    sample_spans = next(iter(filtered_traces.values()))
    sample_spans_sorted = sorted(sample_spans, key=lambda s: s.start_time or 0)
    trace_start = sample_spans_sorted[0].start_time or 0

    waterfall = []
    for s in sample_spans_sorted:
        start_ms = ((s.start_time or trace_start) - trace_start) / 1_000_000
        dur_ms = ((s.end_time or s.start_time or 0) - (s.start_time or 0)) / 1_000_000
        waterfall.append(
            {
                "name": s.name,
                "offset_ms": round(start_ms, 2),
                "duration_ms": round(dur_ms, 2),
                "attributes": dict(s.attributes or {}),
            }
        )

    return {
        "trace_count": len(traces),
        "avg_spans_per_trace": round(sum(span_counts) / len(span_counts), 2),
        "sample_waterfall": waterfall,
    }
