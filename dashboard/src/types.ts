// ── Types mirroring token_governor Python models ──────────────────────────

export interface TraceSpan {
  span_id: string;
  parent_span_id: string | null;
  trace_id: string;
  agent_id: string;
  framework: string;
  model: string;
  task_type: string;
  in_tokens: number;
  out_tokens: number;
  cost_usd: number;
  latency_ms: number;
  value_score: number;
  roi_score: number;
  policy_applied: string | null;
  policy_action: string | null;
  timestamp: number;       // unix epoch float
  children?: TraceSpan[];  // populated client-side
}

export interface AgentProfile {
  agent_id: string;
  detected_pattern: string;
  call_count: number;
  framework: string;
  first_seen: number;
  last_seen: number;
  avg_roi_score: number;
}

export interface DriftEvent {
  span_id: string;
  agent_id: string;
  ratio: number;
  severity: "high" | "medium";
  event_type: "drift_alert" | "drift_resolved";
  timestamp: number;
}

export interface DashboardSnapshot {
  total_calls: number;
  total_tokens: number;
  total_cost_usd: number;
  budget_tokens: number;
  budget_used_pct: number;
  avg_latency_ms: number;
  avg_roi_score: number;
  worst_roi_agent: string;
  best_roi_agent: string;
  policies_applied: number;
  drift_active: boolean;
  drift_ratio: number;
  patched_frameworks: string[];
  policy_mode: string;
  spans: TraceSpan[];
  agent_profiles: AgentProfile[];
  drift_events: DriftEvent[];
  tokens_by_model: Record<string, number>;
  cost_by_model: Record<string, number>;
}

export type PolicyAction = "block" | "downgrade" | "prune" | "cache" | null;

export interface SSEEvent {
  type: "snapshot" | "span" | "drift" | "policy";
  data: unknown;
}

// ── Feature #4: Budget Pools ───────────────────────────────────────────────
export interface BudgetPool {
  pool_id: string;
  name: string;
  budget_tokens: number;
  used_tokens: number;
  throttle_at_pct: number;
  agents: string[];
  used_pct: number;
  exhausted: boolean;
  throttling: boolean;
  remaining_tokens: number;
  created_at: number;
}

// ── Feature #1: Zombie Alerts ─────────────────────────────────────────────
export interface ZombieAlert {
  alert_id: string;
  agent_id: string;
  session_id: string;
  zombie_score: number;
  total_tokens: number;
  unique_output_ratio: number;
  loop_calls: number;
  killed: boolean;
  postmortem: string;
  timestamp: number;
}

// ── Feature #2: Outcome Attribution ──────────────────────────────────────
export interface OutcomeRecord {
  outcome_id: string;
  resolved: boolean;
  value_usd: number;
  tokens_spent: number;
  cost_usd: number;
  call_ids: string[];
  agent_id: string;
  description: string;
  roi_ratio: number;
  created_at: number;
  resolved_at: number | null;
}

// ── Feature #5: Model Recommendations ────────────────────────────────────
export interface ModelRecommendation {
  task_type: string;
  recommended_model: string;
  reason: string;
  avg_quality_score: number;
  avg_cost_per_call: number;
  sample_count: number;
  pareto_rank: number;
}

// ── Alerts ────────────────────────────────────────────────────────────────
export interface AlertRecord {
  id: string;
  event: string;
  severity: string;
  title: string;
  body: string;
  data: Record<string, unknown>;
  timestamp: number;
  delivered: boolean;
  channels: string[];
}

// ── Extended snapshot ─────────────────────────────────────────────────────
export interface ExtendedSnapshot extends DashboardSnapshot {
  budget_pools: BudgetPool[];
  zombie_alerts: ZombieAlert[];
  outcomes: OutcomeRecord[];
  outcome_stats: {
    total_outcomes: number;
    resolved_outcomes: number;
    total_cost_usd: number;
    total_value_usd: number;
    avg_roi_ratio: number;
  };
  model_recommendations: Record<string, ModelRecommendation>;
  alert_history: AlertRecord[];
}
