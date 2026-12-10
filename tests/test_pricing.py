"""
Unit tests for the pricing module.
Prices verified against nhimg.org/llm-pricing-tracker, 2026-12-01.
"""
from __future__ import annotations

import pytest

from token_governor.pricing import compute_cost, get_prices


class TestComputeCost:
    # ── Legacy models (still in pricing table) ────────────────────────────────
    def test_gpt4o_mini_cost(self) -> None:
        cost = compute_cost("gpt-4o-mini", 1000, 1000)
        # 1k input @ $0.00015/1k + 1k output @ $0.0006/1k = $0.00075
        assert abs(cost - 0.00075) < 1e-6

    def test_mini_not_confused_with_base(self) -> None:
        cost_mini = compute_cost("gpt-4o-mini", 1000, 1000)
        cost_base = compute_cost("gpt-4o", 1000, 1000)
        assert cost_base > cost_mini

    def test_zero_tokens(self) -> None:
        cost = compute_cost("gpt-4o", 0, 0)
        assert cost == 0.0

    def test_anthropic_legacy_model(self) -> None:
        cost = compute_cost("claude-haiku-3-5", 10_000, 2_000)
        # 10 * 0.0008 + 2 * 0.004 = 0.008 + 0.008 = 0.016
        assert abs(cost - 0.016) < 1e-6

    # ── Current 2026 Anthropic models ─────────────────────────────────────────
    def test_claude_haiku_55(self) -> None:
        cost = compute_cost("claude-haiku-5-5", 1_000_000, 1_000_000)
        # $0.10 input + $0.50 output = $0.60 per 1M each
        assert abs(cost - 0.60) < 1e-4

    def test_claude_sonnet_55(self) -> None:
        cost = compute_cost("claude-sonnet-5-5", 1_000_000, 1_000_000)
        # $2 input + $10 output = $12 per 1M each
        assert abs(cost - 12.0) < 1e-4

    def test_claude_opus_55(self) -> None:
        cost = compute_cost("claude-opus-5-5", 1_000_000, 1_000_000)
        # $4 input + $20 output = $24 per 1M each
        assert abs(cost - 24.0) < 1e-4

    def test_claude_fable_52(self) -> None:
        cost = compute_cost("claude-fable-5-2", 1_000_000, 1_000_000)
        # $8 input + $40 output = $48 per 1M each
        assert abs(cost - 48.0) < 1e-4

    # ── Current 2026 OpenAI models ────────────────────────────────────────────
    def test_gpt6_luna_cheapest(self) -> None:
        cost_luna = compute_cost("gpt-6-luna", 1_000, 1_000)
        cost_astra = compute_cost("gpt-6-astra", 1_000, 1_000)
        assert cost_luna < cost_astra

    def test_gpt6_astra_expensive(self) -> None:
        cost = compute_cost("gpt-6-astra", 1_000_000, 1_000_000)
        # $10 input + $50 output = $60 per 1M each
        assert abs(cost - 60.0) < 1e-4

    # ── Current 2026 Google models ────────────────────────────────────────────
    def test_gemini_4_argon(self) -> None:
        cost = compute_cost("gemini-4-argon", 1_000_000, 1_000_000)
        # $4 input + $20 output = $24 per 1M (post Dec-01 price)
        assert abs(cost - 24.0) < 1e-4

    def test_gemini_38_flash(self) -> None:
        cost = compute_cost("gemini-3.8-flash", 1_000_000, 1_000_000)
        # $0.75 input + $3.75 output = $4.50 per 1M
        assert abs(cost - 4.50) < 1e-4

    # ── Fallback ──────────────────────────────────────────────────────────────
    def test_unknown_model_uses_fallback(self) -> None:
        cost = compute_cost("some-unknown-model-xyz", 1000, 1000)
        assert cost > 0

    # ── Provider ordering sanity: flagship > mid > cheap ─────────────────────
    def test_anthropic_tier_ordering(self) -> None:
        fable = compute_cost("claude-fable-5-2", 1000, 1000)
        opus = compute_cost("claude-opus-5-5", 1000, 1000)
        sonnet = compute_cost("claude-sonnet-5-5", 1000, 1000)
        haiku = compute_cost("claude-haiku-5-5", 1000, 1000)
        assert fable > opus > sonnet > haiku

    def test_openai_tier_ordering(self) -> None:
        astra = compute_cost("gpt-6-astra", 1000, 1000)
        sol = compute_cost("gpt-6.1-sol", 1000, 1000)
        terra = compute_cost("gpt-6.1-terra", 1000, 1000)
        luna = compute_cost("gpt-6-luna", 1000, 1000)
        assert astra > sol > terra > luna


class TestGetPrices:
    def test_known_model(self) -> None:
        in_p, out_p = get_prices("claude-sonnet-5-5")
        assert abs(in_p - 0.002) < 1e-6
        assert abs(out_p - 0.010) < 1e-6

    def test_unknown_model_fallback(self) -> None:
        in_p, out_p = get_prices("totally-unknown")
        assert in_p > 0
        assert out_p > 0

    def test_deepseek_pricing(self) -> None:
        in_p, out_p = get_prices("deepseek-v4-pro")
        assert in_p > 0 and out_p > 0

    def test_qwen_pricing(self) -> None:
        in_p, out_p = get_prices("qwen3.8-flash")
        assert in_p > 0 and out_p > 0
