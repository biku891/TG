"""
Shared pytest fixtures.
"""
from __future__ import annotations

import os

import pytest

# Force in-memory SQLite and disable auth for all tests
os.environ.setdefault("TG_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("TG_AUTH_ENABLED", "false")
os.environ.setdefault("TG_AUTO_PATCH", "false")
os.environ.setdefault("TG_LOG_LEVEL", "WARNING")
os.environ.setdefault("TG_LOG_JSON", "false")
os.environ.setdefault("TG_METRICS_ENABLED", "false")

from token_governor.config import Settings, reset_settings


@pytest.fixture(autouse=True)
def reset_settings_cache() -> None:
    """Reset settings singleton before each test."""
    reset_settings()
    yield
    reset_settings()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        database_url="sqlite+aiosqlite:///:memory:",
        auth_enabled=False,
        auto_patch=False,
        log_level="WARNING",  # type: ignore[arg-type]
        metrics_enabled=False,
    )


@pytest.fixture
def governor(settings: Settings) -> "TokenGovernor":  # type: ignore[name-defined]
    from token_governor.governor import TokenGovernor
    return TokenGovernor(settings=settings)
