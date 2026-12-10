"""
Token Causality Graph (TCG)
===========================
Tracks *how much* each agent's output inflates downstream agents' token usage.

Design
------
When agent B is called because agent A produced output that became B's input,
the caller passes ``caused_by=<call_id_of_A>``.  TCG records a directed edge:

    A ──(amplification_ratio)──▶ B

where amplification_ratio = B_tokens / A_out_tokens.

This answers: "Which agent is the biggest token amplifier in this pipeline?"

Key properties
--------------
* Live and cheap — no extra LLM calls, O(1) per emit().
* No external deps — pure Python dataclass/dict.
* Thread-safe via a single lock.
* Plugs in after spans are appended in governor.emit().

Public API
----------
tcg = TokenCausalityGraph(amplification_threshold=5.0)

# called by governor.emit() — never call directly
tcg.record(
    call_id="...",
    agent_id="search_agent",
    out_tokens=120,
    caused_by="...",          # call_id of upstream agent (optional)
    caused_by_agent="...",    # agent_id of upstream (optional, filled by governor)
    caused_by_out_tokens=24,  # out_tokens of the upstream call
)

# query
summary = tcg.get_summary()          # CausalitySummary
alerts  = tcg.get_alerts()           # list[AmplificationAlert] since last call
graph   = tcg.get_graph()            # dict[upstream_agent, list[EdgeStat]]
"""
from __future__ import annotations

import threading
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


# ── data structures ───────────────────────────────────────────────────────────

@dataclass
class EdgeStat:
    """Aggregate stats for one upstream→downstream agent pair."""
    upstream_agent: str
    downstream_agent: str
    call_count: int = 0
    total_upstream_out_tokens: int = 0
    total_downstream_tokens: int = 0

    @property
    def amplification_ratio(self) -> float:
        """Average tokens produced downstream per upstream output token."""
        if self.total_upstream_out_tokens == 0:
            return 0.0
        return self.total_downstream_tokens / self.total_upstream_out_tokens

    @property
    def cascade_cost_tokens(self) -> int:
        """Extra tokens attributable to this edge."""
        return max(0, self.total_downstream_tokens - self.total_upstream_out_tokens)


@dataclass
class AmplificationAlert:
    """Fired when a single call has amplification_ratio > threshold."""
    upstream_agent: str
    downstream_agent: str
    upstream_call_id: str
    downstream_call_id: str
    upstream_out_tokens: int
    downstream_tokens: int
    amplification_ratio: float
    threshold: float


@dataclass
class CausalitySummary:
    """High-level summary returned by get_summary()."""
    total_causal_calls: int               # calls that had a caused_by
    total_root_calls: int                 # calls with no caused_by
    top_amplifier: Optional[str]          # upstream agent with highest avg ratio
    top_amplifier_ratio: float
    top_amplified: Optional[str]          # downstream agent that blows up most
    total_cascade_tokens: int             # tokens attributable to amplification
    edges: List[EdgeStat]                 # all edges, sorted by ratio desc


# ── call registry (maps call_id → agent_id + out_tokens) ─────────────────────

@dataclass
class _CallInfo:
    agent_id: str
    out_tokens: int


# ── main class ────────────────────────────────────────────────────────────────

class TokenCausalityGraph:
    """
    Maintains a directed weighted graph of agent→agent token amplification.

    Parameters
    ----------
    amplification_threshold : float
        Ratio of downstream_tokens / upstream_out_tokens above which an
        AmplificationAlert is generated.  Default 5.0 (5× amplification).
    max_call_registry : int
        How many recent call_id→info entries to keep (ring-buffer style).
        Prevents unbounded memory growth in long-running pipelines.
    """

    def __init__(
        self,
        amplification_threshold: float = 5.0,
        max_call_registry: int = 10_000,
    ) -> None:
        self._threshold = amplification_threshold
        self._max_registry = max_call_registry
        self._lock = threading.Lock()

        # call_id → _CallInfo  (recently seen calls)
        self._call_registry: Dict[str, _CallInfo] = {}
        self._call_order: List[str] = []          # for eviction

        # (upstream_agent, downstream_agent) → EdgeStat
        self._edges: Dict[Tuple[str, str], EdgeStat] = {}

        # alerts since last get_alerts() drain
        self._pending_alerts: List[AmplificationAlert] = []

        # counters
        self._total_causal = 0
        self._total_root = 0

    # ── internal helpers ──────────────────────────────────────────────────────

    def _register_call(self, call_id: str, agent_id: str, out_tokens: int) -> None:
        """Add call to registry; evict oldest if full."""
        if call_id in self._call_registry:
            return
        if len(self._call_order) >= self._max_registry:
            oldest = self._call_order.pop(0)
            self._call_registry.pop(oldest, None)
        self._call_registry[call_id] = _CallInfo(agent_id=agent_id, out_tokens=out_tokens)
        self._call_order.append(call_id)

    def _get_or_create_edge(self, upstream: str, downstream: str) -> EdgeStat:
        key = (upstream, downstream)
        if key not in self._edges:
            self._edges[key] = EdgeStat(
                upstream_agent=upstream,
                downstream_agent=downstream,
            )
        return self._edges[key]

    # ── public write API (called by governor) ─────────────────────────────────

    def record(
        self,
        call_id: str,
        agent_id: str,
        out_tokens: int,
        caused_by: Optional[str] = None,
        caused_by_agent: Optional[str] = None,
        caused_by_out_tokens: Optional[int] = None,
    ) -> None:
        """
        Record one LLM call.

        Parameters
        ----------
        call_id              : unique ID for this call (from governor)
        agent_id             : agent that made this call
        out_tokens           : output tokens this call produced
        caused_by            : call_id of the upstream call that caused this one
        caused_by_agent      : agent_id of that upstream call (governor fills this
                               from its call registry when only caused_by is given)
        caused_by_out_tokens : out_tokens of that upstream call (governor fills this)
        """
        with self._lock:
            # Always register this call so future downstreams can look it up
            self._register_call(call_id, agent_id, out_tokens)

            if not caused_by:
                self._total_root += 1
                return

            # Resolve upstream info — either passed directly or looked up
            upstream_agent = caused_by_agent
            upstream_out = caused_by_out_tokens

            if upstream_agent is None or upstream_out is None:
                info = self._call_registry.get(caused_by)
                if info is None:
                    # upstream call not in registry (too old or not recorded) — skip
                    self._total_root += 1
                    return
                upstream_agent = upstream_agent or info.agent_id
                upstream_out = upstream_out if upstream_out is not None else info.out_tokens

            if upstream_out == 0:
                # can't compute ratio — treat as root
                self._total_root += 1
                return

            self._total_causal += 1
            downstream_tokens = out_tokens  # total tokens this call used

            # Update edge
            edge = self._get_or_create_edge(upstream_agent, agent_id)
            edge.call_count += 1
            edge.total_upstream_out_tokens += upstream_out
            edge.total_downstream_tokens += downstream_tokens

            # Check alert threshold (per-call ratio)
            ratio = downstream_tokens / upstream_out
            if ratio >= self._threshold:
                self._pending_alerts.append(AmplificationAlert(
                    upstream_agent=upstream_agent,
                    downstream_agent=agent_id,
                    upstream_call_id=caused_by,
                    downstream_call_id=call_id,
                    upstream_out_tokens=upstream_out,
                    downstream_tokens=downstream_tokens,
                    amplification_ratio=ratio,
                    threshold=self._threshold,
                ))

    # ── public read API ───────────────────────────────────────────────────────

    def get_alerts(self) -> List[AmplificationAlert]:
        """Drain and return pending amplification alerts."""
        with self._lock:
            alerts = list(self._pending_alerts)
            self._pending_alerts.clear()
            return alerts

    def get_graph(self) -> Dict[str, List[EdgeStat]]:
        """
        Return the graph as {upstream_agent: [EdgeStat, ...]} sorted by ratio desc.
        """
        with self._lock:
            result: Dict[str, List[EdgeStat]] = defaultdict(list)
            for edge in self._edges.values():
                result[edge.upstream_agent].append(edge)
            # sort each list by amplification ratio descending
            for edges in result.values():
                edges.sort(key=lambda e: e.amplification_ratio, reverse=True)
            return dict(result)

    def get_summary(self) -> CausalitySummary:
        """Return a high-level summary of the causality graph."""
        with self._lock:
            if not self._edges:
                return CausalitySummary(
                    total_causal_calls=self._total_causal,
                    total_root_calls=self._total_root,
                    top_amplifier=None,
                    top_amplifier_ratio=0.0,
                    top_amplified=None,
                    total_cascade_tokens=0,
                    edges=[],
                )

            edges_sorted = sorted(
                self._edges.values(),
                key=lambda e: e.amplification_ratio,
                reverse=True,
            )

            top_edge = edges_sorted[0]
            # agent that most inflates its downstream
            top_amplifier = top_edge.upstream_agent
            top_amplifier_ratio = top_edge.amplification_ratio
            # downstream agent that receives the most inflated workload
            top_amplified = max(
                self._edges.values(),
                key=lambda e: e.total_downstream_tokens,
            ).downstream_agent

            total_cascade = sum(e.cascade_cost_tokens for e in self._edges.values())

            return CausalitySummary(
                total_causal_calls=self._total_causal,
                total_root_calls=self._total_root,
                top_amplifier=top_amplifier,
                top_amplifier_ratio=top_amplifier_ratio,
                top_amplified=top_amplified,
                total_cascade_tokens=total_cascade,
                edges=edges_sorted,
            )

    def reset(self) -> None:
        """Clear all state (useful for tests)."""
        with self._lock:
            self._call_registry.clear()
            self._call_order.clear()
            self._edges.clear()
            self._pending_alerts.clear()
            self._total_causal = 0
            self._total_root = 0
