"""
TCG Live Demo — Token Causality Graph
======================================
Sends causal chains directly to the running dashboard via REST API.
All data appears live in the Graph tab.

HOW TO RUN:
  1. start.bat               (starts backend on :7788 + UI on :5173)
  2. python test_tcg_live.py
  3. Open http://localhost:5173  → Graph tab
"""

import time
import requests
import sys

DASHBOARD_URL = "http://localhost:7788"


def check_dashboard():
    try:
        r = requests.get(f"{DASHBOARD_URL}/health", timeout=3)
        return r.status_code == 200
    except Exception:
        return False


def emit(agent_id, in_tokens, out_tokens, caused_by=None,
         latency_ms=None, value_hint=0.8, task=""):
    """Emit a call to the running dashboard and return its call_id."""
    import random
    payload = {
        "agent_id":   agent_id,
        "in_tokens":  in_tokens,
        "out_tokens": out_tokens,
        "model":      "phi3:mini",
        "framework":  "tcg-demo",
        "latency_ms": latency_ms or random.uniform(80, 400),
        "value_hint": value_hint,
        "metadata":   {"task": task},
    }
    if caused_by:
        payload["caused_by"] = caused_by
    try:
        r = requests.post(f"{DASHBOARD_URL}/api/emit", json=payload, timeout=5)
        data = r.json()
        return data.get("call_id", "")
    except Exception as e:
        print(f"  ⚠  emit failed: {e}")
        return ""


def run_tcg_demo():
    print()
    print("  ┌────────────────────────────────────────────────────────┐")
    print("  │  Token Governor  ·  TCG Live Demo                      │")
    print("  │  3-agent causal chain  →  amplification alerts         │")
    print("  │  Open  http://localhost:5173  → Graph tab              │")
    print("  └────────────────────────────────────────────────────────┘")
    print()

    if not check_dashboard():
        print("  ❌  Dashboard not running. Run start.bat first.")
        sys.exit(1)
    print("  ✓  Dashboard is live on :7788")
    print()

    # ── Scenario 1: Normal chain (no alert expected) ──────────────────────────
    print("  Scenario 1: Normal chain (ratio < threshold, no alert)")
    print("  ────────────────────────────────────────────────────────")

    a_id = emit("planner", in_tokens=50, out_tokens=80, task="plan-task")
    print(f"  planner       in=50   out=80    id={a_id[:8]}...")
    time.sleep(0.5)

    b_id = emit("researcher", in_tokens=80, out_tokens=160,
                caused_by=a_id, task="research-task")
    print(f"  researcher    in=80   out=160   caused_by=planner   ratio=2.0x  (below threshold)")
    time.sleep(0.5)

    print("  → No alert expected\n")

    # ── Scenario 2: High amplification (alert fires) ──────────────────────────
    print("  Scenario 2: Amplification alert (researcher → summarizer)")
    print("  ───────────────────────────────────────────────────────────")

    c_id = emit("summarizer", in_tokens=160, out_tokens=1280,
                caused_by=b_id, task="summarize-task", value_hint=0.3)
    ratio = 1280 / 160
    print(f"  summarizer    in=160  out=1280  caused_by=researcher  ratio={ratio:.1f}x  ← HIGH!")
    time.sleep(0.5)
    print("  → AmplificationAlert should fire on Graph tab\n")

    # ── Scenario 3: Multi-hop cascade ─────────────────────────────────────────
    print("  Scenario 3: Multi-hop cascade  (query → retriever → ranker → generator)")
    print("  ─────────────────────────────────────────────────────────────────────────")

    q_id = emit("query-parser", in_tokens=30, out_tokens=45, task="parse-query")
    print(f"  query-parser  in=30   out=45")
    time.sleep(0.3)

    r_id = emit("retriever", in_tokens=45, out_tokens=200,
                caused_by=q_id, task="retrieve-docs")
    print(f"  retriever     in=45   out=200   caused_by=query-parser  ratio={200/45:.1f}x")
    time.sleep(0.3)

    k_id = emit("ranker", in_tokens=200, out_tokens=220,
                caused_by=r_id, task="rank-results")
    print(f"  ranker        in=200  out=220   caused_by=retriever     ratio={220/200:.1f}x")
    time.sleep(0.3)

    g_id = emit("generator", in_tokens=220, out_tokens=1500,
                caused_by=k_id, task="generate-response", value_hint=0.9)
    print(f"  generator     in=220  out=1500  caused_by=ranker        ratio={1500/220:.1f}x  ← HIGH!")
    time.sleep(0.3)

    print()
    print("  ✓  All calls sent to dashboard")
    print()

    # ── Verify: query backend for TCG state ──────────────────────────────────
    time.sleep(0.5)
    try:
        r = requests.get(f"{DASHBOARD_URL}/api/tcg/debug", timeout=5)
        dbg = r.json()
        print("  ── Backend TCG state ───────────────────────────────────")
        print(f"  Edges in TCG:       {dbg.get('edges_count', '?')}")
        print(f"  Causal calls:       {dbg.get('total_causal_calls', '?')}")
        print(f"  Root calls:         {dbg.get('total_root_calls', '?')}")
        print(f"  Pending alerts:     {dbg.get('pending_alerts', '?')}")
        print(f"  Call registry size: {dbg.get('call_registry_size', '?')}")
        for label, edge in dbg.get("edges", {}).items():
            print(f"  Edge {label}: ratio={edge['amplification_ratio']}x  calls={edge['call_count']}")
        print("  ────────────────────────────────────────────────────────")
        if dbg.get("edges_count", 0) > 0:
            print("  ✓  TCG has edges — open http://localhost:5173 → Graph tab")
        else:
            print("  ✗  TCG has 0 edges — caused_by chaining may not be working")
    except Exception as e:
        print(f"  Could not query debug endpoint: {e}")
    print()


if __name__ == "__main__":
    run_tcg_demo()
