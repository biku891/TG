"""
Qwen 2.5 7B Research Agent  +  Token Governor
===============================================
A real multi-turn agent that:
  - Breaks a research question into 5 steps
  - Calls Qwen 2.5 7B (via Ollama) for each step
  - POSTs every call to the running Token Governor dashboard
  - You see live traces, tokens, cost, ROI on the dashboard

SETUP (one-time):
  1. Install Ollama   →  https://ollama.com/download
  2. Pull the model   →  ollama pull phi3:mini
  3. Ollama auto-runs as background service after install

HOW TO RUN:
  1. start.bat                                   (opens dashboard at :7788)
  2. python qwen_research_agent.py               (in a second CMD window)
  3. Watch  http://localhost:7788  → Traces tab
"""

import time
import json
import requests

# ── Config ────────────────────────────────────────────────────────────────────
OLLAMA_URL    = "http://localhost:11434/api/chat"
DASHBOARD_URL = "http://localhost:7788"
MODEL         = "phi3:mini"
AGENT_ID      = "phi3-research-agent"
TEMPERATURE   = 0.7


# ── Helpers ───────────────────────────────────────────────────────────────────

def _check_ollama():
    try:
        r = requests.get("http://localhost:11434", timeout=3)
        return True
    except Exception:
        return False

def _check_dashboard():
    try:
        r = requests.get(f"{DASHBOARD_URL}/health", timeout=3)
        return r.status_code == 200
    except Exception:
        return False

def emit_to_dashboard(in_tokens, out_tokens, model, framework,
                      agent_id, latency_ms, value_hint=0.75, metadata=None):
    """POST a call record to the running Token Governor dashboard."""
    payload = {
        "in_tokens":  in_tokens,
        "out_tokens": out_tokens,
        "model":      model,
        "framework":  framework,
        "agent_id":   agent_id,
        "latency_ms": latency_ms,
        "value_hint": value_hint,
        "metadata":   metadata or {},
    }
    try:
        r = requests.post(f"{DASHBOARD_URL}/api/emit", json=payload, timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"  ⚠  dashboard emit failed: {e}")
        return {}

def call_qwen(messages: list, task_label: str = "") -> str:
    """Call Qwen 2.5 7B via Ollama and report the call to Token Governor."""
    payload = {
        "model":   MODEL,
        "messages": messages,
        "stream":  False,
        "options": {"temperature": TEMPERATURE},
    }

    t0 = time.time()
    try:
        resp = requests.post(OLLAMA_URL, json=payload, timeout=180)
        resp.raise_for_status()
    except requests.exceptions.ConnectionError:
        print("\n  ❌  Cannot reach Ollama at", OLLAMA_URL)
        print("     → Make sure Ollama is running (it auto-starts after install)")
        print("     → Or start it manually:  ollama serve")
        print("     → And the model is ready: ollama pull phi3:mini\n")
        raise SystemExit(1)

    latency_ms = (time.time() - t0) * 1000
    data       = resp.json()

    in_tokens  = data.get("prompt_eval_count", 0) or max(1, sum(len(str(m.get("content","")).split()) for m in messages))
    out_tokens = data.get("eval_count", 0)
    reply      = data["message"]["content"].strip()
    if not out_tokens:
        out_tokens = max(1, len(reply.split()))

    # ── Report to dashboard ───────────────────────────────────────────────────
    emit_to_dashboard(
        in_tokens  = in_tokens,
        out_tokens = out_tokens,
        model      = MODEL,
        framework  = "ollama",
        agent_id   = AGENT_ID,
        latency_ms = latency_ms,
        value_hint = 0.75,
        metadata   = {"task": task_label},
    )

    print(f"  ✓  [{task_label:32s}]  in={in_tokens:4d}  out={out_tokens:4d}  {latency_ms:.0f}ms")
    return reply


# ── The Agent ─────────────────────────────────────────────────────────────────

class ResearchAgent:
    """
    Multi-turn research agent — 5 steps:
      1. Plan      → break topic into 3 sub-questions
      2. Research  → answer each sub-question (3 calls)
      3. Synthesize → write a draft report
      4. Critique  → self-review for gaps
      5. Refine    → polish final version
    """

    SYSTEM = (
        "You are a sharp, concise research assistant. "
        "Be factual. Skip filler. Use numbered points when listing."
    )

    def __init__(self, topic: str):
        self.topic   = topic
        self.history = [{"role": "system", "content": self.SYSTEM}]

    def _ask(self, user_msg: str, label: str) -> str:
        self.history.append({"role": "user", "content": user_msg})
        reply = call_qwen(self.history, task_label=label)
        self.history.append({"role": "assistant", "content": reply})
        return reply

    def plan(self) -> list:
        raw = self._ask(
            f"Research topic: '{self.topic}'\n"
            "Break this into exactly 3 specific research sub-questions. "
            "Return ONLY the 3 questions, numbered 1. 2. 3. — nothing else.",
            label="1 · Plan sub-questions",
        )
        questions = []
        for line in raw.strip().splitlines():
            line = line.strip()
            if line and line[0].isdigit():
                q = line.split(".", 1)[-1].strip()
                if q:
                    questions.append(q)
        return questions[:3]

    def research(self, questions: list) -> list:
        answers = []
        for i, q in enumerate(questions, 1):
            ans = self._ask(
                f"Answer this in 3–5 concise sentences:\n{q}",
                label=f"2.{i} · Research Q{i}",
            )
            answers.append(ans)
        return answers

    def synthesize(self, questions: list, answers: list) -> str:
        qa_block = "\n\n".join(
            f"Q{i}: {q}\nA: {a}"
            for i, (q, a) in enumerate(zip(questions, answers), 1)
        )
        return self._ask(
            f"Based on these research findings:\n\n{qa_block}\n\n"
            f"Write a 3-paragraph report on '{self.topic}'. "
            "Cover: key facts, current relevance, practical implications.",
            label="3 · Synthesize report",
        )

    def critique(self, report: str) -> str:
        return self._ask(
            f"Review this report:\n\n{report}\n\n"
            "List 2–3 specific weaknesses or missing angles. Be direct and brief.",
            label="4 · Self-critique",
        )

    def refine(self, report: str, critique: str) -> str:
        return self._ask(
            f"Draft report:\n\n{report}\n\nCritique:\n\n{critique}\n\n"
            "Rewrite the report addressing the critique. 3 clear paragraphs. No fluff.",
            label="5 · Refine & finalize",
        )

    def run(self) -> str:
        print(f"\n  Topic : {self.topic}\n")
        print(f"  {'Task':34s}  {'in':>4}  {'out':>4}  latency")
        print("  " + "─" * 62)

        questions = self.plan()
        if not questions:
            print("  ⚠  Could not parse sub-questions from model output.")
            return ""

        print(f"\n  Sub-questions:")
        for i, q in enumerate(questions, 1):
            print(f"    {i}. {q}")
        print()

        answers  = self.research(questions)
        report   = self.synthesize(questions, answers)
        critique = self.critique(report)
        final    = self.refine(report, critique)
        return final


# ── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print()
    print("  ┌────────────────────────────────────────────────────┐")
    print("  │  Qwen 2.5 7B  ·  Research Agent                   │")
    print("  │  Dashboard  →  http://localhost:7788               │")
    print("  └────────────────────────────────────────────────────┘")

    # ── Pre-flight checks ─────────────────────────────────────────────────────
    print()
    if not _check_ollama():
        print("  ❌  Ollama is not running.")
        print("     Install from https://ollama.com/download")
        print("     Then run:  ollama pull qwen2.5:7b")
        raise SystemExit(1)
    print("  ✓  Ollama is running")

    if not _check_dashboard():
        print("  ❌  Token Governor dashboard is not running.")
        print("     Start it first:  start.bat")
        raise SystemExit(1)
    print("  ✓  Dashboard is running at", DASHBOARD_URL)
    print()

    # ── Change this topic to anything you want ────────────────────────────────
    TOPIC = "How local LLMs like Qwen 2.5 compare to GPT-4o for enterprise use"

    agent        = ResearchAgent(topic=TOPIC)
    final_report = agent.run()

    # ── Print final report ────────────────────────────────────────────────────
    print("\n" + "═" * 64)
    print("  FINAL REPORT")
    print("═" * 64)
    print(final_report)
    print("═" * 64)

    # ── Pull summary from dashboard ───────────────────────────────────────────
    try:
        stats = requests.get(f"{DASHBOARD_URL}/api/stats", timeout=5).json()
        print(f"""
  Token Governor Summary (from dashboard)
  ────────────────────────────────────────
  Total calls   : {stats.get('total_calls', '?')}
  Total tokens  : {stats.get('total_tokens', 0):,}
  Total cost    : ${stats.get('total_cost_usd', 0):.5f}
  Avg latency   : {stats.get('avg_latency_ms', 0):.0f} ms
  Avg ROI       : {stats.get('avg_roi_score', 0):.2f}
  Drift active  : {stats.get('drift_active', '?')}
  Best agent    : {stats.get('best_roi_agent', '?')}

  → Traces tab at http://localhost:7788  shows every call ✓
""")
    except Exception:
        print("\n  (Could not fetch stats from dashboard)")
