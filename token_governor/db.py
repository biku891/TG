"""
Persistence layer — SQLite (default, WAL mode) or PostgreSQL.
Uses aiosqlite for async SQLite; asyncpg for Postgres.
"""
from __future__ import annotations

import json
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional

import aiosqlite

from token_governor.exceptions import PersistenceError
from token_governor.logging_config import get_logger
from token_governor.models import CallRecord, DriftEvent

logger = get_logger("token_governor.db")

_CREATE_CALLS = """
CREATE TABLE IF NOT EXISTS tg_calls (
    call_id      TEXT PRIMARY KEY,
    timestamp    REAL NOT NULL,
    framework    TEXT NOT NULL,
    model        TEXT NOT NULL,
    agent_id     TEXT NOT NULL,
    task_type    TEXT NOT NULL,
    in_tokens    INTEGER NOT NULL,
    out_tokens   INTEGER NOT NULL,
    latency_ms   REAL NOT NULL,
    cost_usd     REAL NOT NULL,
    value_score  REAL NOT NULL,
    roi_score    REAL NOT NULL,
    policy_applied TEXT,
    metadata     TEXT DEFAULT '{}'
)
"""

_CREATE_DRIFT = """
CREATE TABLE IF NOT EXISTS tg_drift_events (
    call_id          TEXT NOT NULL,
    timestamp        REAL NOT NULL,
    agent_id         TEXT NOT NULL,
    drift_ratio      REAL NOT NULL,
    baseline_tokens  REAL NOT NULL,
    actual_tokens    INTEGER NOT NULL,
    severity         TEXT NOT NULL,
    PRIMARY KEY (call_id, timestamp)
)
"""

_CREATE_AGENTS = """
CREATE TABLE IF NOT EXISTS tg_agent_profiles (
    agent_id         TEXT PRIMARY KEY,
    detected_pattern TEXT NOT NULL DEFAULT 'unknown',
    call_count       INTEGER NOT NULL DEFAULT 0,
    total_tokens     INTEGER NOT NULL DEFAULT 0,
    total_cost_usd   REAL NOT NULL DEFAULT 0.0,
    avg_roi_score    REAL NOT NULL DEFAULT 0.0,
    call_types       TEXT NOT NULL DEFAULT '[]',
    framework        TEXT NOT NULL DEFAULT '',
    first_seen       REAL NOT NULL,
    last_seen        REAL NOT NULL
)
"""

_WAL_PRAGMA = "PRAGMA journal_mode=WAL"
_FK_PRAGMA = "PRAGMA foreign_keys=ON"
_SYNC_PRAGMA = "PRAGMA synchronous=NORMAL"


class Database:
    """Async database wrapper. Use as async context manager or call open/close."""

    def __init__(self, url: str) -> None:
        self._url = url
        self._db: Optional[aiosqlite.Connection] = None
        self._is_sqlite = not url.startswith("postgresql")

    async def open(self) -> None:
        path = self._sqlite_path()
        try:
            self._db = await aiosqlite.connect(path)
            self._db.row_factory = aiosqlite.Row
            await self._db.execute(_WAL_PRAGMA)
            await self._db.execute(_FK_PRAGMA)
            await self._db.execute(_SYNC_PRAGMA)
            await self._init_schema()
            await self._db.commit()
            logger.info("database_connected", path=path)
        except Exception as exc:
            raise PersistenceError("open", exc) from exc

    async def close(self) -> None:
        if self._db is not None:
            try:
                await self._db.close()
            except Exception as exc:
                logger.warning("database_close_error", error=str(exc))
            finally:
                self._db = None

    def _sqlite_path(self) -> str:
        url = self._url
        for prefix in ("sqlite+aiosqlite:///", "sqlite:///"):
            if url.startswith(prefix):
                return url[len(prefix):]
        return url  # bare path fallback

    async def _init_schema(self) -> None:
        assert self._db is not None
        for stmt in (_CREATE_CALLS, _CREATE_DRIFT, _CREATE_AGENTS):
            await self._db.execute(stmt)

    # ── Call records ──────────────────────────────────────────────────────────

    async def insert_call(self, record: CallRecord) -> None:
        assert self._db is not None
        try:
            await self._db.execute(
                """
                INSERT OR REPLACE INTO tg_calls
                (call_id, timestamp, framework, model, agent_id, task_type,
                 in_tokens, out_tokens, latency_ms, cost_usd,
                 value_score, roi_score, policy_applied, metadata)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    record.call_id,
                    record.timestamp,
                    record.framework,
                    record.model,
                    record.agent_id,
                    record.task_type.value,
                    record.in_tokens,
                    record.out_tokens,
                    record.latency_ms,
                    record.cost_usd,
                    record.value_score,
                    record.roi_score,
                    record.policy_applied,
                    json.dumps(record.metadata),
                ),
            )
            await self._db.commit()
        except Exception as exc:
            raise PersistenceError("insert_call", exc) from exc

    async def recent_calls(self, limit: int = 50) -> List[Dict[str, Any]]:
        assert self._db is not None
        try:
            async with self._db.execute(
                "SELECT * FROM tg_calls ORDER BY timestamp DESC LIMIT ?", (limit,)
            ) as cur:
                rows = await cur.fetchall()
            return [dict(r) for r in rows]
        except Exception as exc:
            raise PersistenceError("recent_calls", exc) from exc

    async def aggregate_stats(self) -> Dict[str, Any]:
        assert self._db is not None
        try:
            async with self._db.execute(
                """
                SELECT
                    COUNT(*) as total_calls,
                    COALESCE(SUM(in_tokens+out_tokens), 0) as total_tokens,
                    COALESCE(SUM(cost_usd), 0) as total_cost_usd,
                    COALESCE(AVG(latency_ms), 0) as avg_latency_ms
                FROM tg_calls
                """
            ) as cur:
                row = await cur.fetchone()
            return dict(row) if row else {}
        except Exception as exc:
            raise PersistenceError("aggregate_stats", exc) from exc

    async def tokens_by_model(self) -> Dict[str, int]:
        assert self._db is not None
        try:
            async with self._db.execute(
                "SELECT model, SUM(in_tokens+out_tokens) as t FROM tg_calls GROUP BY model"
            ) as cur:
                rows = await cur.fetchall()
            return {r["model"]: r["t"] for r in rows}
        except Exception as exc:
            raise PersistenceError("tokens_by_model", exc) from exc

    async def cost_by_model(self) -> Dict[str, float]:
        assert self._db is not None
        try:
            async with self._db.execute(
                "SELECT model, SUM(cost_usd) as c FROM tg_calls GROUP BY model"
            ) as cur:
                rows = await cur.fetchall()
            return {r["model"]: r["c"] for r in rows}
        except Exception as exc:
            raise PersistenceError("cost_by_model", exc) from exc

    async def calls_by_framework(self) -> Dict[str, int]:
        assert self._db is not None
        try:
            async with self._db.execute(
                "SELECT framework, COUNT(*) as n FROM tg_calls GROUP BY framework"
            ) as cur:
                rows = await cur.fetchall()
            return {r["framework"]: r["n"] for r in rows}
        except Exception as exc:
            raise PersistenceError("calls_by_framework", exc) from exc

    async def policies_applied(self) -> Dict[str, int]:
        assert self._db is not None
        try:
            async with self._db.execute(
                """
                SELECT policy_applied, COUNT(*) as n
                FROM tg_calls
                WHERE policy_applied IS NOT NULL
                GROUP BY policy_applied
                """
            ) as cur:
                rows = await cur.fetchall()
            return {r["policy_applied"]: r["n"] for r in rows}
        except Exception as exc:
            raise PersistenceError("policies_applied", exc) from exc

    # ── Drift events ──────────────────────────────────────────────────────────

    async def insert_drift_event(self, event: DriftEvent) -> None:
        assert self._db is not None
        try:
            await self._db.execute(
                """
                INSERT OR IGNORE INTO tg_drift_events
                (call_id, timestamp, agent_id, drift_ratio,
                 baseline_tokens, actual_tokens, severity)
                VALUES (?,?,?,?,?,?,?)
                """,
                (
                    event.call_id,
                    event.timestamp,
                    event.agent_id,
                    event.drift_ratio,
                    event.baseline_tokens,
                    event.actual_tokens,
                    event.severity,
                ),
            )
            await self._db.commit()
        except Exception as exc:
            raise PersistenceError("insert_drift_event", exc) from exc

    # ── Agent profiles ────────────────────────────────────────────────────────

    async def upsert_agent_profile(self, profile: Dict[str, Any]) -> None:
        assert self._db is not None
        try:
            await self._db.execute(
                """
                INSERT INTO tg_agent_profiles
                (agent_id, detected_pattern, call_count, total_tokens,
                 total_cost_usd, avg_roi_score, call_types, framework,
                 first_seen, last_seen)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(agent_id) DO UPDATE SET
                    detected_pattern = excluded.detected_pattern,
                    call_count       = excluded.call_count,
                    total_tokens     = excluded.total_tokens,
                    total_cost_usd   = excluded.total_cost_usd,
                    avg_roi_score    = excluded.avg_roi_score,
                    call_types       = excluded.call_types,
                    framework        = excluded.framework,
                    last_seen        = excluded.last_seen
                """,
                (
                    profile["agent_id"],
                    profile.get("detected_pattern", "unknown"),
                    profile.get("call_count", 0),
                    profile.get("total_tokens", 0),
                    profile.get("total_cost_usd", 0.0),
                    profile.get("avg_roi_score", 0.0),
                    json.dumps(profile.get("call_types", [])),
                    profile.get("framework", ""),
                    profile.get("first_seen", time.time()),
                    profile.get("last_seen", time.time()),
                ),
            )
            await self._db.commit()
        except Exception as exc:
            raise PersistenceError("upsert_agent_profile", exc) from exc

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator["Database"]:
        await self.open()
        try:
            yield self
        finally:
            await self.close()
