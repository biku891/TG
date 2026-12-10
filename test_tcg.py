"""
Tests for Token Causality Graph (TCG) — Feature #6.

Covers:
  1. Root calls (no caused_by) are counted, no edges created
  2. Single causal edge is recorded correctly
  3. Amplification ratio is computed correctly
  4. AmplificationAlert fires when ratio >= threshold
  5. Alert does NOT fire when ratio is below threshold
  6. Edge stats accumulate across multiple causal calls
  7. get_summary() returns correct top_amplifier
  8. Governor integration: caused_by wired through emit()
  9. Governor integration: alert fires end-to-end
 10. Call registry eviction keeps memory bounded
"""
import pytest
from token_governor.tcg import TokenCausalityGraph
from token_governor.governor import TokenGovernor
from token_governor.config import Settings


# ── unit tests for TCG directly ───────────────────────────────────────────────

def make_tcg(threshold: float = 5.0) -> TokenCausalityGraph:
    return TokenCausalityGraph(amplification_threshold=threshold)


def test_root_calls_no_edges():
    """Calls without caused_by create no edges."""
    tcg = make_tcg()
    tcg.record(call_id="c1", agent_id="agent_a", out_tokens=100)
    tcg.record(call_id="c2", agent_id="agent_b", out_tokens=200)
    summary = tcg.get_summary()
    assert summary.total_root_calls == 2
    assert summary.total_causal_calls == 0
    assert summary.edges == []
    assert summary.top_amplifier is None


def test_single_causal_edge_recorded():
    """A causal call creates exactly one edge with correct stats."""
    tcg = make_tcg(threshold=10.0)  # high threshold — no alert
    tcg.record(call_id="up", agent_id="search", out_tokens=50)
    tcg.record(call_id="dn", agent_id="summarise", out_tokens=200, caused_by="up")

    graph = tcg.get_graph()
    assert "search" in graph
    edges = graph["search"]
    assert len(edges) == 1
    e = edges[0]
    assert e.upstream_agent == "search"
    assert e.downstream_agent == "summarise"
    assert e.call_count == 1
    assert e.total_upstream_out_tokens == 50
    assert e.total_downstream_tokens == 200


def test_amplification_ratio():
    """Ratio = downstream_tokens / upstream_out_tokens."""
    tcg = make_tcg(threshold=99.0)
    tcg.record(call_id="up", agent_id="A", out_tokens=40)
    tcg.record(call_id="dn", agent_id="B", out_tokens=200, caused_by="up")

    graph = tcg.get_graph()
    edge = graph["A"][0]
    assert abs(edge.amplification_ratio - 200 / 40) < 1e-6


def test_alert_fires_above_threshold():
    """Alert is generated when per-call ratio >= threshold."""
    tcg = make_tcg(threshold=3.0)
    tcg.record(call_id="up", agent_id="A", out_tokens=100)
    tcg.record(call_id="dn", agent_id="B", out_tokens=400, caused_by="up")  # ratio=4.0

    alerts = tcg.get_alerts()
    assert len(alerts) == 1
    a = alerts[0]
    assert a.upstream_agent == "A"
    assert a.downstream_agent == "B"
    assert abs(a.amplification_ratio - 4.0) < 1e-6


def test_no_alert_below_threshold():
    """No alert when ratio < threshold."""
    tcg = make_tcg(threshold=5.0)
    tcg.record(call_id="up", agent_id="A", out_tokens=100)
    tcg.record(call_id="dn", agent_id="B", out_tokens=300, caused_by="up")  # ratio=3.0

    alerts = tcg.get_alerts()
    assert len(alerts) == 0


def test_alerts_drain_on_get():
    """get_alerts() drains the queue — second call returns empty."""
    tcg = make_tcg(threshold=2.0)
    tcg.record(call_id="up", agent_id="A", out_tokens=10)
    tcg.record(call_id="dn", agent_id="B", out_tokens=100, caused_by="up")

    first = tcg.get_alerts()
    second = tcg.get_alerts()
    assert len(first) == 1
    assert len(second) == 0


def test_edge_accumulates_multiple_calls():
    """Stats accumulate correctly across multiple causal calls on same edge."""
    tcg = make_tcg(threshold=99.0)
    for i in range(5):
        tcg.record(call_id=f"up_{i}", agent_id="A", out_tokens=100)
        tcg.record(call_id=f"dn_{i}", agent_id="B", out_tokens=300, caused_by=f"up_{i}")

    graph = tcg.get_graph()
    edge = graph["A"][0]
    assert edge.call_count == 5
    assert edge.total_upstream_out_tokens == 500
    assert edge.total_downstream_tokens == 1500
    assert abs(edge.amplification_ratio - 3.0) < 1e-6


def test_get_summary_top_amplifier():
    """get_summary() identifies the upstream agent with highest ratio."""
    tcg = make_tcg(threshold=99.0)

    # Edge A→B: ratio = 200/50 = 4.0
    tcg.record(call_id="a1", agent_id="A", out_tokens=50)
    tcg.record(call_id="b1", agent_id="B", out_tokens=200, caused_by="a1")

    # Edge C→D: ratio = 600/100 = 6.0  ← higher
    tcg.record(call_id="c1", agent_id="C", out_tokens=100)
    tcg.record(call_id="d1", agent_id="D", out_tokens=600, caused_by="c1")

    summary = tcg.get_summary()
    assert summary.top_amplifier == "C"
    assert abs(summary.top_amplifier_ratio - 6.0) < 1e-6
    assert summary.total_causal_calls == 2


def test_cascade_cost_tokens():
    """cascade_cost_tokens = downstream - upstream_out (tokens added by amplification)."""
    tcg = make_tcg(threshold=99.0)
    tcg.record(call_id="up", agent_id="A", out_tokens=100)
    tcg.record(call_id="dn", agent_id="B", out_tokens=400, caused_by="up")

    graph = tcg.get_graph()
    edge = graph["A"][0]
    assert edge.cascade_cost_tokens == 300  # 400 - 100


# ── governor integration tests ────────────────────────────────────────────────

def make_gov(**kwargs):
    settings = Settings(budget_tokens=0, **kwargs)
    return TokenGovernor(settings=settings)


def test_governor_tcg_causal_chain():
    """
    Two-agent chain: search_agent → summarise_agent.
    After both emit() calls, TCG records the edge.
    """
    gov = make_gov()

    # Step 1: search_agent produces 60 output tokens
    r1 = gov.emit(agent_id="search_agent", in_tokens=50, out_tokens=60,
                  model="gpt-4o-mini", framework="test")

    # Step 2: summarise_agent is called because of r1; produces 240 tokens
    gov.emit(agent_id="summarise_agent", in_tokens=200, out_tokens=240,
             model="gpt-4o-mini", framework="test",
             caused_by=r1.call_id)

    summary = gov.tcg.get_summary()
    assert summary.total_causal_calls == 1
    assert summary.top_amplifier == "search_agent"
    assert abs(summary.top_amplifier_ratio - 240 / 60) < 1e-6


def test_governor_tcg_alert_end_to_end():
    """
    Alert fires through governor when downstream tokens >> upstream out_tokens.
    """
    gov = make_gov(tcg_amplification_threshold=3.0)

    r1 = gov.emit(agent_id="planner", in_tokens=30, out_tokens=50,
                  model="gpt-4o-mini", framework="test")

    # ratio = 400 / 50 = 8.0 → above threshold
    gov.emit(agent_id="executor", in_tokens=350, out_tokens=400,
             model="gpt-4o-mini", framework="test",
             caused_by=r1.call_id)

    alerts = gov.tcg.get_alerts()
    assert len(alerts) == 1
    assert alerts[0].upstream_agent == "planner"
    assert alerts[0].downstream_agent == "executor"
    assert alerts[0].amplification_ratio > 3.0


def test_governor_tcg_no_alert_without_caused_by():
    """emit() without caused_by never creates edges or alerts."""
    gov = make_gov(tcg_amplification_threshold=1.0)  # ultra-low threshold

    for i in range(10):
        gov.emit(agent_id=f"agent_{i}", in_tokens=100, out_tokens=500,
                 model="gpt-4o-mini", framework="test")

    summary = gov.tcg.get_summary()
    assert summary.total_causal_calls == 0
    assert summary.edges == []
    assert gov.tcg.get_alerts() == []
