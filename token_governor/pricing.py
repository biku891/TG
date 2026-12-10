"""
Model pricing table (USD per 1K tokens, as of Dec 2026).
Used to compute cost_usd for every call.

Sources: nhimg.org/llm-pricing-tracker + flaviocopes.com/tools/inference-cost/models/
Verified: 2026-12-01. All prices converted from per-million to per-1K (÷ 1000).
"""
from __future__ import annotations

from typing import Tuple

# (input_per_1k, output_per_1k)
_PRICES: dict[str, Tuple[float, float]] = {
    # ── Anthropic (Dec 2026) ──────────────────────────────────────────────────
    "claude-fable-5-2":        (0.008,    0.040),    # $8/$40 per 1M
    "claude-opus-5-5":         (0.004,    0.020),    # $4/$20 per 1M
    "claude-sonnet-5-5":       (0.002,    0.010),    # $2/$10 per 1M
    "claude-haiku-5-5":        (0.0001,   0.0005),   # $0.10/$0.50 per 1M
    # Legacy Anthropic (still in use)
    "claude-opus-4":           (0.015,    0.075),
    "claude-sonnet-4":         (0.003,    0.015),
    "claude-haiku-3-5":        (0.0008,   0.004),

    # ── OpenAI (Dec 2026) ─────────────────────────────────────────────────────
    "gpt-6-astra":             (0.010,    0.050),    # $10/$50 per 1M
    "gpt-6.1-sol":             (0.002,    0.010),    # $2/$10 per 1M
    "gpt-6.1-terra":           (0.001,    0.005),    # $1/$5 per 1M
    "gpt-6-luna":              (0.0001,   0.0005),   # $0.10/$0.50 per 1M
    # Legacy OpenAI (still widely used)
    "gpt-4o":                  (0.0025,   0.010),
    "gpt-4o-mini":             (0.00015,  0.0006),
    "o3":                      (0.010,    0.040),
    "o3-mini":                 (0.0011,   0.0044),

    # ── Google Gemini (Dec 2026) ──────────────────────────────────────────────
    # Note: gemini-4-argon price rises to $4/$20 from 2026-12-01
    "gemini-4-argon":          (0.004,    0.020),    # post-Dec-01 price
    "gemini-3.8-flash":        (0.00075,  0.00375),  # $0.75/$3.75 per 1M
    "gemini-3.5-flash-lite":   (0.0003,   0.0025),   # $0.30/$2.50 per 1M
    "gemini-3.1-flash-lite":   (0.00025,  0.0015),   # $0.25/$1.50 per 1M
    # Legacy Google
    "gemini-1.5-pro":          (0.00125,  0.005),
    "gemini-1.5-flash":        (0.000075, 0.0003),
    "gemini-2.0-flash":        (0.0001,   0.0004),

    # ── xAI Grok (Dec 2026) ───────────────────────────────────────────────────
    "grok-4.7":                (0.002,    0.006),    # $2/$6 per 1M

    # ── Mistral (Dec 2026) ────────────────────────────────────────────────────
    "mistral-large-4":         (0.0007,   0.0021),   # $0.70/$2.10 per 1M
    "mistral-small-2603":      (0.00015,  0.0006),   # $0.15/$0.60 per 1M
    # Legacy Mistral aliases
    "mistral-large-latest":    (0.0007,   0.0021),
    "mistral-small-latest":    (0.00015,  0.0006),

    # ── DeepSeek (Dec 2026, peak rates) ──────────────────────────────────────
    "deepseek-v4-pro":         (0.00132,  0.00396),  # $1.32/$3.96 per 1M peak
    "deepseek-flash":          (0.0003,   0.0012),   # $0.30/$1.20 per 1M peak

    # ── Alibaba Qwen (Dec 2026) ───────────────────────────────────────────────
    "qwen3.8-max":             (0.002,    0.006),    # $2/$6 per 1M
    "qwen3.7-plus":            (0.0004,   0.0016),   # $0.40/$1.60 per 1M
    "qwen3.8-flash":           (0.00015,  0.00047),  # $0.15/$0.47 per 1M

    # ── Meta Muse (Dec 2026) ──────────────────────────────────────────────────
    "muse-spark":              (0.00125,  0.00425),  # $1.25/$4.25 per 1M
    "muse-ember":              (0.0001,   0.0005),   # $0.10/$0.50 per 1M

    # ── Groq-hosted open-weight (still active) ────────────────────────────────
    "llama3-70b-8192":         (0.00059,  0.00079),
    "llama3-8b-8192":          (0.000059, 0.000079),
    "llama-3.3-70b":           (0.000293, 0.002253),

    # ── Cohere (legacy, still used) ───────────────────────────────────────────
    "command-r-plus":          (0.003,    0.015),
    "command-r":               (0.00015,  0.0006),
}

_FALLBACK: Tuple[float, float] = (0.001, 0.002)


def _find_prices(model_key: str) -> Tuple[float, float]:
    """
    Exact match first, then longest prefix match (longer key wins).
    This ensures gpt-4o-mini matches 'gpt-4o-mini' before 'gpt-4o'.
    """
    # 1. Exact match
    if model_key in _PRICES:
        return _PRICES[model_key]

    # 2. Longest-key-wins prefix match
    best_key = ""
    best_prices: Tuple[float, float] = _FALLBACK
    for key, prices in _PRICES.items():
        if model_key.startswith(key) and len(key) > len(best_key):
            best_key = key
            best_prices = prices

    return best_prices


def compute_cost(model: str, in_tokens: int, out_tokens: int) -> float:
    """Return USD cost for a call. Uses _FALLBACK for unknown models."""
    model_key = model.lower().strip()
    in_price, out_price = _find_prices(model_key)
    return (in_tokens / 1000.0) * in_price + (out_tokens / 1000.0) * out_price


def get_prices(model: str) -> Tuple[float, float]:
    """Return (input_per_1k, output_per_1k) for a model."""
    return _find_prices(model.lower().strip())
