"""
Unit tests for all 7 governance policies.
"""
from __future__ import annotations

import pytest

from token_governor.config import PolicyMode, Settings
from token_governor.policies import (
    PolicyContext,
    evaluate_all,
    policy_budget_pressure_reroute,
    policy_cache_injection,
    policy_context_bloat_pruning,
    policy_low_value_task_downgrade,
    policy_memory_compression,
    policy_quality_guard,
    policy_tool_call_local_routing,
)


def _ctx(**overrides: object) -> PolicyContext:
    defaults = dict(
        in_tokens=1000,
        out_tokens=200,
        model="claude-sonnet-4-5",
        framework="anthropic",
        agent_id="test-agent",
        value_score=0.5,
        total_tokens_used=0,
        budget_tokens=100_000,
        context_window=200_000,
        baseline_tokens_per_call=1200.0,
        baseline_calls_seen=10,
        settings=Settings(auth_enabled=False, auto_patch=False),
        metadata={},
    )
    defaults.update(overrides)
    return PolicyContext(**defaults)  # type: ignore[arg-type]


# ── Policy 1: Budget pressure ─────────────────────────────────────────────────

class TestBudgetPressureReroute:
    def test_no_block_under_90_pct(self) -> None:
        ctx = _ctx(total_tokens_used=80_000, budget_tokens=100_000)
        action = policy_budget_pressure_reroute(ctx)
        assert not action.should_block

    def test_blocks_at_90_pct(self) -> None:
        ctx = _ctx(total_tokens_used=90_000, budget_tokens=100_000)
        action = policy_budget_pressure_reroute(ctx)
        assert action.should_block

    def test_no_block_unlimited_budget(self) -> None:
        ctx = _ctx(total_tokens_used=999_999, budget_tokens=0)
        action = policy_budget_pressure_reroute(ctx)
        assert not action.should_block

    def test_observer_mode_never_blocks(self) -> None:
        s = Settings(auth_enabled=False, auto_patch=False, policy_mode=PolicyMode.aggressive)
        ctx = _ctx(total_tokens_used=99_000, budget_tokens=100_000, settings=Settings(
            auth_enabled=False, auto_patch=False, policy_mode=PolicyMode.observer
        ))
        action = policy_budget_pressure_reroute(ctx)
        assert not action.should_block


# ── Policy 2: Context bloat pruning ──────────────────────────────────────────

class TestContextBloatPruning:
    def test_no_prune_below_threshold(self) -> None:
        ctx = _ctx(in_tokens=50_000, context_window=200_000)  # 25%
        action = policy_context_bloat_pruning(ctx)
        assert not action.should_prune_context

    def test_prune_at_threshold(self) -> None:
        ctx = _ctx(in_tokens=160_000, context_window=200_000)  # 80%
        action = policy_context_bloat_pruning(ctx)
        assert action.should_prune_context
        assert action.prune_ratio > 0

    def test_no_prune_zero_context_window(self) -> None:
        ctx = _ctx(in_tokens=50_000, context_window=0)
        action = policy_context_bloat_pruning(ctx)
        assert not action.should_prune_context


# ── Policy 3: Low-value task downgrade ───────────────────────────────────────

class TestLowValueTaskDowngrade:
    def test_downgrade_low_value(self) -> None:
        ctx = _ctx(value_score=0.1, model="claude-sonnet-4-5", framework="anthropic")
        action = policy_low_value_task_downgrade(ctx)
        assert action.should_downgrade
        assert action.downgrade_to_model == "claude-haiku-3-5"

    def test_no_downgrade_high_value(self) -> None:
        ctx = _ctx(value_score=0.9, model="claude-sonnet-4-5")
        action = policy_low_value_task_downgrade(ctx)
        assert not action.should_downgrade

    def test_no_downgrade_quality_mode(self) -> None:
        s = Settings(auth_enabled=False, auto_patch=False, policy_mode=PolicyMode.quality)
        ctx = _ctx(value_score=0.1, settings=s)
        action = policy_low_value_task_downgrade(ctx)
        assert not action.should_downgrade

    def test_no_downgrade_already_cheapest(self) -> None:
        ctx = _ctx(value_score=0.1, model="claude-haiku-3-5", framework="anthropic")
        action = policy_low_value_task_downgrade(ctx)
        assert not action.should_downgrade


# ── Policy 4: Quality guard ───────────────────────────────────────────────────

class TestQualityGuard:
    def test_quality_guard_is_noop(self) -> None:
        ctx = _ctx()
        action = policy_quality_guard(ctx)
        assert not action.should_block
        assert not action.should_downgrade


# ── Policy 5: Tool call local routing ────────────────────────────────────────

class TestToolCallLocalRouting:
    def test_routes_in_aggressive_mode(self) -> None:
        s = Settings(auth_enabled=False, auto_patch=False, policy_mode=PolicyMode.aggressive)
        ctx = _ctx(
            value_score=0.3,
            framework="openai",
            model="gpt-4o",
            settings=s,
            metadata={"task_type": "tool"},
        )
        action = policy_tool_call_local_routing(ctx)
        assert action.should_downgrade
        assert action.downgrade_to_model == "gpt-4o-mini"

    def test_no_route_in_balanced_mode(self) -> None:
        ctx = _ctx(metadata={"task_type": "tool"})
        action = policy_tool_call_local_routing(ctx)
        assert not action.should_downgrade


# ── Policy 6: Cache injection ─────────────────────────────────────────────────

class TestCacheInjection:
    def test_marks_large_high_value_as_cache_eligible(self) -> None:
        ctx = _ctx(in_tokens=2000, value_score=0.8)
        action = policy_cache_injection(ctx)
        assert action.reason == "cache_eligible"

    def test_no_cache_small_input(self) -> None:
        ctx = _ctx(in_tokens=100, value_score=0.9)
        action = policy_cache_injection(ctx)
        assert action.reason != "cache_eligible"

    def test_disabled_via_settings(self) -> None:
        s = Settings(auth_enabled=False, auto_patch=False, enable_cache_injection=False)
        ctx = _ctx(in_tokens=5000, value_score=0.9, settings=s)
        action = policy_cache_injection(ctx)
        assert action.reason != "cache_eligible"


# ── Policy 7: Memory compression ─────────────────────────────────────────────

class TestMemoryCompression:
    def test_compresses_in_aggressive(self) -> None:
        s = Settings(auth_enabled=False, auto_patch=False, policy_mode=PolicyMode.aggressive)
        ctx = _ctx(in_tokens=60_000, settings=s)
        action = policy_memory_compression(ctx)
        assert action.should_prune_context

    def test_no_compression_balanced(self) -> None:
        ctx = _ctx(in_tokens=60_000)
        action = policy_memory_compression(ctx)
        assert not action.should_prune_context


# ── evaluate_all ─────────────────────────────────────────────────────────────

class TestEvaluateAll:
    def test_block_takes_precedence(self) -> None:
        ctx = _ctx(total_tokens_used=95_000, budget_tokens=100_000)
        action = evaluate_all(ctx)
        assert action.should_block

    def test_combined_no_block_normal_call(self) -> None:
        ctx = _ctx(total_tokens_used=1000, budget_tokens=100_000)
        action = evaluate_all(ctx)
        assert not action.should_block
