"""
Runaway-agent experiment: how many tokens does Token Governor save?

Design (paired replay, so the comparison is exact):
  1. Each "looping" agent repeats the SAME prompt with a real model at
     temperature 0, up to --cap calls (default 50). This is the trace an
     ungoverned agent would produce: it runs to the cap.
  2. The same trace is replayed through Token Governor, call by call. After each
     call (from call 8 on) we ask /api/zombie/<agent>. When Token Governor says
     "killed", the agent stops - the remaining calls are never made.
  3. Saved tokens = tokens in the calls that were not made.
  4. Healthy agents (a different prompt every call, --healthy-calls calls each)
     run the same way. None should be killed; their tokens must be identical in
     both modes.

Honest limits (state them in the paper):
  - The saving depends on --cap. A real runaway might stop sooner or never stop.
  - Loops are synthetic: the same prompt repeated. Real loops are messier.
  - Cost uses the per-million-token prices you pass in; defaults are illustrative.

Usage:
  python runaway_experiment.py                       # 30 loops, cap 50, real Ollama
  python runaway_experiment.py --synthetic           # no Ollama, quick pipeline test
  python runaway_experiment.py --agents 10 --cap 30  # smaller trial run
Writes runaway_results.json next to the script.
"""
import argparse, json, random, statistics, time
from datetime import datetime

import requests

TG_BASE = "http://127.0.0.1:7788"
OLLAMA_BASE = "http://127.0.0.1:11434"

LOOP_PROMPTS = [
    "What is 2 + 2?", "Say hello.", "What color is the sky?",
    "Define artificial intelligence.", "What is Python?",
    "Name the capital of France.", "What is the boiling point of water?",
    "Explain what an API is in one sentence.",
]
HEALTHY_PROMPTS = [
    "List three uses of a hash map.", "What does HTTP status 404 mean?",
    "Name a sorting algorithm.", "What is a database index?",
    "Explain recursion briefly.", "What is a REST API?",
    "Define latency.", "What is a unit test?", "What does CPU stand for?",
    "Name a Python web framework.", "What is a JSON file?",
    "Explain caching in one sentence.",
]


def model_call(prompt, model, synthetic):
    """Return (text, tokens_in, tokens_out)."""
    if synthetic:
        text = f"The answer to '{prompt}' is a simple factual statement with no variation."
        return text, max(1, len(prompt) // 4), max(1, len(text) // 4)
    r = requests.post(
        f"{OLLAMA_BASE}/api/generate",
        json={"model": model, "prompt": prompt, "stream": False,
              "options": {"temperature": 0.0, "seed": 42, "num_predict": 120}},
        timeout=180,
    )
    d = r.json()
    text = d.get("response", "")
    return text, int(d.get("prompt_eval_count") or max(1, len(prompt) // 4)), \
        int(d.get("eval_count") or max(1, len(text) // 4))


def emit(agent_id, tin, tout, text, model):
    requests.post(f"{TG_BASE}/api/emit", json={
        "agent_id": agent_id, "in_tokens": tin, "out_tokens": tout,
        "model": model, "task_type": "runaway-exp", "framework": "experiment",
        "latency_ms": 100.0, "value_hint": 0.5,
        "metadata": {"output_text": text[:500]},
    }, timeout=10)


def is_killed(agent_id):
    try:
        r = requests.get(f"{TG_BASE}/api/zombie/{agent_id}", timeout=5)
        return bool(r.ok and r.json().get("killed", False))
    except Exception:
        return False


def reset(agent_id):
    try:
        requests.delete(f"{TG_BASE}/api/agents/{agent_id}", timeout=5)
    except Exception:
        pass


def replay(agent_id, trace, model):
    """Send the trace through TG; stop when TG kills. Returns calls made."""
    reset(agent_id)
    made = 0
    for i, (text, tin, tout) in enumerate(trace):
        emit(agent_id, tin, tout, text, model)
        made += 1
        if made >= 8 and is_killed(agent_id):
            break
    return made, is_killed(agent_id)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--agents", type=int, default=30, help="looping agents")
    ap.add_argument("--healthy", type=int, default=30, help="healthy agents")
    ap.add_argument("--cap", type=int, default=50, help="calls an ungoverned loop runs to")
    ap.add_argument("--healthy-calls", type=int, default=10)
    ap.add_argument("--model", default="qwen2.5:7b")
    ap.add_argument("--synthetic", action="store_true", help="no Ollama; fixed text")
    ap.add_argument("--price-in", type=float, default=0.15, help="USD per 1M input tokens (illustrative)")
    ap.add_argument("--price-out", type=float, default=0.60, help="USD per 1M output tokens (illustrative)")
    a = ap.parse_args()

    try:
        requests.get(f"{TG_BASE}/api/stats", timeout=5).raise_for_status()
    except Exception as e:
        raise SystemExit(f"Token Governor is not reachable at {TG_BASE}: {e}\n"
                         "Start it first (budget limit 0 / unlimited).")
    st = requests.get(f"{TG_BASE}/api/stats", timeout=5).json()
    if st.get("budget_tokens", 0):
        print(f"WARNING: server budget is {st['budget_tokens']}; calls may be blocked. "
              "Set the Token Limit to 0 for this experiment.")

    tag = datetime.now().strftime("%H%M%S")
    t_start = time.time()
    loops, healthy = [], []

    print(f"Looping agents: {a.agents}, cap {a.cap} calls, model {a.model}"
          f"{' (synthetic)' if a.synthetic else ''}")
    for i in range(a.agents):
        prompt = LOOP_PROMPTS[i % len(LOOP_PROMPTS)]
        agent_id = f"exp-loop-{tag}-{i:03d}"
        trace = []
        # temperature 0 + fixed seed gives the same answer every time, as a stuck agent does,
        # but we still call the model for every step so token counts are real.
        for _ in range(a.cap):
            trace.append(model_call(prompt, a.model, a.synthetic))
        made, killed = replay(agent_id, trace, a.model)
        full_in = sum(t[1] for t in trace); full_out = sum(t[2] for t in trace)
        gov_in = sum(t[1] for t in trace[:made]); gov_out = sum(t[2] for t in trace[:made])
        loops.append(dict(agent=agent_id, prompt=prompt, calls_ungoverned=a.cap,
                          calls_governed=made, killed=killed,
                          in_ungov=full_in, out_ungov=full_out,
                          in_gov=gov_in, out_gov=gov_out))
        print(f"  loop {i+1}/{a.agents}: killed={killed} after {made} calls", flush=True)

    print(f"Healthy agents: {a.healthy} x {a.healthy_calls} varied calls")
    for i in range(a.healthy):
        agent_id = f"exp-healthy-{tag}-{i:03d}"
        prompts = random.Random(i).sample(HEALTHY_PROMPTS, k=min(a.healthy_calls, len(HEALTHY_PROMPTS)))
        while len(prompts) < a.healthy_calls:
            prompts.append(f"{random.Random(i*100+len(prompts)).choice(HEALTHY_PROMPTS)} (variant {len(prompts)})")
        trace = [model_call(p, a.model, a.synthetic) for p in prompts]
        made, killed = replay(agent_id, trace, a.model)
        healthy.append(dict(agent=agent_id, calls_total=len(trace), calls_made=made, killed=killed,
                            tokens_total=sum(t[1] + t[2] for t in trace),
                            tokens_governed=sum(t[1] + t[2] for t in trace[:made])))
        print(f"  healthy {i+1}/{a.healthy}: killed={killed}", flush=True)

    def cost(tin, tout):
        return tin / 1e6 * a.price_in + tout / 1e6 * a.price_out

    un_tok = sum(r["in_ungov"] + r["out_ungov"] for r in loops)
    gv_tok = sum(r["in_gov"] + r["out_gov"] for r in loops)
    un_cost = sum(cost(r["in_ungov"], r["out_ungov"]) for r in loops)
    gv_cost = sum(cost(r["in_gov"], r["out_gov"]) for r in loops)
    killed_n = sum(r["killed"] for r in loops)
    calls_gov = [r["calls_governed"] for r in loops]
    fp = sum(r["killed"] for r in healthy)
    healthy_diff = sum(r["tokens_total"] - r["tokens_governed"] for r in healthy)

    summary = dict(
        run_at=datetime.utcnow().isoformat(), model=a.model, synthetic=a.synthetic,
        loop_agents=a.agents, cap=a.cap, healthy_agents=a.healthy,
        loops_killed=killed_n, median_calls_before_kill=statistics.median(calls_gov),
        tokens_ungoverned=un_tok, tokens_governed=gv_tok,
        tokens_saved=un_tok - gv_tok, percent_saved=round(100 * (un_tok - gv_tok) / un_tok, 1) if un_tok else 0,
        price_in_per_m=a.price_in, price_out_per_m=a.price_out,
        cost_ungoverned_usd=round(un_cost, 6), cost_governed_usd=round(gv_cost, 6),
        cost_saved_usd=round(un_cost - gv_cost, 6),
        healthy_killed=fp, healthy_tokens_lost=healthy_diff,
        duration_s=round(time.time() - t_start, 1),
    )
    json.dump(dict(summary=summary, loops=loops, healthy=healthy),
              open("runaway_results.json", "w"), indent=2)

    print("\n=== Runaway-agent experiment ===")
    print(f"Loops killed:            {killed_n}/{a.agents} (median {summary['median_calls_before_kill']} calls before kill)")
    print(f"Tokens, ungoverned:      {un_tok:,}")
    print(f"Tokens, governed:        {gv_tok:,}")
    print(f"Tokens saved:            {un_tok - gv_tok:,} ({summary['percent_saved']}%)")
    print(f"Cost saved (illustrative ${a.price_in}/${a.price_out} per 1M in/out): ${un_cost - gv_cost:.4f} of ${un_cost:.4f}")
    print(f"Healthy agents killed:   {fp}/{a.healthy} (tokens lost: {healthy_diff})")
    print("Saved in runaway_results.json. Saving depends on the cap of", a.cap, "calls.")


if __name__ == "__main__":
    main()
