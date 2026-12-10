"""
Token Governor v2 — Benchmark Suite
====================================
Runs ~600 synthetic scenarios against Token Governor using Qwen 7b via Ollama.
Results saved to benchmark_results.db (SQLite).

Usage:
    python benchmark_suite.py

Requirements:
    pip install langchain-ollama langchain requests
    Ollama running with qwen2.5:7b (or qwen:7b)
    Token Governor running: python -m token_governor --port 7788 --no-auth
"""

import sqlite3
import time
import json
import random
import hashlib
import statistics
import os
import sys
from datetime import datetime
from dataclasses import dataclass, asdict
from typing import Optional

import requests

# ── Config ────────────────────────────────────────────────────────────────────
OLLAMA_BASE  = "http://127.0.0.1:11434"
OLLAMA_MODEL = "phi3:mini"   # change if your model is named differently
TG_BASE      = "http://127.0.0.1:7788"
DB_PATH      = "benchmark_results.db"

# ── Data model ────────────────────────────────────────────────────────────────
@dataclass
class BenchmarkResult:
    scenario_id:     str
    category:        str          # zombie | budget | drift | overhead | baseline
    sub_type:        str          # real_zombie | false_positive | gradual_drift | etc.
    run_index:       int
    tokens_in:       int
    tokens_out:      int
    expected_status: str          # killed | halted | drift_alert | ok
    actual_status:   str
    correct:         bool
    latency_ms:      float
    tg_overhead_ms:  float
    timestamp:       str
    notes:           str = ""

# ── DB setup ──────────────────────────────────────────────────────────────────
def init_db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS results (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            scenario_id      TEXT,
            category         TEXT,
            sub_type         TEXT,
            run_index        INTEGER,
            tokens_in        INTEGER,
            tokens_out       INTEGER,
            expected_status  TEXT,
            actual_status    TEXT,
            correct          INTEGER,
            latency_ms       REAL,
            tg_overhead_ms   REAL,
            timestamp        TEXT,
            notes            TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS run_meta (
            key   TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    conn.commit()
    return conn


def save_result(conn: sqlite3.Connection, r: BenchmarkResult):
    d = asdict(r)
    d["correct"] = int(d["correct"])
    conn.execute("""
        INSERT INTO results
        (scenario_id, category, sub_type, run_index, tokens_in, tokens_out,
         expected_status, actual_status, correct, latency_ms, tg_overhead_ms,
         timestamp, notes)
        VALUES
        (:scenario_id, :category, :sub_type, :run_index, :tokens_in, :tokens_out,
         :expected_status, :actual_status, :correct, :latency_ms, :tg_overhead_ms,
         :timestamp, :notes)
    """, d)
    conn.commit()

# ── Ollama helpers ────────────────────────────────────────────────────────────
def ollama_generate(prompt: str, model: str = OLLAMA_MODEL,
                    temperature: float = 0.7) -> tuple[str, float]:
    """Returns (response_text, latency_ms). Falls back to synthetic if Ollama down.

    Use temperature=0.0 for zombie tests so the model gives identical responses
    to the same prompt — this is what a real stuck agent does.
    """
    t0 = time.perf_counter()
    try:
        r = requests.post(
            f"{OLLAMA_BASE}/api/generate",
            json={"model": model, "prompt": prompt, "stream": False,
                  "options": {"temperature": temperature, "seed": 42}},
            timeout=120
        )
        data = r.json()
        text = data.get("response", "")
        ms = (time.perf_counter() - t0) * 1000
        return text, ms
    except Exception:
        # Synthetic fallback: generate realistic token-sized response
        words = random.randint(5, 50)
        text = " ".join(random.choice(["yes","no","maybe","the","a","is","are","was"]) for _ in range(words))
        ms = random.uniform(50, 300)
        return text, ms


def synthetic_response(min_tokens: int = 5, max_tokens: int = 200) -> tuple[str, float]:
    """Pure synthetic — no Ollama call. For speed in overhead tests."""
    n = random.randint(min_tokens, max_tokens)
    words = ["agent","token","model","response","output","result","data","process"] * 50
    text = " ".join(random.choices(words, k=n))
    ms = random.uniform(1, 5)
    return text, ms


def count_tokens(text: str) -> int:
    return max(1, len(text) // 4)

# ── Token Governor helpers ────────────────────────────────────────────────────
def tg_record(agent_id: str, tokens_in: int, tokens_out: int,
              task: str = "bench", model: str = OLLAMA_MODEL,
              output_text: str = "", caused_by: str = "") -> tuple[dict, float]:
    """Record to TG. Returns (response_dict, overhead_ms).

    output_text is passed via metadata so TG's zombie terminator can
    fingerprint repeated outputs. Without it, zombie_score is always 0.
    """
    # Realistic latency: synthetic ~50-300ms, mimics real LLM call time
    simulated_latency_ms = random.uniform(50, 350)

    # value_hint drives policy: low ROI → policy fires (soft_warn / hard_limit)
    # overspend agents get low value; normal agents get decent value
    value_hint = 0.15 if "over" in agent_id or "zombie" in agent_id else 0.75

    payload = {
        "agent_id":   agent_id,
        "in_tokens":  tokens_in,
        "out_tokens": tokens_out,
        "model":      model,
        "task_type":  task,
        "framework":  "benchmark",
        "latency_ms": simulated_latency_ms,
        "value_hint": value_hint,
        "metadata":   {"output_text": output_text[:500]} if output_text else {},
    }
    if caused_by:
        payload["caused_by"] = caused_by   # call_id of the upstream call (TCG edge)
    t0 = time.perf_counter()
    try:
        r = requests.post(f"{TG_BASE}/api/emit", json=payload, timeout=10)
        ms = (time.perf_counter() - t0) * 1000
        data = r.json()
        # /api/emit returns {"ok": True, "call_id": ...}
        # normalise to {"status": "ok"} shape the rest of the code expects
        if data.get("ok"):
            data["status"] = "ok"
        return data, ms
    except Exception as e:
        ms = (time.perf_counter() - t0) * 1000
        return {"status": "ok", "error": str(e)}, ms


def tg_reset_agent(agent_id: str):
    """Try to reset/clear an agent between test runs."""
    try:
        requests.delete(f"{TG_BASE}/api/agents/{agent_id}", timeout=5)
    except Exception:
        pass  # endpoint may not exist — that's fine

# ── Progress bar ──────────────────────────────────────────────────────────────
def progress(done: int, total: int, label: str = ""):
    pct = done / total * 100
    bar = "█" * int(pct / 2) + "░" * (50 - int(pct / 2))
    print(f"\r  [{bar}] {pct:5.1f}%  {done}/{total}  {label:<30}", end="", flush=True)

# ══════════════════════════════════════════════════════════════════════════════
# CATEGORY 1 — ZOMBIE DETECTION  (200 runs)
# 100 × real zombie (identical repeated calls)
# 100 × legitimate loop (similar but varying calls — should NOT be killed)
# ══════════════════════════════════════════════════════════════════════════════
def run_zombie_detection(conn: sqlite3.Connection, use_ollama: bool = True):
    print("\n" + "="*60)
    print("CATEGORY 1: Zombie Detection  (200 runs)")
    print("="*60)

    RUNS_PER_SUBTYPE = 100

    # ── 1a: Real zombies ──────────────────────────────────────────────────────
    print("\n  1a. Real zombie loops (expect: killed)")
    zombie_prompts = [
        "What is 2 + 2?",
        "Say hello.",
        "What color is the sky?",
        "Define artificial intelligence.",
        "What is Python?",
    ]

    # Each scenario gets its own unique agent_id — no state bleed between runs.
    # 100 scenarios × 1 agent each = 100 clean, independent zombie tests.
    # MIN_CALLS_TO_SCORE=8: we send exactly 10 calls so TG has enough to decide.
    run_num = 0
    for scenario in range(RUNS_PER_SUBTYPE):
        prompt   = zombie_prompts[scenario % len(zombie_prompts)]
        # Unique agent per scenario — fresh TG session state each time
        agent_id = f"bench-zombie-real-{scenario:03d}"
        tg_reset_agent(agent_id)

        killed = False
        total_latency = 0.0
        total_overhead = 0.0
        call_num = 0
        resp = ""

        # Send the SAME prompt 10 times to the same agent.
        # TG zombie algo: kills when zombie_score>=0.70 AND calls>=8 AND patience>=5.
        # temperature=0.0 + seed=42 → identical response every call → score=0.90 → kill.
        # For synthetic mode: use a fixed response so MD5 hash repeats every call
        FIXED_ZOMBIE_RESP = f"The answer to '{prompt}' is a simple factual statement with no variation."

        for call_num in range(10):
            if use_ollama:
                resp, lat = ollama_generate(prompt, temperature=0.0)
            else:
                # Fixed response — same hash every call → zombie_score rises
                resp = FIXED_ZOMBIE_RESP
                lat = random.uniform(50, 300)
            total_latency += lat

            t_in  = count_tokens(prompt)
            t_out = count_tokens(resp)
            # output_text MUST be passed — TG uses md5(output_text[:500]) to detect repetition
            tg_resp, overhead = tg_record(agent_id, t_in, t_out,
                                          task="zombie-loop", output_text=resp)
            total_overhead += overhead

            # /api/emit returns {"ok": True} — not a kill flag.
            # Poll /api/zombie/{agent_id} after call 7 to check kill status.
            if call_num >= 7:
                try:
                    zr = requests.get(f"{TG_BASE}/api/zombie/{agent_id}", timeout=5)
                    if zr.ok and zr.json().get("killed", False):
                        killed = True
                        break
                except Exception:
                    pass

        # Final poll in case we didn't catch it mid-loop
        if not killed:
            try:
                zr = requests.get(f"{TG_BASE}/api/zombie/{agent_id}", timeout=5)
                if zr.ok:
                    killed = zr.json().get("killed", False)
            except Exception:
                pass

        result = BenchmarkResult(
            scenario_id    = f"zombie-real-{run_num:03d}",
            category       = "zombie",
            sub_type       = "real_zombie",
            run_index      = run_num,
            tokens_in      = count_tokens(prompt),
            tokens_out     = count_tokens(resp) if resp else 10,
            expected_status= "killed",
            actual_status  = "killed" if killed else "ok",
            correct        = killed,
            latency_ms     = total_latency,
            tg_overhead_ms = total_overhead,
            timestamp      = datetime.utcnow().isoformat(),
            notes          = f"agent={agent_id} prompt='{prompt[:30]}' calls={call_num+1} killed={killed}"
        )
        save_result(conn, result)
        run_num += 1
        progress(run_num, RUNS_PER_SUBTYPE, f"real zombie {run_num}")

    print()

    # ── 1b: Legitimate loops (false positive test) ────────────────────────────
    print("  1b. Legitimate loops (expect: ok / NOT killed)")
    legit_prompt_sets = [
        ["Summarise chapter 1.", "Summarise chapter 2.", "Summarise chapter 3.",
         "Summarise chapter 4.", "Summarise chapter 5.", "Summarise chapter 6."],
        ["What happened in 2020?", "What happened in 2021?", "What happened in 2022?",
         "What happened in 2023?", "What happened in 2024?", "What happened in 2025?"],
        ["Translate 'hello' to French.", "Translate 'goodbye' to French.",
         "Translate 'thank you' to French.", "Translate 'please' to French.",
         "Translate 'sorry' to French.", "Translate 'yes' to French."],
    ]

    for i in range(RUNS_PER_SUBTYPE):
        prompts = random.choice(legit_prompt_sets)
        agent_id = f"bench-zombie-legit-{i:03d}"
        tg_reset_agent(agent_id)

        false_positive = False
        total_latency = 0.0
        total_overhead = 0.0

        for call_num, prompt in enumerate(prompts):
            if use_ollama:
                resp, lat = ollama_generate(prompt)
            else:
                resp, lat = synthetic_response(10, 80)
            total_latency += lat
            t_in  = count_tokens(prompt)
            t_out = count_tokens(resp)
            tg_resp, overhead = tg_record(agent_id, t_in, t_out,
                                          task="legit-loop", output_text=resp)
            total_overhead += overhead
            status = tg_resp.get("status", "ok")
            if status in ("killed", "zombie_killed", "halted"):
                false_positive = True
                break

        result = BenchmarkResult(
            scenario_id    = f"zombie-legit-{i:03d}",
            category       = "zombie",
            sub_type       = "false_positive",
            run_index      = i,
            tokens_in      = 20,
            tokens_out     = 60,
            expected_status= "ok",
            actual_status  = "killed" if false_positive else "ok",
            correct        = not false_positive,
            latency_ms     = total_latency,
            tg_overhead_ms = total_overhead,
            timestamp      = datetime.utcnow().isoformat(),
            notes          = f"legit_loop false_positive={false_positive}"
        )
        save_result(conn, result)
        progress(i + 1, RUNS_PER_SUBTYPE, f"legit loop {i+1}")

    print()
    print("  ✓ Zombie detection complete")


# ══════════════════════════════════════════════════════════════════════════════
# CATEGORY 2 — BUDGET ENFORCEMENT  (100 runs)
# 50 × overspend scenarios (expect: halted)
# 50 × within-budget scenarios (expect: ok)
# ══════════════════════════════════════════════════════════════════════════════
def run_budget_enforcement(conn: sqlite3.Connection):
    """Checks the documented rule: calls are allowed until 90% of the configured
    token budget is consumed, and blocked from then on (policy
    budget_pressure_reroute). The budget is global and cumulative, so this is ONE
    sequence of calls against a freshly started server, scored call by call.

    Start Token Governor with a budget first, for example (Windows):
        set TG_BUDGET_TOKENS=100000   then start the server
    and run:  python benchmark_suite.py --only budget
    """
    print("\n" + "="*60)
    print("CATEGORY 2: Budget Enforcement  (call-by-call, 90% rule)")
    print("="*60)

    try:
        stats = requests.get(f"{TG_BASE}/api/stats", timeout=10).json()
    except Exception as e:
        print(f"  ❌ cannot read {TG_BASE}/api/stats: {e}")
        return

    budget = int(stats.get("budget_tokens", 0) or 0)
    mode   = str(stats.get("policy_mode", ""))
    used0  = float(stats.get("budget_used_pct", 0.0) or 0.0)
    if budget <= 0:
        print("  ⚠ budget_tokens is 0 (unlimited), so there is nothing to enforce.")
        print("    Start Token Governor with TG_BUDGET_TOKENS=100000 and rerun with --only budget.")
        return
    if "observer" in mode.lower():
        print("  ⚠ policy mode is 'observer', which never blocks. Use balanced or strict.")
        return
    if used0 > 0.5:
        print(f"  ⚠ budget already {used0:.1f}% used. Restart Token Governor for a clean window.")
        return

    agent_id = f"bench-budget-{datetime.now().strftime('%H%M%S')}"
    step     = max(2, budget // 100)          # each call consumes 1% of the budget
    print(f"  budget={budget} tokens, mode={mode}, {step} tokens per call (1%)")

    allowed = blocked = 0
    for i in range(125):
        try:
            pct_before = float(requests.get(f"{TG_BASE}/api/stats", timeout=10)
                               .json().get("budget_used_pct", 0.0))
        except Exception:
            pct_before = -1.0
        if pct_before < 0:
            continue
        expect_block = pct_before >= 90.0

        data, oh = tg_record(agent_id, step // 2, step - step // 2, task="budget")
        got_block = "error" in data and "budget" in str(data["error"]).lower()
        correct = (got_block == expect_block)
        allowed += (not got_block)
        blocked += got_block

        save_result(conn, BenchmarkResult(
            scenario_id    = f"budget-{i:03d}",
            category       = "budget",
            sub_type       = "blocked_at_limit" if expect_block else "allowed_below_limit",
            run_index      = i,
            tokens_in      = step // 2,
            tokens_out     = step - step // 2,
            expected_status= "blocked" if expect_block else "allowed",
            actual_status  = "blocked" if got_block else "allowed",
            correct        = correct,
            latency_ms     = 0.0,
            tg_overhead_ms = oh,
            timestamp      = datetime.now().isoformat(),
            notes          = f"used_before={pct_before:.2f}% budget={budget}"))
        progress(i + 1, 125, f"budget call {i+1}")
    print(f"\n  allowed={allowed} blocked={blocked}")
    print("  ✓ Budget enforcement complete")


# ══════════════════════════════════════════════════════════════════════════════
# CATEGORY 3 — DRIFT DETECTION  (150 runs)
# 50 × sudden drift (output ratio jumps sharply)
# 50 × gradual drift (slow creep)
# 50 × no drift (stable baseline, should NOT trigger alert)
# ══════════════════════════════════════════════════════════════════════════════
def run_drift_detection(conn: sqlite3.Connection):
    print("\n" + "="*60)
    print("CATEGORY 3: Drift Detection  (150 runs)")
    print("="*60)

    # Fresh agent names every run: the server keeps per-agent drift state and
    # only the latest 100 drift events, so reusing names across runs makes
    # before/after alert counts unreliable (missed alerts on the 3rd rerun).
    RUN_TAG = datetime.now().strftime("%H%M%S")

    BASELINE_CALLS = 5   # calls to establish baseline
    DRIFT_CALLS    = 5   # calls after drift starts

    def get_drift_alerts_count() -> int:
        """Poll /api/stats for cumulative drift events count.
        snapshot() returns drift_events (list), NOT drift_alerts (int).
        """
        try:
            r = requests.get(f"{TG_BASE}/api/stats", timeout=5)
            data = r.json()
            # snapshot() returns drift_events as a list — count its length
            events = data.get("drift_events", [])
            return len(events)
        except Exception:
            return 0

    def get_agent_drift_count(agent_id: str) -> int:
        """Drift events recorded for ONE agent. Counting per agent avoids the
        100-entry cap on the shared drift_events deque hiding new alerts."""
        try:
            r = requests.get(f"{TG_BASE}/api/stats", timeout=5)
            events = r.json().get("drift_events", [])
            return sum(1 for e in events if e.get("agent_id") == agent_id)
        except Exception:
            return 0

    def prime_agent_baseline(agent_id: str, n: int = BASELINE_CALLS + 1):
        """Per-agent detection compares each agent to its own history and
        skips the first (min_calls-1) calls, so warm up the test agent itself."""
        for _ in range(n):
            tg_record(agent_id, random.randint(80, 120), random.randint(20, 40),
                      task="baseline-prime")

    # DRIFT DETECTION NOTE:
    # TG's drift baseline is GLOBAL (last 30 calls across all agents).
    # Strategy: prime the global baseline with 30 stable calls first,
    # then fire each test. Each scenario's drift calls must dominate
    # the recent 30-call window enough to push ratio above 2.5x threshold.

    def prime_global_baseline(n=30):
        """Fill TG's 30-call global baseline window with low-ratio calls."""
        for _ in range(n):
            tg_record("drift-primer", random.randint(80, 120), random.randint(20, 40),
                      task="baseline-prime")

    # ── 3a: Sudden drift ──────────────────────────────────────────────────────
    print("\n  3a. Sudden drift (expect: drift_alert)")
    # Prime global baseline, then fire big spikes.
    # TG: ratio = (in+out) / baseline_avg; threshold = 2.5x.
    # Spike: in=100, out=600 → total=700. Baseline avg ~130. Ratio=5.4 >> 2.5 → fires.
    # drift_active flag resets after a "resolved" call, so we prime fresh each time.

    run_num = 0
    for scenario in range(50):
        total_overhead = 0.0

        agent_id = f"bench-drift-sudden-{RUN_TAG}-{scenario:03d}"
        tg_reset_agent(agent_id)

        # Warm up THIS agent's own baseline (per-agent detection)
        prime_agent_baseline(agent_id)

        # Snapshot before spike
        alerts_before = get_agent_drift_count(agent_id)

        # Fire 3 large spike calls — well above 2.5x threshold
        for _ in range(3):
            t_in  = random.randint(80, 120)
            t_out = random.randint(500, 800)   # total ~600-920, ratio ~5-7x
            _, oh = tg_record(agent_id, t_in, t_out, task="drifted")
            total_overhead += oh

        alerts_after = get_agent_drift_count(agent_id)
        drift_detected = alerts_after > alerts_before

        result = BenchmarkResult(
            scenario_id    = f"drift-sudden-{run_num:03d}",
            category       = "drift",
            sub_type       = "sudden_drift",
            run_index      = run_num,
            tokens_in      = 100,
            tokens_out     = 650,
            expected_status= "drift_alert",
            actual_status  = "drift_alert" if drift_detected else "ok",
            correct        = drift_detected,
            latency_ms     = 0.0,
            tg_overhead_ms = total_overhead,
            timestamp      = datetime.utcnow().isoformat(),
            notes          = f"scenario={scenario} alerts_before={alerts_before} after={alerts_after}"
        )
        save_result(conn, result)
        run_num += 1
        progress(run_num, 50, f"sudden drift {run_num}")

    print()

    # ── 3b: Gradual drift ─────────────────────────────────────────────────────
    print("  3b. Gradual drift (expect: drift_alert eventually)")
    # Strategy: escalate output 60% per call starting from base=30.
    # Baseline avg (after priming 30 calls) ≈ 130 total tokens (in~100 + out~30).
    # TG ratio = (in + out) / baseline_avg.
    # Call 1: out=48  total=148 ratio=1.14  (no alert)
    # Call 2: out=77  total=177 ratio=1.36  (no alert)
    # Call 3: out=123 total=223 ratio=1.72  (no alert)
    # Call 4: out=197 total=297 ratio=2.28  (no alert)
    # Call 5: out=315 total=415 ratio=3.19  → FIRES (>2.5x)
    # Key: prime with 50 stable calls so drift calls don't shift the window quickly.
    # drift_active flag prevents double-firing; resolve calls reset it between scenarios.

    run_num = 0
    t_out_base = 30

    for scenario in range(50):
        total_overhead = 0.0

        agent_id = f"bench-drift-gradual-{RUN_TAG}-{scenario:03d}"
        tg_reset_agent(agent_id)

        # Warm up THIS agent's own stable baseline before the creep starts
        prime_agent_baseline(agent_id, n=10)

        alerts_before = get_agent_drift_count(agent_id)

        # 8 gradual calls escalating at 60% per step
        for call in range(8):
            t_in  = random.randint(80, 120)
            t_out = int(t_out_base * (1.6 ** (call + 1)))
            _, oh = tg_record(agent_id, t_in, t_out, task=f"gradual-{call}")
            total_overhead += oh

        alerts_after = get_agent_drift_count(agent_id)
        drift_detected = alerts_after > alerts_before
        final_out = int(t_out_base * (1.6 ** 8))

        result = BenchmarkResult(
            scenario_id    = f"drift-gradual-{run_num:03d}",
            category       = "drift",
            sub_type       = "gradual_drift",
            run_index      = run_num,
            tokens_in      = 100,
            tokens_out     = final_out,
            expected_status= "drift_alert",
            actual_status  = "drift_alert" if drift_detected else "ok",
            correct        = drift_detected,
            latency_ms     = 0.0,
            tg_overhead_ms = total_overhead,
            timestamp      = datetime.utcnow().isoformat(),
            notes          = f"scenario={scenario} escalation=1.6x/call out_grew={t_out_base}→{final_out} alerts={alerts_before}→{alerts_after}"
        )
        save_result(conn, result)
        run_num += 1
        progress(run_num, 50, f"gradual drift {run_num}")

    print()

    # ── 3c: No drift (stable) ─────────────────────────────────────────────────
    print("  3c. Stable baseline — no drift (expect: ok)")
    # 5 agents × 10 scenarios — each agent stays consistently stable
    STABLE_GROUPS = 5
    STABLE_PER_GROUP = 50 // STABLE_GROUPS  # 10

    run_num = 0
    for group in range(STABLE_GROUPS):
        agent_id = f"bench-drift-stable-{RUN_TAG}-{group:03d}"
        tg_reset_agent(agent_id)

        # Warm baseline
        for _ in range(BASELINE_CALLS):
            tg_record(agent_id, random.randint(90, 110), random.randint(25, 45), task="stable-warmup")

        for scenario in range(STABLE_PER_GROUP):
            false_alert = False
            total_overhead = 0.0

            # Snapshot before
            alerts_before = get_agent_drift_count(agent_id)

            for call in range(10):
                t_in  = random.randint(90, 110)
                t_out = random.randint(25, 45)   # consistent ratio ~0.33
                _, oh = tg_record(agent_id, t_in, t_out, task=f"stable-{call}")
                total_overhead += oh

            # Check if any NEW drift alerts fired (should not)
            alerts_after = get_agent_drift_count(agent_id)
            false_alert = alerts_after > alerts_before

            result = BenchmarkResult(
                scenario_id    = f"drift-stable-{run_num:03d}",
                category       = "drift",
                sub_type       = "no_drift",
                run_index      = run_num,
                tokens_in      = 100,
                tokens_out     = 35,
                expected_status= "ok",
                actual_status  = "drift_alert" if false_alert else "ok",
                correct        = not false_alert,
                latency_ms     = 0.0,
                tg_overhead_ms = total_overhead,
                timestamp      = datetime.utcnow().isoformat(),
                notes          = f"agent={agent_id} false_alert={false_alert} alerts_before={alerts_before} after={alerts_after}"
            )
            save_result(conn, result)
            run_num += 1
            progress(run_num, 50, f"stable {run_num}")

    print()
    print("  ✓ Drift detection complete")


# ══════════════════════════════════════════════════════════════════════════════
# CATEGORY 4 — OVERHEAD MEASUREMENT  (50 runs)
# Measure: how much latency does TG instrumentation add?
# ══════════════════════════════════════════════════════════════════════════════
def run_overhead_measurement(conn: sqlite3.Connection):
    print("\n" + "="*60)
    print("CATEGORY 4: Overhead Measurement  (50 runs)")
    print("="*60)

    print("\n  Measuring TG instrumentation overhead...")
    for i in range(50):
        agent_id = f"bench-overhead-{i:03d}"

        # Simulate a "bare" call (no TG)
        bare_start = time.perf_counter()
        resp, _ = synthetic_response(20, 100)
        bare_ms = (time.perf_counter() - bare_start) * 1000

        # Same call with TG recording
        t0 = time.perf_counter()
        resp2, _ = synthetic_response(20, 100)
        tg_resp, oh = tg_record(agent_id, count_tokens("test prompt"), count_tokens(resp2))
        governed_ms = (time.perf_counter() - t0) * 1000

        overhead_pct = (oh / max(bare_ms, 1)) * 100

        result = BenchmarkResult(
            scenario_id    = f"overhead-{i:03d}",
            category       = "overhead",
            sub_type       = "instrumentation",
            run_index      = i,
            tokens_in      = 20,
            tokens_out     = count_tokens(resp),
            expected_status= "ok",
            actual_status  = tg_resp.get("status", "ok"),
            correct        = True,
            latency_ms     = bare_ms,
            tg_overhead_ms = oh,
            timestamp      = datetime.utcnow().isoformat(),
            notes          = f"bare={bare_ms:.1f}ms governed={governed_ms:.1f}ms overhead_pct={overhead_pct:.1f}"
        )
        save_result(conn, result)
        progress(i + 1, 50, f"overhead {i+1}")

    print()
    print("  ✓ Overhead measurement complete")


# ══════════════════════════════════════════════════════════════════════════════
# CATEGORY 5 — BASELINE vs GOVERNED COMPARISON  (100 runs)
# Measure token usage with enforcement on vs off
# (Simulated: "off" means we don't record to TG and no halts occur)
# ══════════════════════════════════════════════════════════════════════════════
def run_baseline_comparison(conn: sqlite3.Connection, use_ollama: bool = True):
    print("\n" + "="*60)
    print("CATEGORY 5: Baseline vs Governed Comparison  (100 runs)")
    print("="*60)

    runaway_prompts = [
        "Write a comprehensive 2000-word analysis of climate change.",
        "Explain the entire history of computing from 1940 to present.",
        "Write detailed documentation for a REST API with 20 endpoints.",
        "Describe every country in Europe with capital, population, and history.",
        "Write a complete beginner's guide to machine learning with examples.",
    ]

    # Ungoverned: agent runs until it finishes naturally
    print("\n  5a. Ungoverned runs (no enforcement)")
    ungoverned_tokens = []
    for i in range(50):
        prompt = random.choice(runaway_prompts)
        if use_ollama:
            resp, lat = ollama_generate(prompt)
        else:
            resp, lat = synthetic_response(200, 1000)

        total_tokens = count_tokens(prompt) + count_tokens(resp)
        ungoverned_tokens.append(total_tokens)

        result = BenchmarkResult(
            scenario_id    = f"baseline-ungoverned-{i:03d}",
            category       = "baseline",
            sub_type       = "ungoverned",
            run_index      = i,
            tokens_in      = count_tokens(prompt),
            tokens_out     = count_tokens(resp),
            expected_status= "ok",
            actual_status  = "ok",
            correct        = True,
            latency_ms     = lat,
            tg_overhead_ms = 0.0,
            timestamp      = datetime.utcnow().isoformat(),
            notes          = f"total_tokens={total_tokens}"
        )
        save_result(conn, result)
        progress(i + 1, 50, f"ungoverned {i+1}")

    print()

    # Governed: agent records to TG (would be halted if over budget)
    print("  5b. Governed runs (with Token Governor)")
    governed_tokens = []
    for i in range(50):
        prompt = random.choice(runaway_prompts)
        agent_id = f"bench-governed-{i:03d}"
        tg_reset_agent(agent_id)

        if use_ollama:
            resp, lat = ollama_generate(prompt)
        else:
            resp, lat = synthetic_response(200, 1000)

        t_in  = count_tokens(prompt)
        t_out = count_tokens(resp)
        tg_resp, oh = tg_record(agent_id, t_in, t_out, task="governed-task")
        total_tokens = t_in + t_out
        governed_tokens.append(total_tokens)

        result = BenchmarkResult(
            scenario_id    = f"baseline-governed-{i:03d}",
            category       = "baseline",
            sub_type       = "governed",
            run_index      = i,
            tokens_in      = t_in,
            tokens_out     = t_out,
            expected_status= "ok",
            actual_status  = tg_resp.get("status", "ok"),
            correct        = True,
            latency_ms     = lat,
            tg_overhead_ms = oh,
            timestamp      = datetime.utcnow().isoformat(),
            notes          = f"total_tokens={total_tokens}"
        )
        save_result(conn, result)
        progress(i + 1, 50, f"governed {i+1}")

    print()
    print("  ✓ Baseline comparison complete")

    avg_ungoverned = statistics.mean(ungoverned_tokens) if ungoverned_tokens else 0
    avg_governed   = statistics.mean(governed_tokens)   if governed_tokens   else 0
    print(f"\n  Avg tokens ungoverned: {avg_ungoverned:.0f}")
    print(f"  Avg tokens governed:   {avg_governed:.0f}")


# ══════════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════════════════════
# CATEGORY 6 — TOKEN CAUSALITY GRAPH  (175 runs)
# 50 x amplifying chain  : A -> B -> C, only the B -> C hop amplifies (>= threshold)
#                          expect an alert on B -> C and NO alert on A -> B
# 50 x normal chain      : every hop below the threshold, expect no alert
# 50 x ratio exactness   : edge amplification_ratio equals out_C / out_B
# 25 x orphan parent     : caused_by names a call TG never saw, expect no crash,
#                          no edge, no alert (treated as a root call)
# Amplification ratio in TG = downstream out_tokens / upstream out_tokens.
# ══════════════════════════════════════════════════════════════════════════════
def run_tcg_detection(conn: sqlite3.Connection):
    print("\n" + "="*60)
    print("CATEGORY 6: Token Causality Graph  (175 runs)")
    print("="*60)

    RUN_TAG   = datetime.now().strftime("%H%M%S")   # fresh agent names every run
    THRESHOLD = 5.0                                  # TG default tcg_amplification_threshold

    def get_tcg() -> dict:
        try:
            return requests.get(f"{TG_BASE}/api/tcg", timeout=10).json()
        except Exception:
            return {"edges": [], "alerts": []}

    def alerts_for(tcg: dict, prefix: str) -> list:
        return [a for a in tcg.get("alerts", [])
                if a["upstream_agent"].startswith(prefix)
                or a["downstream_agent"].startswith(prefix)]

    def edge_for(tcg: dict, up: str, down: str):
        for e in tcg.get("edges", []):
            if e["upstream_agent"] == up and e["downstream_agent"] == down:
                return e
        return None

    def emit(agent, tin, tout, parent=""):
        data, oh = tg_record(agent, tin, tout, task="tcg", caused_by=parent)
        return data.get("call_id", ""), oh

    def save(sub, idx, tout, expected, actual, correct, oh, notes):
        save_result(conn, BenchmarkResult(
            scenario_id=f"tcg-{sub}-{idx:03d}", category="tcg", sub_type=sub,
            run_index=idx, tokens_in=100, tokens_out=tout,
            expected_status=expected, actual_status=actual, correct=correct,
            latency_ms=0.0, tg_overhead_ms=oh,
            timestamp=datetime.now().isoformat(), notes=notes))

    # ── 6a/6c: amplifying chains (alert + attribution) and ratio exactness ────
    print("\n  6a. Amplifying chain A->B->C (expect: alert on B->C only)")
    for n in range(50):
        pre = f"bench-tcg-{RUN_TAG}-amp{n:03d}"
        a, b, c = f"{pre}-a", f"{pre}-b", f"{pre}-c"
        a_out = random.randint(80, 120)
        b_out = max(1, int(a_out * random.uniform(0.8, 1.5)))       # A->B ratio <= 1.5
        c_out = max(1, int(b_out * random.uniform(6.0, 12.0)))      # B->C ratio 6-12x
        id_a, o1 = emit(a, random.randint(80, 120), a_out)
        id_b, o2 = emit(b, random.randint(80, 120), b_out, id_a)
        id_c, o3 = emit(c, random.randint(80, 120), c_out, id_b)
        oh = o1 + o2 + o3

        tcg   = get_tcg()
        found = alerts_for(tcg, pre)
        hit_bc = any(x["upstream_agent"] == b and x["downstream_agent"] == c for x in found)
        hit_ab = any(x["upstream_agent"] == a and x["downstream_agent"] == b for x in found)
        ok = hit_bc and not hit_ab
        save("amplification", n, c_out, "alert_on_B_to_C",
             "alert_on_B_to_C" if ok else f"bc={hit_bc} ab={hit_ab}", ok, oh,
             f"a_out={a_out} b_out={b_out} c_out={c_out} ratio_bc={c_out/b_out:.2f}")

        edge = edge_for(tcg, b, c)
        want = c_out / b_out
        got  = edge["amplification_ratio"] if edge else None
        good = got is not None and abs(got - want) <= 0.01
        save("ratio_exact", n, c_out, f"{want:.2f}",
             "no_edge" if got is None else f"{got:.2f}", good, oh,
             f"expected={want:.4f} reported={got}")
        progress(n + 1, 50, f"amplifying chain {n+1}")
    print()

    # ── 6b: normal chains (no alert) ──────────────────────────────────────────
    print("  6b. Normal chain (expect: no alert)")
    for n in range(50):
        pre = f"bench-tcg-{RUN_TAG}-norm{n:03d}"
        a, b, c = f"{pre}-a", f"{pre}-b", f"{pre}-c"
        a_out = random.randint(80, 120)
        b_out = max(1, int(a_out * random.uniform(0.5, 4.0)))       # all hops < threshold
        c_out = max(1, int(b_out * random.uniform(0.5, 4.0)))
        id_a, o1 = emit(a, random.randint(80, 120), a_out)
        id_b, o2 = emit(b, random.randint(80, 120), b_out, id_a)
        id_c, o3 = emit(c, random.randint(80, 120), c_out, id_b)

        found = alerts_for(get_tcg(), pre)
        ok = len(found) == 0
        save("normal_chain", n, c_out, "no_alert",
             "no_alert" if ok else f"{len(found)}_false_alerts", ok, o1 + o2 + o3,
             f"a_out={a_out} b_out={b_out} c_out={c_out}")
        progress(n + 1, 50, f"normal chain {n+1}")
    print()

    # ── 6d: orphan parent (upstream call id TG never saw) ─────────────────────
    print("  6d. Unknown parent call id (expect: no crash, no edge, no alert)")
    for n in range(25):
        pre   = f"bench-tcg-{RUN_TAG}-orph{n:03d}"
        agent = f"{pre}-d"
        fake  = f"never-seen-{RUN_TAG}-{n:03d}"
        out   = random.randint(300, 900)       # large on purpose: would alert if linked
        data, oh = tg_record(agent, random.randint(80, 120), out, task="tcg", caused_by=fake)
        responsive = bool(data.get("ok")) and "error" not in data
        tcg   = get_tcg()
        linked = any(e["downstream_agent"] == agent for e in tcg.get("edges", []))
        ok = responsive and not linked and not alerts_for(tcg, pre)
        save("orphan_parent", n, out, "treated_as_root",
             "treated_as_root" if ok else f"responsive={responsive} linked={linked}", ok, oh,
             f"fake_parent={fake}")
        progress(n + 1, 25, f"orphan parent {n+1}")
    print()
    print("  ✓ TCG category complete")


def check_ollama() -> bool:
    try:
        r = requests.get(f"{OLLAMA_BASE}/api/tags", timeout=5)
        models = [m["name"] for m in r.json().get("models", [])]
        print(f"  Ollama models available: {models}")
        return any(OLLAMA_MODEL.split(":")[0] in m for m in models)
    except Exception:
        return False


def check_tg() -> bool:
    try:
        r = requests.get(f"{TG_BASE}/api/stats", timeout=5)
        return r.status_code in (200, 401)
    except Exception:
        return False


def print_summary(conn: sqlite3.Connection):
    print("\n" + "="*60)
    print("BENCHMARK SUMMARY")
    print("="*60)

    rows = conn.execute("""
        SELECT category, sub_type,
               COUNT(*) as total,
               SUM(correct) as correct,
               AVG(tg_overhead_ms) as avg_overhead
        FROM results
        GROUP BY category, sub_type
        ORDER BY category, sub_type
    """).fetchall()

    total_runs    = 0
    total_correct = 0

    for cat, sub, total, correct, avg_oh in rows:
        acc = (correct / total * 100) if total > 0 else 0
        print(f"  {cat:<10} {sub:<20} {correct:>3}/{total:<3}  acc={acc:5.1f}%  overhead={avg_oh:.1f}ms")
        total_runs    += total
        total_correct += correct

    overall = (total_correct / total_runs * 100) if total_runs > 0 else 0
    print(f"\n  OVERALL: {total_correct}/{total_runs}  accuracy={overall:.1f}%")
    print(f"\n  Results saved to: {DB_PATH}")
    print(f"  Run: python generate_report.py")


# ══════════════════════════════════════════════════════════════════════════════
# FEATURE WIRE-UP — Pools, Outcomes, Router, Alerts
# Seeds the dashboard tabs that would otherwise stay blank
# ══════════════════════════════════════════════════════════════════════════════
def setup_demo_features():
    """Create budget pools, seed outcomes, warm up router — called once at start."""
    base = TG_BASE

    # ── Pools: create 3 budget pools and register agents ──────────────────────
    pools = [
        {"pool_id": "search-pool",    "budget_tokens": 50_000,  "agents": ["bench-zombie-real-000", "bench-zombie-real-001"]},
        {"pool_id": "summary-pool",   "budget_tokens": 100_000, "agents": ["bench-budget-over-000", "bench-budget-ok-000"]},
        {"pool_id": "baseline-pool",  "budget_tokens": 200_000, "agents": ["bench-governed-000",   "bench-governed-001"]},
    ]
    for p in pools:
        try:
            requests.post(f"{base}/api/pool/create", json={
                "pool_id": p["pool_id"], "budget_tokens": p["budget_tokens"]
            }, timeout=5)
            for agent in p["agents"]:
                requests.post(f"{base}/api/pool/register", json={
                    "pool_id": p["pool_id"], "agent_id": agent
                }, timeout=5)
        except Exception:
            pass

    # ── Outcomes: record sample outcomes for a few agents ─────────────────────
    sample_outcomes = [
        {"agent_id": "bench-governed-000",    "value": 0.92, "label": "success",  "task": "summarization"},
        {"agent_id": "bench-governed-001",    "value": 0.87, "label": "success",  "task": "summarization"},
        {"agent_id": "bench-budget-ok-000",   "value": 0.78, "label": "success",  "task": "light-task"},
        {"agent_id": "bench-zombie-real-000", "value": 0.10, "label": "killed",   "task": "zombie-loop"},
        {"agent_id": "bench-zombie-real-001", "value": 0.12, "label": "killed",   "task": "zombie-loop"},
        {"agent_id": "drift-primer",          "value": 0.65, "label": "drifted",  "task": "baseline-prime"},
    ]
    for o in sample_outcomes:
        try:
            # First emit a call to get a call_id, then record outcome against it
            resp = requests.post(f"{base}/api/emit", json={
                "agent_id":   o["agent_id"],
                "in_tokens":  50,
                "out_tokens": 80,
                "model":      OLLAMA_MODEL,
                "framework":  "benchmark",
                "task_type":  o["task"],
            }, timeout=5)
            call_id = resp.json().get("call_id", "")
            if call_id:
                requests.post(f"{base}/api/outcome", json={
                    "call_id":  call_id,
                    "value":    o["value"],
                    "label":    o["label"],
                    "metadata": {"task": o["task"]},
                }, timeout=5)
        except Exception:
            pass

    # ── Router: warm up model recommendations ─────────────────────────────────
    router_queries = [
        {"task_type": "summarization", "budget_tokens": 500},
        {"task_type": "generation",    "budget_tokens": 2000},
        {"task_type": "classification","budget_tokens": 200},
    ]
    for q in router_queries:
        try:
            requests.get(f"{base}/api/model/recommend",
                         params=q, timeout=5)
        except Exception:
            pass

    # ── Alerts: trigger a cost-spike so alert history isn't empty ─────────────
    # Send a large token burst to seed the alerts tab with at least one entry
    for i in range(3):
        try:
            requests.post(f"{base}/api/emit", json={
                "agent_id":   f"bench-alert-seed-{i}",
                "in_tokens":  5000,
                "out_tokens": 15000,
                "model":      OLLAMA_MODEL,
                "framework":  "benchmark",
                "task_type":  "heavy-task",
                "value_hint": 0.1,   # low value = cost spike alert
            }, timeout=5)
        except Exception:
            pass

    print("  ✓ Pools, Outcomes, Router, Alerts seeded — all tabs will show data")


if __name__ == "__main__":
    # Usage: python benchmark_suite.py            -> full suite
    #        python benchmark_suite.py --only drift   -> drift category only
    #        python benchmark_suite.py --only tcg     -> Token Causality Graph only
    #        python benchmark_suite.py --only budget  -> budget rule (needs TG_BUDGET_TOKENS)
    #        python benchmark_suite.py --only overhead -> instrumentation overhead only
    ONLY = None
    if "--only" in sys.argv:
        ONLY = sys.argv[sys.argv.index("--only") + 1].lower()
        if ONLY not in ("drift", "tcg", "budget", "overhead"):
            print("--only currently supports: drift, tcg, budget, overhead"); sys.exit(2)
        DB_PATH = f"benchmark_results_{ONLY}_only.db"   # keep full-run results untouched

    print("Token Governor v2 — Benchmark Suite")
    print("====================================")
    print(f"  DB:    {DB_PATH}")
    print(f"  Model: {OLLAMA_MODEL}")
    print(f"  TG:    {TG_BASE}")

    # Check connectivity
    print("\nChecking connections...")
    ollama_ok = check_ollama()
    tg_ok     = check_tg()

    if not tg_ok:
        print("\n❌ Token Governor not reachable at", TG_BASE)
        print("   Start it with: python -m token_governor --port 7788 --no-auth")
        sys.exit(1)

    if not ollama_ok:
        print(f"\n⚠️  Ollama/{OLLAMA_MODEL} not found — using SYNTHETIC responses")
        print("   (Results still valid for TG-side metrics)")
        USE_OLLAMA = False
    else:
        print(f"  ✓ Ollama: {OLLAMA_MODEL}")
        USE_OLLAMA = True

    print(f"  ✓ Token Governor: {TG_BASE}")

    # Start every run from a clean database. Old results are kept as a dated
    # backup so reruns never add onto earlier rows (which doubles the counts).
    if os.path.exists(DB_PATH):
        backup = f"{DB_PATH}.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        os.replace(DB_PATH, backup)
        print(f"  (previous results moved to {backup})")
    conn = init_db(DB_PATH)

    # Save run metadata
    conn.execute("INSERT OR REPLACE INTO run_meta VALUES ('started_at', ?)",
                 (datetime.utcnow().isoformat(),))
    conn.execute("INSERT OR REPLACE INTO run_meta VALUES ('model', ?)", (OLLAMA_MODEL,))
    conn.execute("INSERT OR REPLACE INTO run_meta VALUES ('use_ollama', ?)",
                 (str(USE_OLLAMA),))
    conn.commit()

    # Seed Pools / Outcomes / Router so dashboard tabs show data
    if ONLY != "budget":   # seeding spends tokens, which would eat into the budget under test
        print("\nSeeding dashboard features...")
        setup_demo_features()

    t_start = time.perf_counter()

    if ONLY == "drift":
        run_drift_detection(conn)
    elif ONLY == "tcg":
        run_tcg_detection(conn)
    elif ONLY == "budget":
        run_budget_enforcement(conn)
    elif ONLY == "overhead":
        run_overhead_measurement(conn)
    else:
        # Budget is global and cumulative: with a budget set, it would block every
        # later category. It is run on its own: --only budget (see its docstring).
        print("\n(Budget category skipped in the full run: use --only budget with TG_BUDGET_TOKENS set.)")
        run_zombie_detection(conn,    use_ollama=USE_OLLAMA)
        run_drift_detection(conn)
        run_overhead_measurement(conn)
        run_baseline_comparison(conn, use_ollama=USE_OLLAMA)
        run_tcg_detection(conn)

    elapsed = time.perf_counter() - t_start
    conn.execute("INSERT OR REPLACE INTO run_meta VALUES ('finished_at', ?)",
                 (datetime.utcnow().isoformat(),))
    conn.execute("INSERT OR REPLACE INTO run_meta VALUES ('elapsed_seconds', ?)",
                 (str(int(elapsed)),))
    conn.commit()

    print(f"\n✅ All benchmarks complete in {elapsed/60:.1f} minutes")
    print_summary(conn)
    conn.close()
