"""Prometheus metrics collectors for the hosted control plane and isolated workers."""
from __future__ import annotations

from typing import Any, Mapping

from prometheus_client import CollectorRegistry, Counter, Histogram
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily


class _HostedMetrics:
    def __init__(self, registry: CollectorRegistry) -> None:
        self.registry = registry
        self.requests = Counter(
            "agent_economy_hosted_http_requests_total",
            "Hosted HTTP requests by bounded route template and result.",
            ("method", "route", "status"),
            registry=registry,
        )
        self.latency = Histogram(
            "agent_economy_hosted_http_request_seconds",
            "Hosted HTTP request latency by bounded route template.",
            ("method", "route"),
            registry=registry,
        )
        self.auth_rejections = Counter(
            "agent_economy_hosted_auth_rejections_total",
            "Rejected hosted authentication/authorization checks.",
            ("reason",),
            registry=registry,
        )
        self.websocket_connections = Counter(
            "agent_economy_hosted_websocket_connections_total",
            "Authorized hosted WebSocket connections.",
            registry=registry,
        )


class _SupervisorWorkerCollector:
    """Expose live isolated-worker supervision gauges/counters on /metrics."""

    def __init__(self, supervisor: Any) -> None:
        self._supervisor = supervisor

    def collect(self):
        snapshot_fn = getattr(self._supervisor, "worker_metrics_snapshot", None)
        if not callable(snapshot_fn):
            return
        stats = snapshot_fn()
        if not isinstance(stats, Mapping):
            return
        active = GaugeMetricFamily(
            "agent_economy_hosted_active_workers",
            "Live process-isolated simulation workers currently tracked by the supervisor.",
        )
        active.add_metric([], int(stats.get("active_workers", 0)))
        yield active

        loaded = GaugeMetricFamily(
            "agent_economy_hosted_loaded_runs",
            "Loaded tenant runs currently tracked by the hosted supervisor.",
        )
        loaded.add_metric([], int(stats.get("loaded_runs", 0)))
        yield loaded

        spawns = CounterMetricFamily(
            "agent_economy_hosted_worker_spawns",
            "Total process-isolated simulation worker spawns by lifecycle mode.",
            labels=["mode"],
        )
        spawn_counts = stats.get("spawns") or {}
        for mode in ("create", "open", "respawn"):
            spawns.add_metric([mode], int(spawn_counts.get(mode, 0)))
        yield spawns

        unexpected = CounterMetricFamily(
            "agent_economy_hosted_worker_unexpected_exits",
            "Total unexpected isolated worker exits detected by the supervisor.",
        )
        unexpected.add_metric([], int(stats.get("unexpected_exits", 0)))
        yield unexpected

        fences = CounterMetricFamily(
            "agent_economy_hosted_worker_lease_fences",
            "Total isolated workers fenced with SIGKILL after writer lease loss.",
        )
        fences.add_metric([], int(stats.get("lease_fences", 0)))
        yield fences
