"""
TokenGovernor — the central state machine.
Thread-safe via asyncio event loop + a threading.Lock for sync callers.
"""
from __future__ import annotations

import asyncio
import queue
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Coroutine, Deque, Dict, List, Optional, TypeVar

from token_governor.advanced_features import (
    BudgetLedger,
    CostForecaster,
    ModelRouter,
    OutcomeAttributor,
    ZombieTerminator,
)
from token_governor.tcg import TokenCausalityGraph
from token_governor.config import Settings, get_settings
from token_governor.exceptions import BudgetExceededError, PersistenceError
from token_governor.features import (
    check_drift,
    compute_roi,
    detect_pattern,
    drift_severity,
    update_agent_profile,
    update_roi_state,
)
from token_governor.bocpd import BOCPDState, make_bocpd_state
from token_governor.logging_config import configure_logging, get_logger
from token_governor.models import (
    AgentProfile,
    CallRecord,
    DashboardSnapshot,
    DriftEvent,
    ForecastResult,
    ModelRecommendation,
    OutcomeRecord,
    TaskType,
    TraceSpan,
    ZombieAlert,
)
from token_governor.alerts import AlertConfig, AlertsEngine
from token_governor.policies import PolicyContext, evaluate_all
from token_governor.pricing import compute_cost

logger = get_logger("token_governor.governor")

T = TypeVar("T")


@dataclass
class _State:
    """In-memory mutable state. All mutations happen under _lock."""

    # Totals
    total_calls: int = 0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    total_latency_ms: float = 0.0

    # Budget tracking
    budget_used: int = 0
    budget_window_start: float = field(default_factory=time.time)

    # ROI
    roi_global: float = 0.0
    roi_scores: Dict[str, List[float]] = field(default_factory=dict)
    worst_roi_agent: str = ""
    best_roi_agent: str = ""

    # Fingerprinting
    agent_profiles: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    call_sequence: Deque[str] = field(default_factory=lambda: deque(maxlen=20))
    detected_pattern: str = "unknown"

    # Drift — global (kept for dashboard backwards compat)
    baseline_window: Deque[int] = field(default_factory=lambda: deque(maxlen=30))
    baseline_calls_seen: int = 0
    drift_ratio: float = 1.0
    drift_active: bool = False
    drift_alerts: int = 0
    # Drift — per-agent (the real detection: each agent compared to its own baseline)
    agent_baseline_windows: Dict[str, Any] = field(default_factory=dict)
    agent_baseline_calls_seen: Dict[str, int] = field(default_factory=dict)
    agent_drift_active: Dict[str, bool] = field(default_factory=dict)
    # Drift — BOCPD (Bayesian change-point detection, catches gradual drift)
    agent_bocpd: Dict[str, BOCPDState] = field(default_factory=dict)
    bocpd_changepoint_prob: float = 0.0   # last fired agent's cp probability

    # Breakdowns
    tokens_by_model: Dict[str, int] = field(default_factory=dict)
    cost_by_model: Dict[str, float] = field(default_factory=dict)
    calls_by_framework: Dict[str, int] = field(default_factory=dict)
    policies_applied_counts: Dict[str, int] = field(default_factory=dict)
    policies_applied_total: int = 0

    # Trace spans ring buffer (last 200 for the React trace tree)
    spans: Deque["TraceSpan"] = field(default_factory=lambda: deque(maxlen=200))

    # Drift event feed (last 100)
    drift_events: Deque["DriftEvent"] = field(default_factory=lambda: deque(maxlen=100))

    # Patched frameworks seen
    patched_frameworks: set = field(default_factory=set)

    # EWMA value score
    value_score: float = 0.5


class TokenGovernor:
    """
    Singleton-like governor — use the module-level `governor` instance,
    or create your own for testing.
    """

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self._settings = settings or get_settings()
        self._state = _State()
        self._lock = threading.Lock()
        self._db: Optional[Any] = None  # token_governor.db.Database
        self._sse_subscribers: List[asyncio.Queue[str]] = []  # type: ignore[type-arg]
        self._event_queue: queue.Queue[str] = queue.Queue(maxsize=1000)
        self._running = False
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._flush_thread: Optional[threading.Thread] = None

        # ── Advanced feature engines ──────────────────────────────────────────
        self.budget_ledger = BudgetLedger()
        self.zombie_terminator = ZombieTerminator()
        self.outcome_attributor = OutcomeAttributor()
        self.tcg = TokenCausalityGraph(
            amplification_threshold=self._settings.tcg_amplification_threshold,
        )
        self.cost_forecaster = CostForecaster(
            pricing_fn=lambda tokens: compute_cost("unknown", tokens // 2, tokens // 2)
        )
        self.model_router = ModelRouter()

        # ── Alerts engine ─────────────────────────────────────────────────────
        self.alerts = AlertsEngine(AlertConfig(), project="default")

        # Cost spike threshold: alert if single call > $0.10 by default
        self._cost_spike_threshold: float = 0.10

        # Weekly reporter (lazy-init; started via configure_reporter())
        self._reporter: Optional[Any] = None

        configure_logging(
            level=self._settings.log_level.value,
            json_logs=self._settings.log_json,
            log_file=self._settings.log_file,
        )
        logger.info(
            "governor_initialized",
            mode=self._settings.policy_mode.value,
            dashboard_port=self._settings.dashboard_port,
        )

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    async def start(self) -> None:
        """Open DB, start background flush thread."""
        if self._running:
            return
        from token_governor.db import Database

        self._db = Database(self._settings.database_url)
        await self._db.open()
        self._running = True
        logger.info("governor_started")

    async def stop(self) -> None:
        """Graceful shutdown: flush queued events, close DB."""
        self._running = False
        if self._db is not None:
            await self._db.close()
        logger.info("governor_stopped")

    # ── Core emit (called by patch layer) ─────────────────────────────────────

    def emit(
        self,
        in_tokens: int,
        out_tokens: int,
        model: str,
        framework: str,
        agent_id: str = "default",
        task_type: str = "generation",
        latency_ms: float = 0.0,
        metadata: Optional[Dict[str, Any]] = None,
        value_hint: float = 0.5,
        # Feature #1: Zombie detection extras (optional)
        session_id: str = "",
        output_text: str = "",
        tool_name: str = "",
        tool_input_hash: str = "",
        # Feature #2: Outcome attribution (optional)
        outcome_id: str = "",
        # Feature #4: Budget pool deduction (optional)
        pool_id: str = "",
        # Feature #6: Token Causality Graph (optional)
        caused_by: str = "",   # call_id of the upstream call that triggered this one
    ) -> CallRecord:
        """
        Record a completed LLM call. Thread-safe. Returns CallRecord.
        May raise BudgetExceededError if budget is exhausted.
        """
        meta = metadata or {}
        call_id = str(uuid.uuid4())
        ts = time.time()

        with self._lock:
            # Budget window reset
            self._reset_budget_window_if_needed(ts)

            # Policy context
            ctx = PolicyContext(
                in_tokens=in_tokens,
                out_tokens=out_tokens,
                model=model,
                framework=framework,
                agent_id=agent_id,
                value_score=self._state.value_score,
                total_tokens_used=self._state.budget_used,
                budget_tokens=self._settings.budget_tokens,
                context_window=self._model_context_window(model),
                baseline_tokens_per_call=(
                    sum(self._state.baseline_window) / len(self._state.baseline_window)
                    if self._state.baseline_window
                    else 0.0
                ),
                baseline_calls_seen=self._state.baseline_calls_seen,
                settings=self._settings,
                metadata={**meta, "task_type": task_type},
            )
            action = evaluate_all(ctx)

            if action.should_block:
                raise BudgetExceededError(
                    self._state.budget_used,
                    self._settings.budget_tokens,
                )

            # Update EWMA value
            alpha = 0.3
            self._state.value_score = (
                alpha * value_hint + (1 - alpha) * self._state.value_score
            )

            cost = compute_cost(model, in_tokens, out_tokens)

            # Feature 1: ROI
            roi = 0.0
            if self._settings.enable_roi_scoring:
                roi = compute_roi(self._state.value_score, in_tokens, out_tokens)
                new_global, worst, best = update_roi_state(
                    roi,
                    self._state.roi_global,
                    self._state.roi_scores,
                    agent_id,
                    self._settings.roi_ewma_alpha,
                )
                self._state.roi_global = new_global
                self._state.worst_roi_agent = worst
                self._state.best_roi_agent = best

            # Feature 2: Fingerprinting
            if self._settings.enable_fingerprinting:
                self._state.call_sequence.append(task_type)
                self._state.detected_pattern = detect_pattern(self._state.call_sequence)
                update_agent_profile(
                    self._state.agent_profiles,
                    agent_id,
                    task_type,
                    framework,
                    self._state.detected_pattern,
                    ts,
                )
                profile = self._state.agent_profiles[agent_id]
                profile["total_tokens"] = profile.get("total_tokens", 0) + (in_tokens + out_tokens)
                profile["total_cost_usd"] = profile.get("total_cost_usd", 0.0) + cost

            # Feature 3: Drift — per-agent baseline (fixes global-window dilution)
            # Problem with global window: when agent A drifts, its spiked tokens
            # enter the shared baseline, raising the average so the ratio never
            # sustainably crosses 2.5×. Per-agent windows compare each agent only
            # against its own history, so a single agent's drift is always caught.
            drift_event: Optional[DriftEvent] = None
            if self._settings.enable_drift_detection:
                # ── per-agent window (primary) ─────────────────────────────────
                if agent_id not in self._state.agent_baseline_windows:
                    self._state.agent_baseline_windows[agent_id] = deque(maxlen=30)
                    self._state.agent_baseline_calls_seen[agent_id] = 0
                    self._state.agent_drift_active[agent_id] = False

                self._state.agent_baseline_calls_seen[agent_id] += 1
                ratio, new_agent_active, event_type = check_drift(
                    in_tokens,
                    out_tokens,
                    self._state.agent_baseline_windows[agent_id],
                    self._state.agent_baseline_calls_seen[agent_id],
                    self._state.agent_drift_active[agent_id],
                    self._settings.drift_threshold,
                    self._settings.drift_baseline_calls,
                )
                self._state.agent_drift_active[agent_id] = new_agent_active

                # ── global window (kept for dashboard overview) ────────────────
                self._state.baseline_calls_seen += 1
                _, _, _ = check_drift(
                    in_tokens, out_tokens,
                    self._state.baseline_window,
                    self._state.baseline_calls_seen,
                    self._state.drift_active,
                    self._settings.drift_threshold,
                    self._settings.drift_baseline_calls,
                )
                self._state.drift_ratio = ratio  # show per-agent ratio on dashboard
                self._state.drift_active = any(self._state.agent_drift_active.values())

                if event_type == "drift_alert":
                    self._state.drift_alerts += 1
                    agent_window = self._state.agent_baseline_windows[agent_id]
                    baseline = (
                        sum(agent_window) / len(agent_window)
                        if agent_window else 0.0
                    )
                    drift_event = DriftEvent(
                        call_id=call_id,
                        timestamp=ts,
                        agent_id=agent_id,
                        drift_ratio=ratio,
                        baseline_tokens=baseline,
                        actual_tokens=in_tokens + out_tokens,
                        severity=drift_severity(ratio),
                    )
                    logger.warning(
                        "drift_alert",
                        agent=agent_id,
                        ratio=f"{ratio:.1f}x",
                        severity=drift_severity(ratio),
                    )
                elif event_type == "drift_resolved":
                    self._state.drift_active = False
                    logger.info("drift_resolved", agent=agent_id, ratio=f"{ratio:.1f}x")

                # ── BOCPD (Bayesian change-point detection) ────────────────────
                # Catches gradual drift the ratio test misses.
                # Fires independently — both detectors can fire on the same call.
                if self._settings.enable_bocpd:
                    if agent_id not in self._state.agent_bocpd:
                        self._state.agent_bocpd[agent_id] = make_bocpd_state(
                            prior_mu=float(in_tokens + out_tokens),
                            hazard_lambda=self._settings.bocpd_hazard_lambda,
                            changepoint_threshold=self._settings.bocpd_changepoint_threshold,
                            min_calls=self._settings.drift_baseline_calls,
                        )
                    bocpd_st = self._state.agent_bocpd[agent_id]
                    cp_prob, bocpd_active, bocpd_event = bocpd_st.update(
                        float(in_tokens + out_tokens)
                    )
                    self._state.bocpd_changepoint_prob = cp_prob
                    if bocpd_event == "drift_alert":
                        self._state.drift_alerts += 1
                        self._state.drift_active = True
                        agent_window = self._state.agent_baseline_windows.get(agent_id, deque())
                        baseline = (
                            sum(agent_window) / len(agent_window)
                            if agent_window else bocpd_st.prior_mu
                        )
                        if drift_event is None:  # don't double-create
                            drift_event = DriftEvent(
                                call_id=call_id,
                                timestamp=ts,
                                agent_id=agent_id,
                                drift_ratio=bocpd_st.regime_mu / max(1.0, baseline),
                                baseline_tokens=baseline,
                                actual_tokens=in_tokens + out_tokens,
                                severity=drift_severity(
                                    bocpd_st.regime_mu / max(1.0, baseline)
                                ),
                            )
                        logger.warning(
                            "bocpd_drift_alert",
                            agent=agent_id,
                            changepoint_prob=f"{cp_prob:.3f}",
                            regime_mu=f"{bocpd_st.regime_mu:.0f}",
                            prior_mu=f"{bocpd_st.prior_mu:.0f}",
                        )
                    elif bocpd_event == "drift_resolved":
                        logger.info(
                            "bocpd_drift_resolved",
                            agent=agent_id,
                            changepoint_prob=f"{cp_prob:.3f}",
                        )

            # Accumulate totals
            self._state.total_calls += 1
            self._state.total_tokens += in_tokens + out_tokens
            self._state.total_cost_usd += cost
            self._state.total_latency_ms += latency_ms
            self._state.budget_used += in_tokens + out_tokens

            self._state.tokens_by_model[model] = (
                self._state.tokens_by_model.get(model, 0) + in_tokens + out_tokens
            )
            self._state.cost_by_model[model] = (
                self._state.cost_by_model.get(model, 0.0) + cost
            )
            self._state.calls_by_framework[framework] = (
                self._state.calls_by_framework.get(framework, 0) + 1
            )

            policy_name = action.policy_name if action.policy_name != "none" else None
            policy_action_str: Optional[str] = None
            if policy_name and (action.should_downgrade or action.should_prune_context):
                self._state.policies_applied_counts[policy_name] = (
                    self._state.policies_applied_counts.get(policy_name, 0) + 1
                )
                self._state.policies_applied_total += 1
                if action.should_block:
                    policy_action_str = "block"
                elif action.should_downgrade:
                    policy_action_str = "downgrade"
                elif action.should_prune_context:
                    policy_action_str = "prune"

            # Track patched frameworks
            self._state.patched_frameworks.add(framework)

            record = CallRecord(
                call_id=call_id,
                timestamp=ts,
                framework=framework,
                model=model,
                agent_id=agent_id,
                task_type=TaskType(task_type) if task_type in TaskType.__members__ else TaskType.unknown,
                in_tokens=in_tokens,
                out_tokens=out_tokens,
                latency_ms=latency_ms,
                cost_usd=cost,
                value_score=self._state.value_score,
                roi_score=roi,
                policy_applied=policy_name,
                metadata=meta,
            )

            # Build TraceSpan for the React trace tree
            # Agents pass trace_id / parent_span_id via metadata to link spans
            trace_id = meta.get("trace_id") or call_id
            parent_span_id = meta.get("parent_span_id")
            span = TraceSpan(
                span_id=call_id,
                parent_span_id=parent_span_id,
                trace_id=trace_id,
                agent_id=agent_id,
                framework=framework,
                model=model,
                task_type=task_type,
                in_tokens=in_tokens,
                out_tokens=out_tokens,
                cost_usd=cost,
                latency_ms=latency_ms,
                value_score=self._state.value_score,
                roi_score=roi,
                policy_applied=policy_name,
                policy_action=policy_action_str,
                timestamp=ts,
            )
            self._state.spans.append(span)

            # Store drift event in ring buffer too
            if drift_event is not None:
                self._state.drift_events.append(drift_event)
                self.alerts.drift_detected(
                    agent_id=agent_id,
                    ratio=drift_event.drift_ratio,
                    severity=drift_event.severity,
                )

            # Cost spike alert
            if cost > self._cost_spike_threshold:
                self.alerts.cost_spike(agent_id=agent_id, cost_usd=cost,
                                       threshold_usd=self._cost_spike_threshold)

        # ── Advanced features (outside main lock — they have their own state) ──

        # Feature #4: Deduct from budget pool if specified
        if pool_id:
            self.budget_ledger.deduct(pool_id, in_tokens + out_tokens, agent_id)
            # Fire pool alerts after deduction
            pool = self.budget_ledger.get_pool(pool_id)
            if pool is not None:
                used_pct = pool.used_tokens / pool.budget_tokens if pool.budget_tokens else 0
                if pool.exhausted:
                    self.alerts.pool_exhausted(pool_id=pool_id, name=pool.name,
                                               budget=pool.budget_tokens)
                elif used_pct * 100 >= pool.throttle_at_pct:
                    self.alerts.pool_throttling(pool_id=pool_id, name=pool.name,
                                                pct=round(used_pct * 100, 1))

        # Feature #1: Zombie loop detection
        _sid = session_id or agent_id  # use agent_id as session_id if not given
        zombie_alert = self.zombie_terminator.observe(
            agent_id=agent_id,
            session_id=_sid,
            in_tokens=in_tokens,
            out_tokens=out_tokens,
            output_text=output_text or meta.get("output_text", ""),
            tool_name=tool_name or meta.get("tool_name", ""),
            tool_input_hash=tool_input_hash or meta.get("tool_input_hash", ""),
        )
        if zombie_alert:
            logger.warning("zombie_terminated", agent=agent_id, session=_sid,
                           tokens=zombie_alert.total_tokens)
            if zombie_alert.killed:
                self.alerts.zombie_killed(
                    agent_id=agent_id,
                    session_id=_sid,
                    tokens=zombie_alert.total_tokens,
                    score=zombie_alert.zombie_score,
                    postmortem=zombie_alert.postmortem,
                )
            else:
                self.alerts.zombie_detected(agent_id=agent_id, score=zombie_alert.zombie_score)

        # Feature #2: Outcome attribution
        if outcome_id:
            self.outcome_attributor.tag_call(
                call_id=call_id,
                outcome_id=outcome_id,
                agent_id=agent_id,
                cost_usd=record.cost_usd,
                tokens=in_tokens + out_tokens,
            )

        # Feature #3: Record for forecaster training
        prompt_len = len(meta.get("prompt", "")) or (in_tokens * 4)  # ~4 chars/token
        self.cost_forecaster.record(
            task_type=task_type,
            agent_id=agent_id,
            prompt_length=prompt_len,
            actual_tokens=in_tokens + out_tokens,
            actual_cost_usd=record.cost_usd,
        )

        # Feature #5: Model router observation
        self.model_router.observe(
            task_type=task_type,
            model=model,
            value_hint=value_hint,
            cost_usd=record.cost_usd,
        )

        # Feature #6: Token Causality Graph
        # Records how this call's output may amplify downstream token usage.
        # caused_by is the call_id of the upstream call; governor resolves
        # upstream agent_id + out_tokens from its own span history.
        upstream_out_tokens: Optional[int] = None
        upstream_agent_id: Optional[str] = None
        if caused_by:
            # Walk span history to find the upstream span (recent spans first)
            with self._lock:
                for span in reversed(list(self._state.spans)):
                    if span.span_id == caused_by:
                        upstream_out_tokens = span.out_tokens
                        upstream_agent_id = span.agent_id
                        break
        self.tcg.record(
            call_id=call_id,
            agent_id=agent_id,
            out_tokens=out_tokens,
            caused_by=caused_by or None,
            caused_by_agent=upstream_agent_id,
            caused_by_out_tokens=upstream_out_tokens,
        )
        # Log any new TCG alerts without draining them (peek, don't consume).
        # Callers read alerts via gov.tcg.get_alerts(); the governor only logs.
        if caused_by:
            for ta in list(self.tcg._pending_alerts):  # peek — do NOT drain
                logger.warning(
                    "tcg_amplification_alert",
                    upstream_agent=ta.upstream_agent,
                    downstream_agent=ta.downstream_agent,
                    ratio=f"{ta.amplification_ratio:.1f}x",
                    downstream_tokens=ta.downstream_tokens,
                    upstream_out_tokens=ta.upstream_out_tokens,
                )

        # Persist asynchronously (fire and forget into thread-safe queue)
        self._enqueue_persist(record, drift_event)

        # Fire SSE event
        self._fire_sse()

        logger.debug(
            "call_recorded",
            framework=framework,
            model=model,
            agent=agent_id,
            tokens=in_tokens + out_tokens,
            cost_usd=f"{cost:.6f}",
            roi=f"{roi:.3f}",
        )
        return record

    # ── Stats ─────────────────────────────────────────────────────────────────

    def snapshot(self) -> DashboardSnapshot:
        with self._lock:
            s = self._state
            settings = self._settings
            avg_lat = s.total_latency_ms / s.total_calls if s.total_calls else 0.0
            budget = settings.budget_tokens
            budget_used_pct = (
                round(s.budget_used / budget * 100, 2) if budget > 0 else 0.0
            )

            # Build AgentProfile list from raw profile dicts
            agent_profile_list: List[AgentProfile] = []
            for aid, prof in s.agent_profiles.items():
                roi_scores = s.roi_scores.get(aid, [])
                avg_roi = (
                    sum(roi_scores) / len(roi_scores) if roi_scores else 0.0
                )
                agent_profile_list.append(
                    AgentProfile(
                        agent_id=aid,
                        detected_pattern=prof.get("detected_pattern", "unknown"),
                        call_count=prof.get("call_count", 0),
                        total_tokens=prof.get("total_tokens", 0),
                        total_cost_usd=prof.get("total_cost_usd", 0.0),
                        avg_roi_score=avg_roi,
                        call_types=prof.get("call_types", []),
                        framework=prof.get("framework", ""),
                        first_seen=prof.get("first_seen", 0.0),
                        last_seen=prof.get("last_seen", 0.0),
                    )
                )

            return DashboardSnapshot(
                total_calls=s.total_calls,
                total_tokens=s.total_tokens,
                total_cost_usd=s.total_cost_usd,
                avg_latency_ms=avg_lat,
                policy_mode=settings.policy_mode.value,
                budget_tokens=budget,
                budget_used_pct=budget_used_pct,
                avg_roi_score=s.roi_global,
                worst_roi_agent=s.worst_roi_agent,
                best_roi_agent=s.best_roi_agent,
                policies_applied=s.policies_applied_total,
                patched_frameworks=sorted(s.patched_frameworks),
                drift_ratio=s.drift_ratio,
                drift_active=s.drift_active,
                tokens_by_model=dict(s.tokens_by_model),
                cost_by_model=dict(s.cost_by_model),
                spans=list(s.spans),
                agent_profiles=agent_profile_list,
                drift_events=list(s.drift_events),
            )

    def get_stats(self) -> Dict[str, Any]:
        snap = self.snapshot().model_dump()
        # Inject advanced feature data into the stats payload
        snap["budget_pools"] = self.budget_ledger.all_pools_dict()
        snap["zombie_alerts"] = [a.model_dump() for a in self.zombie_terminator.get_alerts()[-50:]]
        snap["outcomes"] = self.outcome_attributor.all_dict()[:100]
        snap["outcome_stats"] = self.outcome_attributor.stats()
        snap["model_recommendations"] = self.model_router.all_recommendations()
        snap["alert_history"] = self.alerts.history()[-50:]
        return snap

    # ── Feature #4: Budget Ledger public API ──────────────────────────────────

    def create_pool(self, pool_id: str, name: str, budget_tokens: int,
                    throttle_at_pct: float = 80.0) -> Dict[str, Any]:
        pool = self.budget_ledger.create_pool(pool_id, name, budget_tokens, throttle_at_pct)
        self._fire_sse()
        return pool.model_dump()

    def check_pool(self, pool_id: str) -> Dict[str, Any]:
        return self.budget_ledger.check_pool(pool_id)

    def reset_pool(self, pool_id: str) -> bool:
        result = self.budget_ledger.reset_pool(pool_id)
        if result:
            self._fire_sse()
        return result

    def register_agent_to_pool(self, pool_id: str, agent_id: str) -> bool:
        return self.budget_ledger.register_agent(pool_id, agent_id)

    def delete_pool(self, pool_id: str) -> bool:
        result = self.budget_ledger.delete_pool(pool_id)
        if result:
            self._fire_sse()
        return result

    # ── Feature #1: Zombie Terminator public API ──────────────────────────────

    def zombie_status(self, agent_id: str, session_id: str = "") -> Dict[str, Any]:
        return self.zombie_terminator.session_status(agent_id, session_id or agent_id)

    def reset_zombie_session(self, agent_id: str, session_id: str = "") -> None:
        self.zombie_terminator.reset_session(agent_id, session_id or agent_id)

    # ── Feature #2: Outcome Attribution public API ────────────────────────────

    def resolve_outcome(self, outcome_id: str, value_usd: float = 0.0,
                        description: str = "") -> Optional[Dict[str, Any]]:
        rec = self.outcome_attributor.resolve(outcome_id, value_usd, description)
        if rec:
            self._fire_sse()
            return rec.model_dump()
        return None

    def get_outcome(self, outcome_id: str) -> Optional[Dict[str, Any]]:
        rec = self.outcome_attributor.get_outcome(outcome_id)
        return rec.model_dump() if rec else None

    # ── Feature #3: Forecaster public API ────────────────────────────────────

    def forecast(
        self,
        task_type: str,
        agent_id: str = "*",
        prompt_length: int = 0,
        budget_tokens: Optional[int] = None,
    ) -> Dict[str, Any]:
        result = self.cost_forecaster.forecast(
            task_type=task_type,
            agent_id=agent_id,
            prompt_length=prompt_length,
            budget_tokens=budget_tokens,
            recommended_model=self.model_router.recommend(task_type) and
                             self.model_router.recommend(task_type).recommended_model,
        )
        return result.model_dump()

    # ── Feature #5: Model Router public API ───────────────────────────────────

    def recommend_model(self, task_type: str,
                        quality_threshold: float = 0.75) -> Optional[Dict[str, Any]]:
        rec = self.model_router.recommend(task_type, quality_threshold)
        return rec.model_dump() if rec else None

    def model_leaderboard(self, task_type: str) -> List[Dict[str, Any]]:
        return self.model_router.leaderboard(task_type)

    # ── Alerts public API ─────────────────────────────────────────────────────

    def configure_alerts(self, config: "AlertConfig") -> None:
        """Replace the current AlertConfig at runtime (thread-safe)."""
        self.alerts.update_config(config)
        if self._reporter is not None:
            self._reporter.update_alert_config(config)

    def configure_reporter(self, alert_config: Optional["AlertConfig"] = None,
                           auto_start: bool = True) -> None:
        """Set up the weekly report scheduler."""
        from token_governor.reporter import WeeklyReporter
        self._reporter = WeeklyReporter(self, alert_config or self.alerts.config)
        if auto_start:
            self._reporter.start_scheduler()

    def generate_report(self, save_path: Optional[str] = None) -> Dict[str, Any]:
        """Generate the weekly report immediately. Returns metadata dict."""
        from token_governor.reporter import WeeklyReporter
        if self._reporter is None:
            self._reporter = WeeklyReporter(self, self.alerts.config)
        return self._reporter.send_now(save_path=save_path)

    def get_alert_history(self) -> List[Dict[str, Any]]:
        """Return last 200 fired alerts for the dashboard."""
        return self.alerts.history()

    # ── SSE subscription ──────────────────────────────────────────────────────

    def subscribe_sse(self) -> "asyncio.Queue[str]":
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=100)
        with self._lock:
            self._sse_subscribers.append(q)
        return q

    def unsubscribe_sse(self, q: "asyncio.Queue[str]") -> None:
        with self._lock:
            try:
                self._sse_subscribers.remove(q)
            except ValueError:
                pass

    def _fire_sse(self) -> None:
        """Push snapshot JSON to all SSE queues (non-blocking, drops if full)."""
        import json

        snapshot = self.snapshot()
        payload = "data: " + json.dumps(snapshot.model_dump()) + "\n\n"
        with self._lock:
            dead: list[Any] = []
            for q in self._sse_subscribers:
                try:
                    q.put_nowait(payload)
                except asyncio.QueueFull:
                    dead.append(q)
            for q in dead:
                self._sse_subscribers.remove(q)

    # ── Persistence queue ─────────────────────────────────────────────────────

    def _enqueue_persist(
        self,
        record: CallRecord,
        drift_event: Optional[DriftEvent],
    ) -> None:
        """Put records into thread-safe queue; a background coroutine drains it."""
        try:
            self._event_queue.put_nowait(("call", record))
            if drift_event is not None:
                self._event_queue.put_nowait(("drift", drift_event))
        except queue.Full:
            logger.warning("event_queue_full_dropping_record", call_id=record.call_id)

    async def _drain_persist_queue(self) -> None:
        """Background task: drain the event queue and persist to DB."""
        while self._running or not self._event_queue.empty():
            try:
                kind, obj = self._event_queue.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.1)
                continue

            if self._db is None:
                continue

            try:
                if kind == "call":
                    await self._db.insert_call(obj)
                elif kind == "drift":
                    await self._db.insert_drift_event(obj)
            except PersistenceError as exc:
                logger.error("persist_failed", kind=kind, error=str(exc))
            finally:
                self._event_queue.task_done()

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _reset_budget_window_if_needed(self, now: float) -> None:
        window = self._settings.budget_window_seconds
        if now - self._state.budget_window_start >= window:
            self._state.budget_used = 0
            self._state.budget_window_start = now
            logger.debug("budget_window_reset")

    def _model_context_window(self, model: str) -> int:
        windows = {
            "claude-opus": 200_000,
            "claude-sonnet": 200_000,
            "claude-haiku": 200_000,
            "gpt-4o": 128_000,
            "gpt-4": 128_000,
            "o3": 200_000,
            "gemini-1.5": 1_000_000,
            "gemini-2.0": 1_000_000,
            "llama3": 8_192,
            "mixtral": 32_768,
            "mistral": 32_768,
            "command": 128_000,
        }
        model_lower = model.lower()
        for key, window in windows.items():
            if key in model_lower:
                return window
        return 8_192


# ── Module-level singleton ────────────────────────────────────────────────────

governor = TokenGovernor()
