"""
Autonomous governance policies.
Each policy is a pure function: (context) -> PolicyAction.
No side effects — the Governor applies them and records decisions.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

from token_governor.config import PolicyMode, Settings
from token_governor.models import PolicyAction


@dataclass(frozen=True)
class PolicyContext:
    """Input to every policy evaluator."""

    in_tokens: int
    out_tokens: int  # 0 on pre-call evaluation
    model: str
    framework: str
    agent_id: str
    value_score: float  # EWMA 0.0–1.0
    total_tokens_used: int
    budget_tokens: int  # 0 = unlimited
    context_window: int  # max tokens for model
    baseline_tokens_per_call: float
    baseline_calls_seen: int
    settings: Settings
    metadata: Dict[str, Any]


# ── Individual policies ───────────────────────────────────────────────────────

def policy_budget_pressure_reroute(ctx: PolicyContext) -> PolicyAction:
    """
    Block calls when >90% of token budget is consumed.
    In observer mode, never blocks.
    """
    if ctx.settings.policy_mode == PolicyMode.observer:
        return PolicyAction(policy_name="budget_pressure_reroute")

    if ctx.budget_tokens == 0:
        return PolicyAction(policy_name="budget_pressure_reroute")

    usage_ratio = ctx.total_tokens_used / ctx.budget_tokens
    if usage_ratio >= 0.90:
        return PolicyAction(
            should_block=True,
            policy_name="budget_pressure_reroute",
            reason=f"Budget {usage_ratio:.0%} consumed ({ctx.total_tokens_used}/{ctx.budget_tokens})",
        )
    return PolicyAction(policy_name="budget_pressure_reroute")


def policy_context_bloat_pruning(ctx: PolicyContext) -> PolicyAction:
    """
    Flag context pruning when input tokens exceed threshold ratio of context window.
    """
    if ctx.settings.policy_mode == PolicyMode.observer:
        return PolicyAction(policy_name="context_bloat_pruning")

    if ctx.context_window <= 0:
        return PolicyAction(policy_name="context_bloat_pruning")

    ratio = ctx.in_tokens / ctx.context_window
    threshold = ctx.settings.context_bloat_ratio

    if ratio >= threshold:
        prune_ratio = min(0.5, (ratio - threshold) * 2)
        return PolicyAction(
            should_prune_context=True,
            prune_ratio=prune_ratio,
            policy_name="context_bloat_pruning",
            reason=f"Input {ratio:.0%} of context window (threshold {threshold:.0%})",
        )
    return PolicyAction(policy_name="context_bloat_pruning")


def policy_low_value_task_downgrade(ctx: PolicyContext) -> PolicyAction:
    """
    Downgrade model when value score is below threshold (task is not worth expensive model).
    """
    if ctx.settings.policy_mode in (PolicyMode.quality, PolicyMode.observer):
        return PolicyAction(policy_name="low_value_task_downgrade")

    if ctx.value_score < ctx.settings.value_score_low_threshold:
        downgrade_map: Dict[str, Optional[str]] = {
            "anthropic": ctx.settings.downgrade_model_anthropic,
            "openai": ctx.settings.downgrade_model_openai,
            "google": ctx.settings.downgrade_model_google,
            "groq": ctx.settings.downgrade_model_groq,
        }
        downgrade_to = downgrade_map.get(ctx.framework)
        if downgrade_to and downgrade_to != ctx.model:
            return PolicyAction(
                should_downgrade=True,
                downgrade_to_model=downgrade_to,
                policy_name="low_value_task_downgrade",
                reason=f"Value score {ctx.value_score:.2f} < {ctx.settings.value_score_low_threshold}",
            )
    return PolicyAction(policy_name="low_value_task_downgrade")


def policy_quality_guard(ctx: PolicyContext) -> PolicyAction:
    """
    In quality mode, prevent downgrade of models for high-value tasks.
    Returns a no-op — enforcement is by not applying other policies.
    """
    return PolicyAction(policy_name="quality_guard")


def policy_tool_call_local_routing(ctx: PolicyContext) -> PolicyAction:
    """
    In aggressive mode, route pure tool/retrieval tasks to cheapest model.
    """
    if ctx.settings.policy_mode != PolicyMode.aggressive:
        return PolicyAction(policy_name="tool_call_local_routing")

    task_type = ctx.metadata.get("task_type", "")
    if task_type in ("tool", "retrieval") and ctx.value_score < 0.5:
        downgrade_map = {
            "anthropic": ctx.settings.downgrade_model_anthropic,
            "openai": ctx.settings.downgrade_model_openai,
            "google": ctx.settings.downgrade_model_google,
        }
        downgrade_to = downgrade_map.get(ctx.framework)
        if downgrade_to and downgrade_to != ctx.model:
            return PolicyAction(
                should_downgrade=True,
                downgrade_to_model=downgrade_to,
                policy_name="tool_call_local_routing",
                reason=f"Tool/retrieval task routed to cheaper model",
            )
    return PolicyAction(policy_name="tool_call_local_routing")


def policy_cache_injection(ctx: PolicyContext) -> PolicyAction:
    """
    Tag high-repetition prompts for caching (Anthropic prompt cache).
    Returns metadata signal — actual cache header applied by patch layer.
    """
    if not ctx.settings.enable_cache_injection:
        return PolicyAction(policy_name="cache_injection")

    # Signal via reason — patch layer reads this
    if ctx.in_tokens > 1024 and ctx.value_score > 0.6:
        return PolicyAction(
            policy_name="cache_injection",
            reason="cache_eligible",
        )
    return PolicyAction(policy_name="cache_injection")


def policy_memory_compression(ctx: PolicyContext) -> PolicyAction:
    """
    Aggressive mode: very long contexts get a compression signal.
    """
    if ctx.settings.policy_mode != PolicyMode.aggressive:
        return PolicyAction(policy_name="memory_compression")

    if ctx.in_tokens > 50_000:
        return PolicyAction(
            should_prune_context=True,
            prune_ratio=0.3,
            policy_name="memory_compression",
            reason=f"Large context ({ctx.in_tokens} tokens) flagged for compression",
        )
    return PolicyAction(policy_name="memory_compression")


# ── Policy registry ───────────────────────────────────────────────────────────

ALL_POLICIES = [
    policy_budget_pressure_reroute,
    policy_context_bloat_pruning,
    policy_low_value_task_downgrade,
    policy_quality_guard,
    policy_tool_call_local_routing,
    policy_cache_injection,
    policy_memory_compression,
]


def evaluate_all(ctx: PolicyContext) -> PolicyAction:
    """
    Run all policies and return the most restrictive combined action.
    Blocking takes precedence over downgrade; both accumulate.
    """
    combined = PolicyAction()
    for policy_fn in ALL_POLICIES:
        action = policy_fn(ctx)
        if action.should_block:
            combined = PolicyAction(
                should_block=True,
                policy_name=action.policy_name,
                reason=action.reason,
            )
            return combined  # short-circuit on block
        if action.should_downgrade and not combined.should_downgrade:
            combined = PolicyAction(
                should_downgrade=action.should_downgrade,
                downgrade_to_model=action.downgrade_to_model,
                should_prune_context=combined.should_prune_context,
                prune_ratio=combined.prune_ratio,
                policy_name=action.policy_name,
                reason=action.reason,
            )
        if action.should_prune_context and not combined.should_prune_context:
            combined = PolicyAction(
                should_block=combined.should_block,
                should_downgrade=combined.should_downgrade,
                downgrade_to_model=combined.downgrade_to_model,
                should_prune_context=True,
                prune_ratio=max(combined.prune_ratio, action.prune_ratio),
                policy_name=action.policy_name,
                reason=action.reason,
            )
    return combined
