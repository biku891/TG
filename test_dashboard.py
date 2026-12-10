"""
Token Governor - Live Dashboard Test Script
============================================
Run this while the dashboard is open at http://localhost:7788

  python test_dashboard.py

Watch the Overview stats, Traces, Agents, and Drift detection
all light up with real data in real time.
"""
import time
import random
from token_governor import TokenGovernor

gov = TokenGovernor()

print()
print("  ┌─────────────────────────────────────┐")
print("  │   Token Governor - Live Dashboard   │")
print("  │   Test Script                       │")
print("  └─────────────────────────────────────┘")
print()
print("  Open  http://localhost:7788  and watch it update live!")
print()

agents     = ["research-agent", "summarizer-agent", "code-agent", "qa-agent", "planner-agent"]
models     = ["gpt-4o",         "gpt-4o-mini",       "claude-3-5-sonnet", "claude-haiku-3-5", "gemini-1.5-pro"]
frameworks = ["openai",         "openai",             "anthropic",         "anthropic",         "openai"]

def fire(agent, model, framework, in_tok, out_tok, latency, value=0.5):
    try:
        rec = gov.emit(
            in_tokens=in_tok,
            out_tokens=out_tok,
            model=model,
            framework=framework,
            agent_id=agent,
            latency_ms=latency,
            value_hint=value,
        )
        cost = getattr(rec, 'cost_usd', 0)
        roi  = getattr(rec, 'roi_score', 0)
        print(f"  [{agent:20s}] {model:22s}  {in_tok+out_tok:6d} tok  ${cost:.5f}  ROI:{roi:.2f}  {latency:.0f}ms")
    except Exception as e:
        print(f"  ERROR: {e}")

# ── Phase 1: Normal traffic ──────────────────────────────────────────
print("  Phase 1/3 — Normal traffic (30 calls)…\n")
for i in range(30):
    idx       = random.randint(0, len(models) - 1)
    agent     = random.choice(agents)
    fire(
        agent, models[idx], frameworks[idx],
        in_tok  = random.randint(200, 2000),
        out_tok = random.randint(50,  500),
        latency = random.uniform(300, 1800),
        value   = random.uniform(0.3, 0.9),
    )
    time.sleep(0.4)

# ── Phase 2: Token spike → triggers Drift detection ─────────────────
print()
print("  Phase 2/3 — Token SPIKE (triggers drift detection)…\n")
for i in range(10):
    fire(
        agent   = random.choice(agents),
        model   = "gpt-4o",
        framework = "openai",
        in_tok  = random.randint(8000, 15000),
        out_tok = random.randint(2000,  4000),
        latency = random.uniform(3000,  6000),
        value   = 0.1,                          # low value → bad ROI
    )
    time.sleep(0.5)

# ── Phase 3: Return to normal ────────────────────────────────────────
print()
print("  Phase 3/3 — Back to normal (10 calls)…\n")
for i in range(10):
    idx = random.randint(0, len(models) - 1)
    fire(
        agent   = random.choice(agents),
        model   = models[idx],
        framework = frameworks[idx],
        in_tok  = random.randint(200,  800),
        out_tok = random.randint(50,   200),
        latency = random.uniform(200,  600),
        value   = random.uniform(0.5, 0.95),
    )
    time.sleep(0.4)

# ── Final stats ──────────────────────────────────────────────────────
stats = gov.get_stats()
print()
print("  ═══════════════════════════════")
print("  Final Stats")
print("  ═══════════════════════════════")
print(f"  Total calls    : {stats['total_calls']}")
print(f"  Total tokens   : {stats['total_tokens']:,}")
print(f"  Total cost     : ${stats['total_cost_usd']:.4f}")
print(f"  Avg latency    : {stats['avg_latency_ms']:.0f} ms")
print(f"  Avg ROI score  : {stats['avg_roi_score']:.2f}")
print(f"  Drift active   : {stats['drift_active']}")
print(f"  Drift ratio    : {stats['drift_ratio']:.2f}")
print(f"  Best agent     : {stats.get('best_roi_agent', 'n/a')}")
print(f"  Worst agent    : {stats.get('worst_roi_agent', 'n/a')}")
print()
print("  Done!  Refresh the dashboard to see all features populated.")
print()
