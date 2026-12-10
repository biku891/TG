"""
Advanced Token Governor features:
  #1 — Zombie Loop Terminator
  #2 — Outcome Attribution Engine
  #3 — Pre-Run Cost Forecaster
  #4 — Shared Budget Ledger
  #5 — Intelligent Model Router
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import threading
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from token_governor.logging_config import get_logger
from token_governor.models import (
    BudgetPool,
    ForecastResult,
    ModelRecommendation,
    OutcomeRecord,
    ZombieAlert,
)

logger = get_logger("token_governor.advanced")


# ═══════════════════════════════════════════════════════════════════════════════
# Feature #4 — Shared Budget Ledger
# ═══════════════════════════════════════════════════════════════════════════════

class BudgetLedger:
    """
    Shared token budget across a team of agents.
    Any agent can check-in before an LLM call; the ledger deducts tokens
    after the call and enforces the ceiling across processes via /api/pool.
    """

    def __init__(self) -> None:
        self._pools: Dict[str, BudgetPool] = {}

    # ── CRUD ──────────────────────────────────────────────────────────────────

    def create_pool(
        self,
        pool_id: str,
        name: str,
        budget_tokens: int,
        throttle_at_pct: float = 80.0,
    ) -> BudgetPool:
        pool = BudgetPool(
            pool_id=pool_id,
            name=name,
            budget_tokens=budget_tokens,
            throttle_at_pct=throttle_at_pct,
        )
        self._pools[pool_id] = pool
        logger.info("pool_created", pool_id=pool_id, budget=budget_tokens)
        return pool

    def get_pool(self, pool_id: str) -> Optional[BudgetPool]:
        return self._pools.get(pool_id)

    def list_pools(self) -> List[BudgetPool]:
        return list(self._pools.values())

    def delete_pool(self, pool_id: str) -> bool:
        if pool_id in self._pools:
            del self._pools[pool_id]
            return True
        return False

    # ── Agent registration ────────────────────────────────────────────────────

    def register_agent(self, pool_id: str, agent_id: str) -> bool:
        pool = self._pools.get(pool_id)
        if not pool:
            return False
        if agent_id not in pool.agents:
            pool.agents.append(agent_id)
        return True

    # ── Token accounting ──────────────────────────────────────────────────────

    def check_pool(self, pool_id: str) -> Dict[str, Any]:
        """
        Returns the current status of a pool.
        Call this BEFORE an LLM call to decide whether to proceed.
        Returns: {ok, exhausted, throttling, used_pct, remaining_tokens}
        """
        pool = self._pools.get(pool_id)
        if not pool:
            return {"ok": False, "error": f"Pool '{pool_id}' not found"}
        remaining = max(0, pool.budget_tokens - pool.used_tokens)
        return {
            "ok": True,
            "pool_id": pool_id,
            "exhausted": pool.exhausted,
            "throttling": pool.throttling,
            "used_pct": pool.used_pct,
            "used_tokens": pool.used_tokens,
            "budget_tokens": pool.budget_tokens,
            "remaining_tokens": remaining,
            "agents": pool.agents,
        }

    def deduct(self, pool_id: str, tokens: int, agent_id: str = "") -> Dict[str, Any]:
        """
        Deduct tokens from a pool after an LLM call completes.
        Returns updated pool status.
        """
        pool = self._pools.get(pool_id)
        if not pool:
            return {"ok": False, "error": f"Pool '{pool_id}' not found"}
        pool.used_tokens += tokens
        status = self.check_pool(pool_id)
        if pool.exhausted:
            logger.warning("pool_exhausted", pool_id=pool_id, agent=agent_id,
                           used=pool.used_tokens, budget=pool.budget_tokens)
        elif pool.throttling:
            logger.info("pool_throttling", pool_id=pool_id, pct=f"{pool.used_pct:.1f}%")
        return status

    def reset_pool(self, pool_id: str) -> bool:
        pool = self._pools.get(pool_id)
        if pool:
            pool.used_tokens = 0
            logger.info("pool_reset", pool_id=pool_id)
            return True
        return False

    def all_pools_dict(self) -> List[Dict[str, Any]]:
        result = []
        for pool in self._pools.values():
            d = pool.model_dump()
            d["used_pct"] = pool.used_pct
            d["exhausted"] = pool.exhausted
            d["throttling"] = pool.throttling
            d["remaining_tokens"] = max(0, pool.budget_tokens - pool.used_tokens)
            result.append(d)
        return result


# ═══════════════════════════════════════════════════════════════════════════════
# Feature #1 — Zombie Loop Terminator
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class _AgentSession:
    agent_id: str
    session_id: str
    started_at: float = field(default_factory=time.time)
    total_calls: int = 0
    total_tokens: int = 0
    # Rolling window of output hashes — exact-duplicate detection
    output_hashes: deque = field(default_factory=lambda: deque(maxlen=20))
    unique_outputs: int = 0
    calls_since_last_unique: int = 0
    killed: bool = False
    # Semantic-similarity window: stores recent TF-IDF bag-of-words vectors
    # for paraphrase / semantic-zombie detection (no external API needed)
    semantic_vectors: deque = field(default_factory=lambda: deque(maxlen=10))
    semantic_similar_streak: int = 0  # consecutive calls above similarity threshold


# ── Semantic similarity (TF-IDF cosine, zero external deps) ──────────────────

def _tokenize(text: str) -> List[str]:
    """
    Lightweight tokenizer: lowercase, strip punctuation, split on whitespace.
    Returns a list of word tokens (≥ 3 chars to skip stopwords).
    """
    import re
    text = text.lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return [w for w in text.split() if len(w) >= 3]


def _tfidf_vector(tokens: List[str]) -> Dict[str, float]:
    """
    Compute a TF (term frequency) vector for a list of tokens.
    TF(t) = count(t) / total_tokens.
    Returns a dict {term: tf_weight}.
    """
    if not tokens:
        return {}
    total = len(tokens)
    counts: Dict[str, int] = {}
    for t in tokens:
        counts[t] = counts.get(t, 0) + 1
    return {t: c / total for t, c in counts.items()}


def _cosine_similarity(a: Dict[str, float], b: Dict[str, float]) -> float:
    """
    Cosine similarity between two TF vectors represented as sparse dicts.
    Returns 0.0 if either vector is empty.
    """
    if not a or not b:
        return 0.0
    dot = sum(a.get(t, 0.0) * v for t, v in b.items())
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _max_similarity_to_window(
    vec: Dict[str, float],
    window: "deque",
) -> float:
    """Return the maximum cosine similarity between vec and any vector in window."""
    if not window:
        return 0.0
    return max(_cosine_similarity(vec, prev) for prev in window)


def _is_structured_output(text: str) -> bool:
    """
    Return True if the output is primarily a structured / templated format
    that should be EXCLUDED from semantic-zombie detection.

    Rationale: agents that produce valid JSON, XML, or repeated-schema
    templated reports on every call are not zombies — they're doing their
    job.  High cosine similarity between two JSON responses is expected
    (both use the same field names as tokens) and must not trigger a kill.

    Detection heuristics (any one is sufficient):
      • JSON: starts with '{' or '[' after stripping whitespace
      • XML/HTML: contains a tag-like '<word>' anywhere in first 200 chars
      • High punctuation density: > 25% of chars are JSON/XML structure chars
        ({}[]<>:,") — catches minified JSON and deep XML
    """
    stripped = text.lstrip()
    if not stripped:
        return False

    # JSON object or array
    if stripped[0] in ('{', '['):
        return True

    # XML / HTML tag at start
    if stripped.startswith('<') and '>' in stripped[:100]:
        return True

    # Punctuation-density heuristic (catches minified JSON / XML in the middle)
    sample = text[:300]
    structure_chars = sum(1 for c in sample if c in '{}[]<>:,"\t')
    if len(sample) > 0 and structure_chars / len(sample) > 0.25:
        return True

    return False


class _ZombieStore:
    """
    SQLite-backed persistence for zombie fingerprint history.
    Survives across LangGraph graph.invoke() calls, process restarts,
    and any scenario where in-memory state is lost.

    Schema
    ------
    agent_sessions  — one row per agent_id (cross-invocation accumulator)
    agent_hashes    — output hashes seen per agent_id
    agent_tools     — recent tool-call patterns per agent_id
    zombie_alerts   — fired alerts

    Thread-safe: uses a per-instance lock + WAL mode.
    """

    _DEFAULT_PATH = os.path.join(
        os.environ.get("TOKEN_GOVERNOR_DATA_DIR", "/tmp"),
        "zombie_store.db",
    )

    def __init__(self, db_path: Optional[str] = None) -> None:
        self._path = db_path or self._DEFAULT_PATH
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS agent_sessions (
                agent_id              TEXT PRIMARY KEY,
                started_at            REAL NOT NULL,
                total_calls           INTEGER NOT NULL DEFAULT 0,
                total_tokens          INTEGER NOT NULL DEFAULT 0,
                unique_outputs        INTEGER NOT NULL DEFAULT 0,
                calls_since_last_unique INTEGER NOT NULL DEFAULT 0,
                killed                INTEGER NOT NULL DEFAULT 0,
                updated_at            REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS agent_hashes (
                agent_id  TEXT NOT NULL,
                out_hash  TEXT NOT NULL,
                seen_at   REAL NOT NULL,
                PRIMARY KEY (agent_id, out_hash)
            );

            CREATE TABLE IF NOT EXISTS agent_tools (
                agent_id    TEXT NOT NULL,
                pattern_key TEXT NOT NULL,
                seen_at     REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_agent_tools ON agent_tools (agent_id, seen_at);

            CREATE TABLE IF NOT EXISTS zombie_alerts (
                alert_id   TEXT PRIMARY KEY,
                agent_id   TEXT NOT NULL,
                payload    TEXT NOT NULL,
                fired_at   REAL NOT NULL
            );
        """)
        self._conn.commit()

    # ── session load / save ───────────────────────────────────────────────────

    def load_session(self, agent_id: str) -> Optional[_AgentSession]:
        """Load persisted session for agent_id. Returns None if first time."""
        with self._lock:
            row = self._conn.execute(
                "SELECT started_at, total_calls, total_tokens, unique_outputs, "
                "calls_since_last_unique, killed FROM agent_sessions WHERE agent_id=?",
                (agent_id,),
            ).fetchone()
            if row is None:
                return None

            # Reload the rolling output-hash window (last 20)
            hash_rows = self._conn.execute(
                "SELECT out_hash FROM agent_hashes WHERE agent_id=? ORDER BY seen_at DESC LIMIT 20",
                (agent_id,),
            ).fetchall()
            hashes: deque = deque((r[0] for r in reversed(hash_rows)), maxlen=20)

            sess = _AgentSession(agent_id=agent_id, session_id="persistent")
            sess.started_at = row[0]
            sess.total_calls = row[1]
            sess.total_tokens = row[2]
            sess.unique_outputs = row[3]
            sess.calls_since_last_unique = row[4]
            sess.killed = bool(row[5])
            sess.output_hashes = hashes
            return sess

    def save_session(self, sess: _AgentSession) -> None:
        with self._lock:
            now = time.time()
            self._conn.execute("""
                INSERT INTO agent_sessions
                    (agent_id, started_at, total_calls, total_tokens,
                     unique_outputs, calls_since_last_unique, killed, updated_at)
                VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(agent_id) DO UPDATE SET
                    total_calls=excluded.total_calls,
                    total_tokens=excluded.total_tokens,
                    unique_outputs=excluded.unique_outputs,
                    calls_since_last_unique=excluded.calls_since_last_unique,
                    killed=excluded.killed,
                    updated_at=excluded.updated_at
            """, (
                sess.agent_id, sess.started_at, sess.total_calls, sess.total_tokens,
                sess.unique_outputs, sess.calls_since_last_unique, int(sess.killed), now,
            ))
            self._conn.commit()

    def add_hash(self, agent_id: str, out_hash: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO agent_hashes (agent_id, out_hash, seen_at) VALUES (?,?,?)",
                (agent_id, out_hash, time.time()),
            )
            self._conn.commit()

    def get_recent_tools(self, agent_id: str, n: int = 10) -> deque:
        with self._lock:
            rows = self._conn.execute(
                "SELECT pattern_key FROM agent_tools WHERE agent_id=? ORDER BY seen_at DESC LIMIT ?",
                (agent_id, n),
            ).fetchall()
        return deque((r[0] for r in reversed(rows)), maxlen=10)

    def add_tool(self, agent_id: str, pattern_key: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO agent_tools (agent_id, pattern_key, seen_at) VALUES (?,?,?)",
                (agent_id, pattern_key, time.time()),
            )
            # Keep only last 10 per agent
            self._conn.execute("""
                DELETE FROM agent_tools WHERE agent_id=? AND rowid NOT IN (
                    SELECT rowid FROM agent_tools WHERE agent_id=? ORDER BY seen_at DESC LIMIT 10
                )
            """, (agent_id, agent_id))
            self._conn.commit()

    def save_alert(self, alert: "ZombieAlert") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO zombie_alerts (alert_id, agent_id, payload, fired_at) VALUES (?,?,?,?)",
                (alert.alert_id, alert.agent_id, alert.model_dump_json(), time.time()),
            )
            self._conn.commit()

    def reset_agent(self, agent_id: str) -> None:
        """Hard-reset all state for an agent (dashboard 'reset zombie' button)."""
        with self._lock:
            self._conn.execute("DELETE FROM agent_sessions WHERE agent_id=?", (agent_id,))
            self._conn.execute("DELETE FROM agent_hashes WHERE agent_id=?", (agent_id,))
            self._conn.execute("DELETE FROM agent_tools WHERE agent_id=?", (agent_id,))
            self._conn.commit()

    def close(self) -> None:
        self._conn.close()


class ZombieTerminator:
    """
    Detects and kills runaway agent loops.

    Algorithm:
      zombie_score = calls_since_last_unique_output / total_calls_in_session
      If zombie_score > threshold (default 0.7) for > patience_calls → KILL
      Also detects duplicate tool-call patterns (same input 3× = loop).

    LangGraph fix
    -------------
    LangGraph calls graph.invoke() fresh each time, creating a new Python
    process context — so in-memory session state is lost between invocations.
    Pass persist=True (default) to use the SQLite store at
    $TOKEN_GOVERNOR_DATA_DIR/zombie_store.db (falls back to /tmp/).
    With persistence, zombie scores accumulate correctly across *all* invocations
    for the same agent_id, even from different LangGraph runs.

    Usage::

        # LangGraph node wrapper
        governor = TokenGovernor()          # already has ZombieTerminator
        # or standalone:
        zt = ZombieTerminator(persist=True) # default

        alert = zt.observe(
            agent_id="planner",
            session_id="langgraph-run-1",   # can be same string every run
            in_tokens=120, out_tokens=80,
            output_text=llm_response,
        )
        if alert:
            raise RuntimeError(f"Zombie detected: {alert.postmortem}")
    """

    ZOMBIE_THRESHOLD = 0.70
    PATIENCE_CALLS = 5          # must stay above threshold for this many calls
    MIN_CALLS_TO_SCORE = 8      # don't fire before this many calls in session

    # Semantic-zombie thresholds (paraphrase detection via TF-IDF cosine similarity)
    # An output is "semantically duplicate" if cosine(output, any_recent) >= this.
    SEMANTIC_SIMILARITY_THRESHOLD = 0.85   # 85% word-overlap similarity = paraphrase
    SEMANTIC_ZOMBIE_STREAK = 4             # 4 consecutive semantically-similar outputs → kill

    def __init__(self, persist: bool = True, db_path: Optional[str] = None) -> None:
        self._sessions: Dict[str, _AgentSession] = {}  # in-memory cache
        self._alerts: deque = deque(maxlen=200)
        self._kill_callbacks: List[Callable[[ZombieAlert], None]] = []
        # tool-call pattern memory: agent_id → deque of (tool, input_hash)
        self._tool_patterns: Dict[str, deque] = defaultdict(lambda: deque(maxlen=10))
        # optional persistent store
        self._store: Optional[_ZombieStore] = None
        if persist:
            try:
                self._store = _ZombieStore(db_path)
                logger.info("zombie_store_opened", path=self._store._path)
            except Exception as exc:
                logger.warning("zombie_store_unavailable", error=str(exc),
                               detail="falling back to in-memory zombie detection")

    def on_kill(self, callback: Callable[[ZombieAlert], None]) -> None:
        """Register a callback fired when a zombie is killed."""
        self._kill_callbacks.append(callback)

    def get_or_create_session(self, agent_id: str, session_id: str) -> _AgentSession:
        """
        Return the session for this agent.

        With persistence: the session key is agent_id only (not session_id),
        so history accumulates across LangGraph invocations regardless of
        what session_id the caller passes.

        Without persistence: behaves exactly as before (key = agent_id:session_id).
        """
        if self._store:
            # Persistent mode: key by agent_id so history spans invocations
            key = agent_id
            if key not in self._sessions:
                stored = self._store.load_session(agent_id)
                if stored:
                    self._sessions[key] = stored
                    logger.info("zombie_session_restored",
                                agent=agent_id, calls=stored.total_calls)
                else:
                    self._sessions[key] = _AgentSession(
                        agent_id=agent_id, session_id="persistent"
                    )
            return self._sessions[key]
        else:
            # In-memory mode (original behaviour)
            key = f"{agent_id}:{session_id}"
            if key not in self._sessions:
                self._sessions[key] = _AgentSession(agent_id=agent_id, session_id=session_id)
            return self._sessions[key]

    def observe(
        self,
        agent_id: str,
        session_id: str,
        in_tokens: int,
        out_tokens: int,
        output_text: str = "",
        tool_name: str = "",
        tool_input_hash: str = "",
    ) -> Optional[ZombieAlert]:
        """
        Called after each LLM call. Returns a ZombieAlert if zombie detected,
        None otherwise.

        With persist=True (default): session state is loaded from SQLite at the
        start of each call and saved after — so this works correctly even when
        LangGraph creates a fresh Python context for every graph.invoke().
        """
        sess = self.get_or_create_session(agent_id, session_id)
        if sess.killed:
            return None

        sess.total_calls += 1
        sess.total_tokens += in_tokens + out_tokens

        # ── Exact-duplicate detection (MD5 hash) ─────────────────────────────
        out_hash = hashlib.md5(output_text[:500].encode()).hexdigest() if output_text else ""
        exact_duplicate = bool(out_hash and out_hash in sess.output_hashes)
        if out_hash and not exact_duplicate:
            sess.unique_outputs += 1
            sess.calls_since_last_unique = 0
            sess.output_hashes.append(out_hash)
            if self._store:
                self._store.add_hash(agent_id, out_hash)
        elif out_hash:
            sess.calls_since_last_unique += 1

        # ── Semantic-zombie detection (TF-IDF cosine similarity) ─────────────
        # Catches paraphrased loops: same meaning, different words.
        # Uses a lightweight bag-of-words TF vector — zero external deps,
        # no network calls, ~0.1 ms per check.
        #
        # Algorithm:
        #   1. Tokenise the output text into a TF vector.
        #   2. Compute cosine similarity to every vector in the rolling window.
        #   3. If max_similarity >= SEMANTIC_SIMILARITY_THRESHOLD, the output is
        #      semantically a repeat even if the hash is different.
        #   4. If SEMANTIC_ZOMBIE_STREAK consecutive calls are all semantic dupes → kill.
        #
        # NOTE: semantic detection fires on CONTENT similarity, not token count.
        # Structured outputs (JSON, XML, templated reports) are SKIPPED because
        # they legitimately produce similar-looking text every call — a healthy
        # search agent that returns JSON results on every step would otherwise
        # trigger a false positive after 4 calls.
        if output_text and len(output_text) >= 20 and not _is_structured_output(output_text):
            tokens = _tokenize(output_text[:1000])  # first 1000 chars → fast
            if tokens:
                vec = _tfidf_vector(tokens)
                max_sim = _max_similarity_to_window(vec, sess.semantic_vectors)
                is_semantic_dupe = max_sim >= self.SEMANTIC_SIMILARITY_THRESHOLD

                if is_semantic_dupe:
                    sess.semantic_similar_streak += 1
                    logger.debug(
                        "semantic_similar_output",
                        agent=agent_id,
                        similarity=f"{max_sim:.3f}",
                        streak=sess.semantic_similar_streak,
                    )
                else:
                    sess.semantic_similar_streak = 0
                    # Only add to window when NOT a semantic dupe, so the window
                    # stays diverse and captures the original unique-regime vectors.
                    sess.semantic_vectors.append(vec)

                if sess.semantic_similar_streak >= self.SEMANTIC_ZOMBIE_STREAK:
                    alert = self._kill(
                        sess,
                        zombie_score=0.90,
                        reason=(
                            f"Semantic zombie: {sess.semantic_similar_streak} consecutive "
                            f"outputs are paraphrases of earlier outputs "
                            f"(max cosine similarity {max_sim:.2f} ≥ {self.SEMANTIC_SIMILARITY_THRESHOLD})"
                        ),
                    )
                    if self._store:
                        self._store.save_session(sess)
                        self._store.save_alert(alert)
                    return alert
            elif not exact_duplicate:
                # Short/empty output — still add an empty vector placeholder
                # so the window length tracks calls correctly
                sess.semantic_vectors.append({})

        # Tool-call pattern check: same tool + same input hash 3× = loop
        if tool_name and tool_input_hash:
            pattern_key = f"{tool_name}:{tool_input_hash}"
            if self._store:
                # Load fresh from DB so pattern memory spans invocations
                self._tool_patterns[agent_id] = self._store.get_recent_tools(agent_id)
                self._store.add_tool(agent_id, pattern_key)
            self._tool_patterns[agent_id].append(pattern_key)
            recent = list(self._tool_patterns[agent_id])
            if len(recent) >= 3 and recent[-1] == recent[-2] == recent[-3]:
                alert = self._kill(sess, zombie_score=0.95,
                                   reason=f"Duplicate tool call pattern: {tool_name} called 3× with same input")
                if self._store:
                    self._store.save_session(sess)
                    self._store.save_alert(alert)
                return alert

        # Zombie score check
        if sess.total_calls < self.MIN_CALLS_TO_SCORE:
            if self._store:
                self._store.save_session(sess)
            return None

        ratio = sess.unique_outputs / sess.total_calls if sess.total_calls else 0.0
        zombie_score = 1.0 - ratio

        if zombie_score >= self.ZOMBIE_THRESHOLD and sess.calls_since_last_unique >= self.PATIENCE_CALLS:
            alert = self._kill(sess, zombie_score,
                               reason=f"No unique output for {sess.calls_since_last_unique} consecutive calls")
            if self._store:
                self._store.save_session(sess)
                self._store.save_alert(alert)
            return alert

        if self._store:
            self._store.save_session(sess)
        return None

    def _kill(self, sess: _AgentSession, zombie_score: float, reason: str) -> ZombieAlert:
        sess.killed = True
        ratio = sess.unique_outputs / sess.total_calls if sess.total_calls else 0.0
        postmortem = (
            f"Agent '{sess.agent_id}' session '{sess.session_id}' terminated.\n"
            f"Reason: {reason}\n"
            f"Runtime: {time.time() - sess.started_at:.1f}s | "
            f"Total calls: {sess.total_calls} | "
            f"Total tokens: {sess.total_tokens:,} | "
            f"Unique outputs: {sess.unique_outputs} ({ratio*100:.0f}%)\n"
            f"Zombie score: {zombie_score:.2f} (threshold: {self.ZOMBIE_THRESHOLD})"
        )
        alert = ZombieAlert(
            alert_id=str(uuid.uuid4()),
            agent_id=sess.agent_id,
            session_id=sess.session_id,
            zombie_score=zombie_score,
            total_tokens=sess.total_tokens,
            unique_output_ratio=ratio,
            loop_calls=sess.calls_since_last_unique,
            killed=True,
            postmortem=postmortem,
        )
        self._alerts.append(alert)
        logger.warning(
            "zombie_killed",
            agent=sess.agent_id,
            session=sess.session_id,
            zombie_score=f"{zombie_score:.2f}",
            total_tokens=sess.total_tokens,
        )
        for cb in self._kill_callbacks:
            try:
                cb(alert)
            except Exception:
                pass
        return alert

    def get_alerts(self) -> List[ZombieAlert]:
        return list(self._alerts)

    def reset_session(self, agent_id: str, session_id: str) -> None:
        # In-memory cache: clear both keying styles
        for key in [agent_id, f"{agent_id}:{session_id}"]:
            self._sessions.pop(key, None)
        self._tool_patterns.pop(agent_id, None)
        # Persistent store
        if self._store:
            self._store.reset_agent(agent_id)

    def session_status(self, agent_id: str, session_id: str) -> Dict[str, Any]:
        sess = self.get_or_create_session(agent_id, session_id)
        ratio = sess.unique_outputs / sess.total_calls if sess.total_calls else 0.0
        return {
            "agent_id": agent_id,
            "session_id": session_id,
            "total_calls": sess.total_calls,
            "total_tokens": sess.total_tokens,
            "unique_outputs": sess.unique_outputs,
            "calls_since_last_unique": sess.calls_since_last_unique,
            "zombie_score": round(1.0 - ratio, 3),
            "killed": sess.killed,
        }


# ═══════════════════════════════════════════════════════════════════════════════
# Feature #2 — Outcome Attribution Engine
# ═══════════════════════════════════════════════════════════════════════════════

class OutcomeAttributor:
    """
    Links business outcomes (tickets, PRs, support cases) to the token calls
    that produced them. Computes cost-per-outcome and ROI ratio.
    """

    def __init__(self) -> None:
        self._outcomes: Dict[str, OutcomeRecord] = {}
        # call_id → outcome_id mapping (reverse index)
        self._call_to_outcome: Dict[str, str] = {}

    def tag_call(self, call_id: str, outcome_id: str, agent_id: str = "",
                 cost_usd: float = 0.0, tokens: int = 0) -> OutcomeRecord:
        """Tag an LLM call as contributing to an outcome."""
        if outcome_id not in self._outcomes:
            self._outcomes[outcome_id] = OutcomeRecord(
                outcome_id=outcome_id,
                agent_id=agent_id,
            )
        rec = self._outcomes[outcome_id]
        if call_id not in rec.call_ids:
            rec.call_ids.append(call_id)
            rec.tokens_spent += tokens
            rec.cost_usd += cost_usd
            if agent_id and not rec.agent_id:
                rec.agent_id = agent_id
            # Recompute ROI
            if rec.cost_usd > 0:
                object.__setattr__(rec, "roi_ratio", round(rec.value_usd / rec.cost_usd, 2))
        self._call_to_outcome[call_id] = outcome_id
        return rec

    def resolve(
        self,
        outcome_id: str,
        value_usd: float = 0.0,
        description: str = "",
    ) -> Optional[OutcomeRecord]:
        """Mark an outcome as resolved with its business value."""
        rec = self._outcomes.get(outcome_id)
        if not rec:
            rec = OutcomeRecord(outcome_id=outcome_id)
            self._outcomes[outcome_id] = rec
        rec.resolved = True
        rec.value_usd = value_usd
        rec.resolved_at = time.time()
        if description:
            rec.description = description
        # Recompute ROI ratio now that value is set
        if rec.cost_usd > 0:
            object.__setattr__(rec, "roi_ratio", round(rec.value_usd / rec.cost_usd, 2))
        logger.info(
            "outcome_resolved",
            outcome_id=outcome_id,
            value_usd=value_usd,
            cost_usd=rec.cost_usd,
            roi=rec.roi_ratio,
        )
        return rec

    def get_outcome(self, outcome_id: str) -> Optional[OutcomeRecord]:
        return self._outcomes.get(outcome_id)

    def list_outcomes(self, resolved_only: bool = False) -> List[OutcomeRecord]:
        recs = list(self._outcomes.values())
        if resolved_only:
            recs = [r for r in recs if r.resolved]
        return sorted(recs, key=lambda r: r.created_at, reverse=True)

    def stats(self) -> Dict[str, Any]:
        all_recs = list(self._outcomes.values())
        resolved = [r for r in all_recs if r.resolved]
        total_cost = sum(r.cost_usd for r in all_recs)
        total_value = sum(r.value_usd for r in resolved)
        avg_roi = (
            sum(r.roi_ratio for r in resolved) / len(resolved) if resolved else 0.0
        )
        return {
            "total_outcomes": len(all_recs),
            "resolved_outcomes": len(resolved),
            "total_cost_usd": round(total_cost, 6),
            "total_value_usd": round(total_value, 2),
            "avg_roi_ratio": round(avg_roi, 2),
            "best_outcome": max(resolved, key=lambda r: r.roi_ratio, default=None),
        }

    def all_dict(self) -> List[Dict[str, Any]]:
        return [r.model_dump() for r in self.list_outcomes()]


# ═══════════════════════════════════════════════════════════════════════════════
# Feature #3 — Pre-Run Cost Forecaster
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class _RunSample:
    task_type: str
    agent_id: str
    prompt_length: int   # character count of prompt (proxy for in_tokens)
    actual_tokens: int
    actual_cost_usd: float
    timestamp: float = field(default_factory=time.time)


class CostForecaster:
    """
    Lightweight linear regression forecaster trained on your own run history.
    After MIN_SAMPLES runs, gov.forecast() predicts token count before a run starts.

    Model: predicted_tokens = intercept + β₁·prompt_length
    Stratified by task_type × agent_id (falls back to task_type, then global).
    """

    MIN_SAMPLES = 10            # minimum runs before forecasting
    MAX_SAMPLES = 500           # keep last N samples per stratum

    def __init__(self, pricing_fn: Optional[Callable[[int], float]] = None) -> None:
        self._samples: Dict[str, deque] = defaultdict(lambda: deque(maxlen=self.MAX_SAMPLES))
        self._pricing_fn = pricing_fn or (lambda tokens: tokens * 0.000003)  # ~$3/M tokens default

    def _stratum_key(self, task_type: str, agent_id: str) -> str:
        return f"{task_type}:{agent_id}"

    def record(
        self,
        task_type: str,
        agent_id: str,
        prompt_length: int,
        actual_tokens: int,
        actual_cost_usd: float,
    ) -> None:
        """Record a completed run for training."""
        sample = _RunSample(
            task_type=task_type,
            agent_id=agent_id,
            prompt_length=prompt_length,
            actual_tokens=actual_tokens,
            actual_cost_usd=actual_cost_usd,
        )
        # Store in both specific and general strata
        self._samples[self._stratum_key(task_type, agent_id)].append(sample)
        self._samples[f"{task_type}:*"].append(sample)
        self._samples["*:*"].append(sample)

    def _fit_linear(self, samples: List[_RunSample]) -> Tuple[float, float, float]:
        """
        Simple OLS: tokens = a + b * prompt_length
        Returns (a, b, r²).
        """
        n = len(samples)
        if n < 2:
            # Fallback: mean prediction, zero slope
            mean_tok = sum(s.actual_tokens for s in samples) / n if n else 1000
            return mean_tok, 0.0, 0.0

        xs = [s.prompt_length for s in samples]
        ys = [s.actual_tokens for s in samples]
        xm = sum(xs) / n
        ym = sum(ys) / n

        ss_xy = sum((x - xm) * (y - ym) for x, y in zip(xs, ys))
        ss_xx = sum((x - xm) ** 2 for x in xs)

        b = ss_xy / ss_xx if ss_xx != 0 else 0.0
        a = ym - b * xm

        # R²
        ss_res = sum((y - (a + b * x)) ** 2 for x, y in zip(xs, ys))
        ss_tot = sum((y - ym) ** 2 for y in ys)
        r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 0 else 0.0

        return a, b, max(0.0, r2)

    def forecast(
        self,
        task_type: str,
        agent_id: str = "*",
        prompt_length: int = 0,
        budget_tokens: Optional[int] = None,
        recommended_model: Optional[str] = None,
    ) -> ForecastResult:
        """
        Predict token count and cost for a run before it starts.
        Tries specific stratum first, falls back to task-level, then global.
        """
        for key in [
            self._stratum_key(task_type, agent_id),
            f"{task_type}:*",
            "*:*",
        ]:
            samples = list(self._samples.get(key, []))
            if len(samples) >= self.MIN_SAMPLES:
                break
        else:
            samples = []

        n = len(samples)
        if n < self.MIN_SAMPLES:
            # Not enough data yet
            return ForecastResult(
                task_type=task_type,
                agent_id=agent_id,
                predicted_tokens=0,
                predicted_cost_usd=0.0,
                confidence=0.0,
                training_samples=n,
                will_exceed_budget=False,
                recommended_model=recommended_model,
            )

        a, b, r2 = self._fit_linear(samples)
        predicted = max(0, int(a + b * prompt_length))
        cost = self._pricing_fn(predicted)
        will_exceed = budget_tokens is not None and predicted > budget_tokens

        return ForecastResult(
            task_type=task_type,
            agent_id=agent_id,
            predicted_tokens=predicted,
            predicted_cost_usd=round(cost, 6),
            confidence=round(r2, 3),
            training_samples=n,
            will_exceed_budget=will_exceed,
            recommended_model=recommended_model,
        )

    def sample_count(self, task_type: str = "*", agent_id: str = "*") -> int:
        key = self._stratum_key(task_type, agent_id) if agent_id != "*" else f"{task_type}:*"
        return len(self._samples.get(key, []))


# ═══════════════════════════════════════════════════════════════════════════════
# Feature #5 — Intelligent Model Router
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class _ModelStat:
    model: str
    task_type: str
    quality_scores: deque = field(default_factory=lambda: deque(maxlen=100))
    cost_per_call: deque = field(default_factory=lambda: deque(maxlen=100))
    call_count: int = 0

    @property
    def avg_quality(self) -> float:
        return sum(self.quality_scores) / len(self.quality_scores) if self.quality_scores else 0.0

    @property
    def avg_cost(self) -> float:
        return sum(self.cost_per_call) / len(self.cost_per_call) if self.cost_per_call else 0.0


class ModelRouter:
    """
    Tracks quality vs cost per model per task_type.
    Builds a Pareto frontier and recommends the cheapest model that
    achieves >= quality_threshold on your own historical data.
    """

    MIN_SAMPLES_PER_MODEL = 5
    DEFAULT_QUALITY_THRESHOLD = 0.75   # minimum acceptable avg value_hint

    def __init__(self) -> None:
        # (task_type, model) → _ModelStat
        self._stats: Dict[Tuple[str, str], _ModelStat] = {}

    def observe(
        self,
        task_type: str,
        model: str,
        value_hint: float,
        cost_usd: float,
    ) -> None:
        """Record the outcome of one LLM call."""
        key = (task_type, model)
        if key not in self._stats:
            self._stats[key] = _ModelStat(model=model, task_type=task_type)
        stat = self._stats[key]
        stat.quality_scores.append(value_hint)
        stat.cost_per_call.append(cost_usd)
        stat.call_count += 1

    def recommend(
        self,
        task_type: str,
        quality_threshold: float = DEFAULT_QUALITY_THRESHOLD,
    ) -> Optional[ModelRecommendation]:
        """
        Return the cheapest model that meets quality_threshold
        on this task_type, based on historical data.
        """
        candidates = [
            stat for (tt, _), stat in self._stats.items()
            if tt == task_type and stat.call_count >= self.MIN_SAMPLES_PER_MODEL
        ]

        if not candidates:
            return None

        # Filter by quality threshold
        qualified = [c for c in candidates if c.avg_quality >= quality_threshold]
        if not qualified:
            # Relax threshold — return best quality model
            qualified = sorted(candidates, key=lambda c: c.avg_quality, reverse=True)[:1]

        # Sort by cost (cheapest first = Pareto rank 1)
        qualified.sort(key=lambda c: c.avg_cost)

        best = qualified[0]
        reason_parts = [
            f"{best.avg_quality*100:.0f}% avg quality",
            f"${best.avg_cost*1000:.4f}/1K tokens",
            f"based on {best.call_count} calls",
        ]
        if len(qualified) > 1:
            second = qualified[1]
            savings_pct = (1 - best.avg_cost / second.avg_cost) * 100 if second.avg_cost else 0
            reason_parts.append(f"{savings_pct:.0f}% cheaper than next option ({second.model})")

        return ModelRecommendation(
            task_type=task_type,
            recommended_model=best.model,
            reason=" | ".join(reason_parts),
            avg_quality_score=round(best.avg_quality, 3),
            avg_cost_per_call=round(best.avg_cost, 6),
            sample_count=best.call_count,
            pareto_rank=1,
        )

    def all_recommendations(
        self,
        quality_threshold: float = DEFAULT_QUALITY_THRESHOLD,
    ) -> Dict[str, Any]:
        """Return recommendations for all known task_types."""
        task_types = set(tt for (tt, _) in self._stats)
        result = {}
        for tt in task_types:
            rec = self.recommend(tt, quality_threshold)
            if rec:
                result[tt] = rec.model_dump()
        return result

    def leaderboard(self, task_type: str) -> List[Dict[str, Any]]:
        """
        Full ranked list of models for a task_type,
        sorted by cost (cheapest first), annotated with quality.
        """
        candidates = [
            stat for (tt, _), stat in self._stats.items()
            if tt == task_type and stat.call_count >= self.MIN_SAMPLES_PER_MODEL
        ]
        candidates.sort(key=lambda c: c.avg_cost)
        return [
            {
                "rank": i + 1,
                "model": c.model,
                "avg_quality": round(c.avg_quality, 3),
                "avg_cost_per_call": round(c.avg_cost, 6),
                "call_count": c.call_count,
                "meets_threshold": c.avg_quality >= self.DEFAULT_QUALITY_THRESHOLD,
            }
            for i, c in enumerate(candidates)
        ]
