"""
Parallel Demo — Token Governor
===============================
Runs TWO agents simultaneously while the benchmark also runs:

  Agent A : phi3:mini Research Agent  (5 LLM calls, real latency)
  Agent B : phi3:mini Q&A Agent       (3 LLM calls, real latency)

Both emit to the live dashboard. You'll see:
  - Real latency (ms)  instead of 0ms
  - Policy column fills if budget is hit
  - Two separate agent rows in the Agents tab
  - Cost accumulating in real-time

HOW TO RUN:
  1. start.bat                      (dashboard on :7788)
  2. python parallel_demo.py        (in a second CMD window)
  3. Watch  http://localhost:7788

You can also run benchmark_suite.py at the same time in a third window.
"""

import time
import threading
import requests

OLLAMA_URL    = "http://localhost:11434/api/chat"
DASHBOARD_URL = "http://localhost:7788"
MODEL         = "phi3:mini"           # fast 3.8B model


# ── Shared helpers ─────────────────────────────────────────────────────────────

def check_services():
    errors = []
    try:
        requests.get("http://localhost:11434", timeout=3)
    except Exception:
        errors.append("❌  Ollama not running  →  start Ollama first")
    try:
        requests.get(f"{DASHBOARD_URL}/health", timeout=3)
    except Exception:
        errors.append("❌  Dashboard not running  →  run start.bat first")
    return errors


def emit(agent_id, in_tokens, out_tokens, latency_ms, task=""):
    payload = {
        "agent_id":   agent_id,
        "in_tokens":  in_tokens,
        "out_tokens": out_tokens,
        "model":      MODEL,
        "framework":  "ollama",
        "latency_ms": latency_ms,
        "value_hint": 0.8,
        "metadata":   {"task": task},
    }
    try:
        requests.post(f"{DASHBOARD_URL}/api/emit", json=payload, timeout=10)
    except Exception as e:
        print(f"  [{agent_id}] emit failed: {e}")


def llm_call(agent_id: str, messages: list, label: str) -> str:
    """Single Ollama call + emit to dashboard."""
    t0 = time.time()
    try:
        resp = requests.post(
            OLLAMA_URL,
            json={"model": MODEL, "messages": messages, "stream": False,
                  "options": {"temperature": 0.7, "num_predict": 150}},
            timeout=120,
        )
        resp.raise_for_status()
    except requests.exceptions.ConnectionError:
        print(f"  [{agent_id}] ❌  Cannot reach Ollama")
        return ""

    latency_ms = (time.time() - t0) * 1000
    data       = resp.json()
    in_tok     = data.get("prompt_eval_count", 0) or 50
    out_tok    = data.get("eval_count", 0) or 50
    reply      = data.get("message", {}).get("content", "").strip()

    emit(agent_id, in_tok, out_tok, latency_ms, task=label)
    print(f"  [{agent_id:<28}]  {label:<30}  in={in_tok:4d}  out={out_tok:4d}  {latency_ms:5.0f}ms")
    return reply


# ── Agent A : Research Agent (5 calls) ────────────────────────────────────────

def run_research_agent():
    aid = "phi3-research-agent"
    topic = "How AI agents reduce operational costs in enterprise software"
    sys = "You are a concise research assistant. Be factual. Use short sentences."

    print(f"\n  [A] Research Agent starting — topic: {topic[:50]}...\n")

    history = [{"role": "system", "content": sys}]

    def ask(user_msg, label):
        history.append({"role": "user", "content": user_msg})
        reply = llm_call(aid, history, label)
        history.append({"role": "assistant", "content": reply})
        return reply

    # Step 1 — Plan
    ask(f"Break '{topic}' into 3 specific sub-questions. Return only the 3 questions numbered.", "1·Plan")

    # Step 2 — Research (3 calls)
    ask("Answer sub-question 1 in 2-3 sentences.", "2·Research-Q1")
    ask("Answer sub-question 2 in 2-3 sentences.", "2·Research-Q2")
    ask("Answer sub-question 3 in 2-3 sentences.", "2·Research-Q3")

    # Step 3 — Synthesize
    final = ask(f"Write a 2-paragraph summary on '{topic}' based on the research above.", "3·Synthesize")

    print(f"\n  [A] ✓ Research agent done.\n")
    return final


# ── Agent B : Q&A Agent (3 calls) ─────────────────────────────────────────────

def run_qa_agent():
    aid = "phi3-qa-agent"
    sys = "You are a helpful assistant. Answer questions concisely in 2-3 sentences."

    print(f"\n  [B] Q&A Agent starting — 3 independent questions\n")

    questions = [
        ("What is a token budget in LLM systems?",           "Q1·TokenBudget"),
        ("What causes zombie loops in AI agent systems?",    "Q2·ZombieLoops"),
        ("How does semantic drift affect LLM output quality?", "Q3·SemanticDrift"),
    ]

    answers = []
    for question, label in questions:
        history = [
            {"role": "system",  "content": sys},
            {"role": "user",    "content": question},
        ]
        reply = llm_call(aid, history, label)
        answers.append(reply)
        time.sleep(0.5)   # slight stagger so traces interleave nicely

    print(f"\n  [B] ✓ Q&A agent done.\n")
    return answers


# ── Main ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print()
    print("  ┌─────────────────────────────────────────────────────────┐")
    print("  │  Token Governor  ·  Parallel Agent Demo                 │")
    print("  │  Two real phi3:mini agents running simultaneously       │")
    print("  │  Dashboard  →  http://localhost:7788                    │")
    print("  └─────────────────────────────────────────────────────────┘")

    errors = check_services()
    if errors:
        print()
        for e in errors:
            print(f"  {e}")
        raise SystemExit(1)

    print("\n  ✓  Ollama is running")
    print(f"  ✓  Dashboard is running at {DASHBOARD_URL}")
    print(f"  ✓  Model: {MODEL}")
    print()
    print("  Starting both agents in parallel threads...")
    print("  Watch the Traces tab at http://localhost:7788")
    print()
    print(f"  {'Agent':<30}  {'Task':<30}  {'in':>4}  {'out':>4}  latency")
    print("  " + "─" * 76)

    # Run both agents in parallel threads
    results = {}

    def thread_a():
        results["research"] = run_research_agent()

    def thread_b():
        results["qa"] = run_qa_agent()

    t_a = threading.Thread(target=thread_a)
    t_b = threading.Thread(target=thread_b)

    t_a.start()
    time.sleep(1.0)   # slight offset so agent B interleaves mid-way through A
    t_b.start()

    t_a.join()
    t_b.join()

    # ── Summary ────────────────────────────────────────────────────────────────
    print("\n" + "═" * 76)
    print("  PARALLEL DEMO COMPLETE")
    print("═" * 76)

    try:
        stats = requests.get(f"{DASHBOARD_URL}/api/stats", timeout=5).json()
        total_calls  = stats.get("total_calls", "?")
        total_tokens = stats.get("total_tokens", 0)
        total_cost   = stats.get("total_cost_usd", 0)
        avg_latency  = stats.get("avg_latency_ms", 0)

        print(f"""
  Dashboard Summary (all agents combined)
  ─────────────────────────────────────────
  Total calls   : {total_calls}
  Total tokens  : {total_tokens:,}
  Total cost    : ${total_cost:.5f}
  Avg latency   : {avg_latency:.0f} ms   ← real this time (not 0ms!)

  Agents tab    : shows phi3-research-agent + phi3-qa-agent separately
  Traces tab    : interleaved calls from both agents
  Drift tab     : check if semantic drift fired during research agent
""")
    except Exception:
        print("\n  (Could not fetch stats — check dashboard is still running)")

    print("═" * 76)
    print()
