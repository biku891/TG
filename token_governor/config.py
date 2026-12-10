"""
Pydantic-settings based configuration with full validation.
All values readable from environment variables (TG_ prefix).
"""
from __future__ import annotations

import secrets
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class PolicyMode(str, Enum):
    aggressive = "aggressive"
    balanced = "balanced"
    quality = "quality"
    observer = "observer"


class LogLevel(str, Enum):
    debug = "DEBUG"
    info = "INFO"
    warning = "WARNING"
    error = "ERROR"
    critical = "CRITICAL"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TG_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Core ──────────────────────────────────────────────────────────────────
    auto_patch: bool = Field(True, description="Auto-patch LLM frameworks on import")
    policy_mode: PolicyMode = Field(PolicyMode.balanced, description="Governance policy mode")

    # ── Token budget (0 = unlimited) ─────────────────────────────────────────
    budget_tokens: int = Field(0, ge=0, description="Total token budget (0=unlimited)")
    budget_window_seconds: int = Field(
        3600, gt=0, description="Budget window in seconds"
    )

    # ── Cost limits (0 = unlimited) ───────────────────────────────────────────
    max_cost_per_call_usd: float = Field(0.0, ge=0.0)
    max_cost_total_usd: float = Field(0.0, ge=0.0)

    # ── Drift detection ───────────────────────────────────────────────────────
    drift_threshold: float = Field(
        2.5, gt=1.0, description="Token spike ratio to trigger drift alert"
    )
    drift_baseline_calls: int = Field(
        5, ge=3, description="Minimum calls to establish baseline"
    )

    # ── Persistence ───────────────────────────────────────────────────────────
    database_url: str = Field(
        "sqlite+aiosqlite:///./token_governor.db",
        description="SQLite (default) or PostgreSQL via asyncpg",
    )
    db_pool_size: int = Field(5, ge=1, le=100)
    db_echo: bool = Field(False, description="Echo SQL statements (dev only)")

    # ── Authentication ────────────────────────────────────────────────────────
    api_key: Optional[str] = Field(
        None,
        description=(
            "Dashboard API key. Auto-generated if not set. "
            "Retrieved via `token-governor api-key`."
        ),
    )
    auth_enabled: bool = Field(False, description="Enable API key authentication")
    auth_username: str = Field("admin", description="Dashboard login username")
    auth_password: str = Field("", description="Dashboard login password (empty = use API key only)")

    # ── Dashboard / SSE server ────────────────────────────────────────────────
    dashboard_host: str = Field("0.0.0.0")
    dashboard_port: int = Field(7788, ge=1024, le=65535)
    dashboard_enabled: bool = Field(True)
    sse_keepalive_seconds: int = Field(15, ge=5)

    # ── Prometheus metrics ────────────────────────────────────────────────────
    metrics_enabled: bool = Field(True)
    metrics_path: str = Field("/metrics")

    # ── OpenTelemetry ─────────────────────────────────────────────────────────
    otel_enabled: bool = Field(False)
    otel_endpoint: str = Field("http://localhost:4317")
    otel_service_name: str = Field("token-governor")

    # ── Logging ───────────────────────────────────────────────────────────────
    log_level: LogLevel = Field(LogLevel.info)
    log_file: Optional[Path] = Field(None, description="Log file path (None=stdout)")
    log_json: bool = Field(True, description="Emit JSON logs")

    # ── Model routing (cheapest fallbacks) ───────────────────────────────────
    downgrade_model_anthropic: str = Field("claude-haiku-3-5")
    downgrade_model_openai: str = Field("gpt-4o-mini")
    downgrade_model_google: str = Field("gemini-1.5-flash")
    downgrade_model_groq: str = Field("llama3-8b-8192")

    # ── Thresholds ────────────────────────────────────────────────────────────
    context_bloat_ratio: float = Field(
        0.75, gt=0.0, le=1.0, description="Input/context ratio for pruning"
    )
    value_score_low_threshold: float = Field(
        0.3, gt=0.0, lt=1.0, description="Value score below which task is downgraded"
    )
    roi_ewma_alpha: float = Field(0.2, gt=0.0, lt=1.0)

    # ── Feature flags ─────────────────────────────────────────────────────────
    enable_roi_scoring: bool = Field(True)
    enable_fingerprinting: bool = Field(True)
    enable_drift_detection: bool = Field(True)
    enable_bocpd: bool = Field(
        True,
        description=(
            "Use Bayesian Online Change Point Detection for drift in addition to "
            "the ratio test. Catches gradual creep the ratio test misses."
        ),
    )
    bocpd_hazard_lambda: float = Field(
        50.0, gt=1.0,
        description="Expected calls between change points (lower = more sensitive)",
    )
    bocpd_changepoint_threshold: float = Field(
        0.5, gt=0.0, lt=1.0,
        description="P(change_point) threshold to fire a drift alert",
    )
    enable_cache_injection: bool = Field(True)

    # Feature #6: Token Causality Graph
    enable_tcg: bool = Field(
        True,
        description="Track token amplification across agents via the Token Causality Graph.",
    )
    tcg_amplification_threshold: float = Field(
        5.0, gt=0.0,
        description=(
            "Downstream_tokens / upstream_out_tokens ratio above which a "
            "tcg_amplification_alert is logged."
        ),
    )

    @field_validator("api_key", mode="before")
    @classmethod
    def _coerce_empty_to_none(cls, v: object) -> object:
        if v == "":
            return None
        return v

    @model_validator(mode="after")
    def _generate_api_key(self) -> "Settings":
        if self.auth_enabled and self.api_key is None:
            object.__setattr__(self, "api_key", f"tg-{secrets.token_urlsafe(32)}")
        return self

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")

    @property
    def dashboard_url(self) -> str:
        return f"http://localhost:{self.dashboard_port}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings singleton. Call reset_settings() in tests."""
    return Settings()


def reset_settings() -> None:
    """Clear cached settings (useful in tests)."""
    get_settings.cache_clear()
