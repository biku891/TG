"""
Integration tests for TokenGovernor.emit() and snapshot().
"""
from __future__ import annotations

import pytest

from token_governor.config import Settings
from token_governor.exceptions import BudgetExceededError
from token_governor.governor import TokenGovernor
from token_governor.models import CallRecord


def _gov(**overrides: object) -> TokenGovernor:
    settings = Settings(
        auth_enabled=False,
        auto_patch=False,
        log_level="WARNING",  # type: ignore[arg-type]
        metrics_enabled=False,
        **overrides,
    )
    return TokenGovernor(settings=settings)


class TestEmit:
    def test_basic_emit_returns_call_record(self) -> None:
        g = _gov()
        record = g.emit(
            in_tokens=500, out_tokens=100, model="gpt-4o", framework="openai"
        )
        assert isinstance(record, CallRecord)
        assert record.in_tokens == 500
        assert record.out_tokens == 100

    def test_emit_accumulates_totals(self) -> None:
        g = _gov()
        g.emit(in_tokens=100, out_tokens=50, model="gpt-4o", framework="openai")
        g.emit(in_tokens=200, out_tokens=100, model="gpt-4o", framework="openai")
        snap = g.snapshot()
        assert snap.total_calls == 2
        assert snap.total_tokens == 450

    def test_emit_computes_cost(self) -> None:
        g = _gov()
        record = g.emit(in_tokens=1000, out_tokens=0, model="gpt-4o-mini", framework="openai")
        # 1000 in_tokens at $0.00015/1k = $0.00015
        assert record.cost_usd > 0

    def test_emit_raises_on_budget_exceeded(self) -> None:
        g = _gov(budget_tokens=100)
        with pytest.raises(BudgetExceededError):
            # First call uses 110 tokens, budget is 100 → block
            g._state.budget_used = 95
            g.emit(in_tokens=100, out_tokens=50, model="gpt-4o", framework="openai")

    def test_emit_records_agent_id(self) -> None:
        g = _gov()
        g.emit(
            in_tokens=100, out_tokens=50, model="gpt-4o",
            framework="openai", agent_id="my-agent"
        )
        snap = g.snapshot()
        assert any(p.agent_id == "my-agent" for p in snap.agent_profiles)

    def test_emit_roi_score(self) -> None:
        g = _gov()
        record = g.emit(
            in_tokens=1000, out_tokens=0, model="gpt-4o",
            framework="openai", value_hint=0.8
        )
        assert record.roi_score > 0

    def test_emit_drift_ratio_stable(self) -> None:
        g = _gov()
        for _ in range(10):
            g.emit(in_tokens=1000, out_tokens=0, model="gpt-4o", framework="openai")
        snap = g.snapshot()
        # All calls same size → ratio should be near 1.0
        assert snap.drift_ratio < 2.0

    def test_emit_fingerprint_detected(self) -> None:
        g = _gov()
        g.emit(in_tokens=100, out_tokens=50, model="gpt-4o", framework="openai", task_type="retrieval")
        g.emit(in_tokens=100, out_tokens=50, model="gpt-4o", framework="openai", task_type="generation")
        snap = g.snapshot()
        # pattern is tracked in governor state; check a profile was created
        assert len(snap.agent_profiles) > 0

    def test_emit_per_model_breakdown(self) -> None:
        g = _gov()
        g.emit(in_tokens=100, out_tokens=0, model="gpt-4o", framework="openai")
        g.emit(in_tokens=200, out_tokens=0, model="gpt-4o-mini", framework="openai")
        snap = g.snapshot()
        assert "gpt-4o" in snap.tokens_by_model
        assert "gpt-4o-mini" in snap.tokens_by_model


class TestSnapshot:
    def test_snapshot_budget_pct(self) -> None:
        g = _gov(budget_tokens=10_000)
        g.emit(in_tokens=1000, out_tokens=0, model="gpt-4o", framework="openai")
        snap = g.snapshot()
        assert snap.budget_used_pct == pytest.approx(10.0, abs=0.1)

    def test_snapshot_unlimited_budget(self) -> None:
        g = _gov(budget_tokens=0)
        snap = g.snapshot()
        assert snap.budget_used_pct == 0.0

    def test_snapshot_patched_frameworks(self) -> None:
        g = _gov()
        g.emit(in_tokens=100, out_tokens=0, model="gpt-4o", framework="openai")
        g.emit(in_tokens=100, out_tokens=0, model="claude-sonnet-4-5", framework="anthropic")
        snap = g.snapshot()
        assert "openai" in snap.patched_frameworks
        assert "anthropic" in snap.patched_frameworks
