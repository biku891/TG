"""
Novel features: ROI scoring, Agent Fingerprinting, Drift Detection.
All are pure stateless computation functions; state lives in Governor._state.
"""
from __future__ import annotations

from collections import deque
from typing import Any, Deque, Dict, Optional, Tuple

# ── Feature 1: Token ROI Score ────────────────────────────────────────────────

_ROI_MAX = 999.0


def compute_roi(value_score: float, in_tokens: int, out_tokens: int) -> float:
    """Return value-per-kilotoken ratio, capped at ROI_MAX."""
    total_k = max(1, (in_tokens + out_tokens) / 1000.0)
    return min(_ROI_MAX, value_score / total_k)


def update_roi_state(
    roi: float,
    roi_global: float,
    roi_scores: Dict[str, list[float]],
    agent_id: str,
    alpha: float = 0.2,
) -> Tuple[float, str, str]:
    """
    Blend roi into global EWMA; update per-agent list.
    Returns (new_roi_global, worst_roi_agent, best_roi_agent).
    """
    new_global = alpha * roi + (1 - alpha) * roi_global

    if agent_id not in roi_scores:
        roi_scores[agent_id] = []
    roi_scores[agent_id].append(roi)
    # Keep last 100 per agent to avoid unbounded memory
    if len(roi_scores[agent_id]) > 100:
        roi_scores[agent_id] = roi_scores[agent_id][-100:]

    if len(roi_scores) >= 2:
        avgs = {aid: sum(scores) / len(scores) for aid, scores in roi_scores.items()}
        worst = min(avgs, key=lambda k: avgs[k])
        best = max(avgs, key=lambda k: avgs[k])
    elif len(roi_scores) == 1:
        aid = next(iter(roi_scores))
        worst = best = aid
    else:
        worst = best = ""

    return new_global, worst, best


# ── Feature 2: Agent Fingerprinting ──────────────────────────────────────────

_PATTERN_SIGNATURES: Dict[Tuple[str, ...], str] = {
    ("tool", "tool", "generation"):             "tool-use agent",
    ("retrieval", "generation"):                "RAG agent",
    ("retrieval", "retrieval", "generation"):   "deep-research agent",
    ("reasoning", "generation"):                "chain-of-thought agent",
    ("generation", "eval"):                     "writer-critic loop",
    ("generation", "generation", "eval"):       "multi-draft agent",
    ("tool", "retrieval", "generation"):        "agentic pipeline",
    ("reasoning", "tool", "generation"):        "ReAct agent",
    ("generation",):                            "single-shot agent",
    ("eval", "generation"):                     "eval-driven agent",
}


def detect_pattern(call_sequence: Deque[str]) -> str:
    """
    Match the last 5→1 elements of call_sequence against pattern signatures.
    Returns the first match, or 'unknown'.
    """
    seq = list(call_sequence)
    for window in range(min(5, len(seq)), 0, -1):
        suffix = tuple(seq[-window:])
        if suffix in _PATTERN_SIGNATURES:
            return _PATTERN_SIGNATURES[suffix]
    return "unknown"


def update_agent_profile(
    agent_profiles: Dict[str, Dict[str, Any]],
    agent_id: str,
    task_type: str,
    framework: str,
    detected_pattern: str,
    timestamp: float,
) -> None:
    """Update or create an agent profile dict in-place."""
    import time as _time

    if agent_id not in agent_profiles:
        agent_profiles[agent_id] = {
            "agent_id": agent_id,
            "detected_pattern": "unknown",
            "call_count": 0,
            "call_types": [],
            "framework": framework,
            "first_seen": timestamp,
            "last_seen": timestamp,
            "total_tokens": 0,
            "total_cost_usd": 0.0,
            "avg_roi_score": 0.0,
        }

    profile = agent_profiles[agent_id]
    profile["call_count"] += 1
    profile["last_seen"] = timestamp
    profile["detected_pattern"] = detected_pattern

    types: list[str] = profile["call_types"]
    if task_type not in types:
        types.append(task_type)

    if framework and not profile.get("framework"):
        profile["framework"] = framework


# ── Feature 3: Drift Detection ────────────────────────────────────────────────

def check_drift(
    in_tokens: int,
    out_tokens: int,
    baseline_window: Deque[int],
    baseline_calls_seen: int,
    drift_active: bool,
    threshold: float,
    min_calls: int = 5,
) -> Tuple[float, bool, Optional[str]]:
    """
    Returns (drift_ratio, new_drift_active, event_type).
    event_type is 'drift_alert', 'drift_resolved', or None.
    """
    total = in_tokens + out_tokens

    # Compute baseline BEFORE appending so the current spike doesn't dilute itself
    if baseline_calls_seen < min_calls:
        baseline_window.append(total)
        return 1.0, False, None

    baseline = sum(baseline_window) / len(baseline_window) if baseline_window else 1.0
    baseline_window.append(total)  # append after baseline computed
    ratio = total / max(1.0, baseline)

    event_type: Optional[str] = None
    new_active = drift_active

    if ratio > threshold and not drift_active:
        new_active = True
        event_type = "drift_alert"
    elif ratio <= threshold and drift_active:
        new_active = False
        event_type = "drift_resolved"

    return ratio, new_active, event_type


def drift_severity(ratio: float) -> str:
    return "high" if ratio > 5.0 else "medium"
