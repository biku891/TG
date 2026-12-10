"""
Unit tests for the 3 novel features:
  - Token ROI Score
  - Agent Fingerprinting
  - Drift Detection
"""
from __future__ import annotations

from collections import deque

import pytest

from token_governor.features import (
    check_drift,
    compute_roi,
    detect_pattern,
    drift_severity,
    update_agent_profile,
    update_roi_state,
)


# ── Feature 1: Token ROI Score ────────────────────────────────────────────────

class TestROIScore:
    def test_basic_roi(self) -> None:
        roi = compute_roi(0.8, 500, 500)
        # 0.8 / (1000/1000) = 0.8
        assert abs(roi - 0.8) < 0.01

    def test_roi_capped_at_999(self) -> None:
        roi = compute_roi(1.0, 0, 0)  # denominator clamps to 1
        assert roi <= 999.0

    def test_roi_state_ewma(self) -> None:
        roi_scores: dict[str, list[float]] = {}
        new_global, worst, best = update_roi_state(
            roi=0.5, roi_global=0.0, roi_scores=roi_scores, agent_id="a1"
        )
        # alpha=0.2: 0.2*0.5 + 0.8*0.0 = 0.1
        assert abs(new_global - 0.1) < 0.001

    def test_roi_state_worst_best_agents(self) -> None:
        roi_scores: dict[str, list[float]] = {"a1": [0.1], "a2": [0.9]}
        _, worst, best = update_roi_state(0.5, 0.0, roi_scores, "a3")
        assert worst == "a1"
        assert best == "a2"

    def test_roi_state_single_agent(self) -> None:
        roi_scores: dict[str, list[float]] = {}
        _, worst, best = update_roi_state(0.5, 0.0, roi_scores, "solo")
        assert worst == "solo"
        assert best == "solo"


# ── Feature 2: Agent Fingerprinting ──────────────────────────────────────────

class TestAgentFingerprinting:
    def test_detect_rag_pattern(self) -> None:
        seq: deque[str] = deque(["retrieval", "generation"], maxlen=20)
        assert detect_pattern(seq) == "RAG agent"

    def test_detect_react_pattern(self) -> None:
        seq: deque[str] = deque(["reasoning", "tool", "generation"], maxlen=20)
        assert detect_pattern(seq) == "ReAct agent"

    def test_detect_writer_critic(self) -> None:
        seq: deque[str] = deque(["generation", "eval"], maxlen=20)
        assert detect_pattern(seq) == "writer-critic loop"

    def test_detect_tool_use_agent(self) -> None:
        seq: deque[str] = deque(["tool", "tool", "generation"], maxlen=20)
        assert detect_pattern(seq) == "tool-use agent"

    def test_detect_single_shot(self) -> None:
        seq: deque[str] = deque(["generation"], maxlen=20)
        assert detect_pattern(seq) == "single-shot agent"

    def test_unknown_pattern(self) -> None:
        seq: deque[str] = deque(["foo", "bar", "baz"], maxlen=20)
        assert detect_pattern(seq) == "unknown"

    def test_empty_sequence(self) -> None:
        seq: deque[str] = deque(maxlen=20)
        assert detect_pattern(seq) == "unknown"

    def test_update_creates_profile(self) -> None:
        profiles: dict = {}
        update_agent_profile(profiles, "agent1", "generation", "openai", "single-shot agent", 100.0)
        assert "agent1" in profiles
        assert profiles["agent1"]["call_count"] == 1
        assert profiles["agent1"]["framework"] == "openai"

    def test_update_increments_call_count(self) -> None:
        profiles: dict = {}
        for _ in range(5):
            update_agent_profile(profiles, "agent1", "generation", "openai", "single-shot agent", 100.0)
        assert profiles["agent1"]["call_count"] == 5

    def test_update_adds_unique_call_types(self) -> None:
        profiles: dict = {}
        update_agent_profile(profiles, "a", "generation", "openai", "unknown", 1.0)
        update_agent_profile(profiles, "a", "tool", "openai", "unknown", 2.0)
        update_agent_profile(profiles, "a", "generation", "openai", "unknown", 3.0)
        assert set(profiles["a"]["call_types"]) == {"generation", "tool"}


# ── Feature 3: Drift Detection ────────────────────────────────────────────────

class TestDriftDetection:
    def test_no_alert_below_min_calls(self) -> None:
        window: deque[int] = deque(maxlen=30)
        ratio, active, event = check_drift(10_000, 0, window, 2, False, 2.5, min_calls=5)
        assert event is None
        assert not active

    def test_drift_alert_fires(self) -> None:
        window: deque[int] = deque([1000] * 10, maxlen=30)
        # baseline ≈ 1000; actual = 5000 → ratio ≈ 5x > 2.5
        ratio, active, event = check_drift(5000, 0, window, 15, False, 2.5, min_calls=5)
        assert event == "drift_alert"
        assert active
        assert ratio > 2.5

    def test_drift_resolved_fires(self) -> None:
        window: deque[int] = deque([1000] * 10, maxlen=30)
        ratio, active, event = check_drift(1000, 0, window, 15, True, 2.5, min_calls=5)
        assert event == "drift_resolved"
        assert not active

    def test_no_redundant_alert(self) -> None:
        """If drift is already active, no second alert is emitted."""
        window: deque[int] = deque([1000] * 10, maxlen=30)
        ratio, active, event = check_drift(5000, 0, window, 15, True, 2.5, min_calls=5)
        assert event is None
        assert active  # stays active

    def test_severity_high(self) -> None:
        assert drift_severity(6.0) == "high"

    def test_severity_medium(self) -> None:
        assert drift_severity(3.0) == "medium"
