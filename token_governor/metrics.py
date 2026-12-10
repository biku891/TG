"""
Prometheus metrics — exposed on /metrics endpoint.
Lazy-initialized; no-op if prometheus_client is unavailable.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

try:
    from prometheus_client import (
        CONTENT_TYPE_LATEST,
        Counter,
        Gauge,
        Histogram,
        generate_latest,
    )
    _PROMETHEUS_AVAILABLE = True
except ImportError:
    _PROMETHEUS_AVAILABLE = False

if TYPE_CHECKING:
    pass


class _NullMetric:
    """Stub that silently absorbs all metric operations."""

    def labels(self, **kwargs: object) -> "_NullMetric":
        return self

    def inc(self, amount: float = 1) -> None:
        pass

    def set(self, value: float) -> None:
        pass

    def observe(self, value: float) -> None:
        pass


_null = _NullMetric()


class Metrics:
    """Lazily initializes Prometheus metrics on first access."""

    _initialized = False

    # Counters
    total_calls: Counter | _NullMetric = _null
    total_tokens: Counter | _NullMetric = _null
    total_cost_usd: Counter | _NullMetric = _null
    policy_actions: Counter | _NullMetric = _null
    drift_alerts: Counter | _NullMetric = _null

    # Gauges
    roi_global: Gauge | _NullMetric = _null
    budget_used_ratio: Gauge | _NullMetric = _null
    drift_ratio: Gauge | _NullMetric = _null
    active_agents: Gauge | _NullMetric = _null

    # Histograms
    call_latency_ms: Histogram | _NullMetric = _null
    tokens_per_call: Histogram | _NullMetric = _null

    @classmethod
    def initialize(cls) -> None:
        if cls._initialized or not _PROMETHEUS_AVAILABLE:
            return
        cls._initialized = True

        cls.total_calls = Counter(
            "tg_total_calls_total",
            "Total LLM calls recorded",
            ["framework", "model"],
        )
        cls.total_tokens = Counter(
            "tg_total_tokens_total",
            "Total tokens consumed",
            ["framework", "model", "direction"],
        )
        cls.total_cost_usd = Counter(
            "tg_total_cost_usd_total",
            "Total cost in USD",
            ["framework", "model"],
        )
        cls.policy_actions = Counter(
            "tg_policy_actions_total",
            "Number of policy actions taken",
            ["policy_name", "action_type"],
        )
        cls.drift_alerts = Counter(
            "tg_drift_alerts_total",
            "Number of drift alerts fired",
            ["agent_id", "severity"],
        )
        cls.roi_global = Gauge(
            "tg_roi_global",
            "Global EWMA token ROI score",
        )
        cls.budget_used_ratio = Gauge(
            "tg_budget_used_ratio",
            "Fraction of token budget consumed (0–1)",
        )
        cls.drift_ratio = Gauge(
            "tg_drift_ratio",
            "Current token drift ratio vs baseline",
        )
        cls.active_agents = Gauge(
            "tg_active_agents",
            "Number of unique agents seen",
        )
        cls.call_latency_ms = Histogram(
            "tg_call_latency_ms",
            "LLM call latency in milliseconds",
            ["framework", "model"],
            buckets=[10, 50, 100, 250, 500, 1000, 2500, 5000, 10000],
        )
        cls.tokens_per_call = Histogram(
            "tg_tokens_per_call",
            "Total tokens (in+out) per call",
            ["model"],
            buckets=[100, 500, 1000, 2000, 5000, 10000, 50000, 100000],
        )


def render_metrics() -> tuple[bytes, str]:
    """Return (body_bytes, content_type) for the /metrics endpoint."""
    if not _PROMETHEUS_AVAILABLE:
        return b"# prometheus_client not installed\n", "text/plain"
    return generate_latest(), CONTENT_TYPE_LATEST


metrics = Metrics()
