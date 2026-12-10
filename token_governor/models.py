"""
Pydantic data models shared across the codebase.
"""
from __future__ import annotations

import time
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class TaskType(str, Enum):
    generation = "generation"
    retrieval = "retrieval"
    reasoning = "reasoning"
    tool = "tool"
    eval = "eval"
    unknown = "unknown"


class CallRecord(BaseModel):
    """Immutable record of a single LLM call."""

    call_id: str
    timestamp: float = Field(default_factory=time.time)
    framework: str
    model: str
    agent_id: str
    task_type: TaskType
    in_tokens: int
    out_tokens: int
    latency_ms: float
    cost_usd: float
    value_score: float  # 0.0–1.0 EWMA value
    roi_score: float  # value / (tokens/1000)
    policy_applied: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class TraceSpan(BaseModel):
    """
    A single span in a distributed trace tree.
    Parent/child relationships are established via parent_span_id.
    When agent code passes metadata={"trace_id": "...", "parent_span_id": "..."}
    Token Governor links spans into a tree automatically.
    """

    span_id: str                        # == call_id
    parent_span_id: Optional[str] = None  # None = root span
    trace_id: str                       # groups related spans
    agent_id: str
    framework: str
    model: str
    task_type: str
    in_tokens: int
    out_tokens: int
    cost_usd: float
    latency_ms: float
    value_score: float
    roi_score: float
    policy_applied: Optional[str] = None
    policy_action: Optional[str] = None  # "block"|"downgrade"|"prune"|"cache"
    timestamp: float = Field(default_factory=time.time)


class DriftEvent(BaseModel):
    call_id: str
    timestamp: float
    agent_id: str
    drift_ratio: float
    baseline_tokens: float
    actual_tokens: int
    severity: str  # "medium" | "high"


class AgentProfile(BaseModel):
    agent_id: str
    detected_pattern: str = "unknown"
    call_count: int = 0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    avg_roi_score: float = 0.0
    call_types: List[str] = Field(default_factory=list)
    framework: str = ""
    first_seen: float = Field(default_factory=time.time)
    last_seen: float = Field(default_factory=time.time)


class DashboardSnapshot(BaseModel):
    """Full state snapshot emitted on each SSE tick / REST response.

    Shape is designed to match the React dashboard's DashboardSnapshot TypeScript interface.
    """

    timestamp: float = Field(default_factory=time.time)

    # ── Summary counters ──────────────────────────────────────────────────────
    total_calls: int
    total_tokens: int
    total_cost_usd: float
    avg_latency_ms: float
    policy_mode: str

    # ── Budget ────────────────────────────────────────────────────────────────
    budget_tokens: int
    budget_used_pct: float          # 0–100 (React reads this, not raw counts)

    # ── ROI ───────────────────────────────────────────────────────────────────
    avg_roi_score: float            # global EWMA
    worst_roi_agent: str
    best_roi_agent: str

    # ── Policies ──────────────────────────────────────────────────────────────
    policies_applied: int           # count (React shows a single int)
    patched_frameworks: List[str]   # e.g. ["langchain", "openai"]

    # ── Drift ─────────────────────────────────────────────────────────────────
    drift_ratio: float
    drift_active: bool

    # ── Per-model breakdown ───────────────────────────────────────────────────
    tokens_by_model: Dict[str, int]
    cost_by_model: Dict[str, float]

    # ── Trace spans (last 200, flat — React builds tree client-side) ──────────
    spans: List[TraceSpan] = Field(default_factory=list)

    # ── Agent profiles list ───────────────────────────────────────────────────
    agent_profiles: List[AgentProfile] = Field(default_factory=list)

    # ── Drift event feed ──────────────────────────────────────────────────────
    drift_events: List[DriftEvent] = Field(default_factory=list)


class PolicyAction(BaseModel):
    """Decision returned by a policy evaluator."""

    should_block: bool = False
    should_downgrade: bool = False
    downgrade_to_model: Optional[str] = None
    should_prune_context: bool = False
    prune_ratio: float = 0.0
    policy_name: str = "none"
    reason: str = ""


# ── Feature #4: Shared Budget Ledger ─────────────────────────────────────────

class BudgetPool(BaseModel):
    """A shared token budget pool that multiple agents draw from."""
    pool_id: str
    name: str
    budget_tokens: int
    used_tokens: int = 0
    created_at: float = Field(default_factory=time.time)
    throttle_at_pct: float = 80.0        # switch to smaller model at this %
    agents: List[str] = Field(default_factory=list)   # registered agent_ids

    @property
    def used_pct(self) -> float:
        return round(self.used_tokens / self.budget_tokens * 100, 2) if self.budget_tokens else 0.0

    @property
    def exhausted(self) -> bool:
        return self.used_tokens >= self.budget_tokens

    @property
    def throttling(self) -> bool:
        return self.used_pct >= self.throttle_at_pct and not self.exhausted


# ── Feature #1: Zombie Loop Terminator ───────────────────────────────────────

class ZombieAlert(BaseModel):
    """Fired when an agent session looks like a runaway loop."""
    alert_id: str
    agent_id: str
    session_id: str
    zombie_score: float          # 0.0–1.0; >0.7 triggers kill
    total_tokens: int
    unique_output_ratio: float   # unique outputs / total calls
    loop_calls: int              # calls since last unique output
    killed: bool = False
    postmortem: str = ""
    timestamp: float = Field(default_factory=time.time)


# ── Feature #2: Outcome Attribution ──────────────────────────────────────────

class OutcomeRecord(BaseModel):
    """Links a business outcome to the token calls that produced it."""
    outcome_id: str              # e.g. "JIRA-442", "PR-123"
    resolved: bool = False
    value_usd: float = 0.0       # estimated business value
    tokens_spent: int = 0
    cost_usd: float = 0.0
    call_ids: List[str] = Field(default_factory=list)
    agent_id: str = ""
    description: str = ""
    created_at: float = Field(default_factory=time.time)
    resolved_at: Optional[float] = None
    # Computed fields — stored so model_dump() includes them
    roi_ratio: float = 0.0       # value_usd / cost_usd

    def model_post_init(self, __context: Any) -> None:
        """Recompute roi_ratio whenever model is built/updated."""
        if self.cost_usd > 0:
            object.__setattr__(self, "roi_ratio", round(self.value_usd / self.cost_usd, 2))


# ── Feature #3: Pre-Run Cost Forecaster ──────────────────────────────────────

class ForecastResult(BaseModel):
    """Predicted cost for an agent run before it starts."""
    task_type: str
    agent_id: str
    predicted_tokens: int
    predicted_cost_usd: float
    confidence: float            # 0.0–1.0
    training_samples: int        # how many historical runs the model was trained on
    will_exceed_budget: bool = False
    recommended_model: Optional[str] = None
    timestamp: float = Field(default_factory=time.time)


# ── Feature #5: Model Router ──────────────────────────────────────────────────

class ModelRecommendation(BaseModel):
    """Smart model suggestion based on historical performance data."""
    task_type: str
    recommended_model: str
    reason: str
    avg_quality_score: float     # value_hint average for this model+task
    avg_cost_per_call: float
    sample_count: int
    pareto_rank: int             # 1 = best cost/quality tradeoff
    timestamp: float = Field(default_factory=time.time)


# ── Extended DashboardSnapshot ────────────────────────────────────────────────

class ExtendedSnapshot(BaseModel):
    """Wraps DashboardSnapshot and adds the 5 new feature payloads."""
    # Budget pools
    budget_pools: List[BudgetPool] = Field(default_factory=list)
    # Zombie alerts (last 50)
    zombie_alerts: List[ZombieAlert] = Field(default_factory=list)
    # Outcome records (last 100)
    outcomes: List[OutcomeRecord] = Field(default_factory=list)
    # Latest forecasts per task_type
    forecasts: Dict[str, Any] = Field(default_factory=dict)
    # Model router recommendations per task_type
    model_recommendations: Dict[str, Any] = Field(default_factory=dict)
