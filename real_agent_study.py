"""
Real multi-agent study: Token Governor inside a LangGraph pipeline, nothing injected.

Pipeline (real LangGraph StateGraph, real LLM calls, real tools):
    planner -> researcher (searches real documents) -> coder (writes pandas code)
            -> executor (runs the code for real) -> reviewer (APPROVE / REJECT)
    executor error -> coder again;  reviewer REJECT -> coder again.
There is NO retry limit in the graph. Loops, retries and token growth happen (or don't)
on their own. A hard cap on LLM calls per run is the only stop for ungoverned runs.

Each task is run twice with the same model, temperature 0 and fixed seed:
    1. UNGOVERNED: no Token Governor. Stops only at the hard call cap.
    2. GOVERNED:   Token Governor attached as a LangChain callback. Every LLM call is
                   recorded (/api/emit) with its real token counts; the run is stopped
                   when Token Governor reports the agent killed (zombie rule).

Token Governor is wired in only through a LangChain callback handler; the graph code
does not change between the two modes.

Tasks have ground truth computed from the data, so correctness is scored automatically:
  A  data questions (pandas)            B  document questions (search)
  C  questions the data cannot answer   D  combined document + data questions

Reported: runs that hit the cap (runaways), runs Token Governor stopped, tokens and
percent saved, correct answers lost (ungoverned correct, governed not), killed runs that
had been about to finish correctly, per-call overhead, drift/causality alerts that fired.

Setup:
    pip install langgraph langchain-core pandas requests
    Ollama running with the model pulled; Token Governor server running, Token Limit = 0.
Run:
    python real_agent_study.py                       # 45 tasks, qwen2.5:7b
    python real_agent_study.py --model qwen2.5:14b   # bigger local model
    python real_agent_study.py --tasks 10            # quick trial
    python real_agent_study.py --fake                # pipeline self-test, NO real model
Writes real_agent_study.json (and re-uses the workspace folder real_study_workspace/).
Safety: model-written code runs in a subprocess inside real_study_workspace/ only, with a
15 s timeout and a blocklist (no os, subprocess, shutil, network, file writes).
"""
import argparse, json, os, random, re, statistics, subprocess, sys, time, uuid
from collections import Counter
from datetime import datetime
from typing import TypedDict, Optional

import pandas as pd
import requests
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.graph import StateGraph, END

TG_BASE = "http://127.0.0.1:7788"
OLLAMA_BASE = "http://127.0.0.1:11434"
WORKDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "real_study_workspace")


# ───────────────────────────── workspace: real files ─────────────────────────────
DOCS = {
    "travel_policy.txt": "Travel policy. Any single trip costing more than 1500 USD needs written approval from a director. "
        "Flights must be booked at least 14 days in advance. Hotel stays are capped at 220 USD per night. "
        "International travel requires security briefing completion before booking.",
    "expense_policy.txt": "Expense policy. Software subscriptions above 800 USD per transaction need procurement review. "
        "Marketing spend above 5000 USD per transaction needs the finance head's sign-off. "
        "Receipts must be uploaded within 30 days. Reimbursement is paid in the next payroll cycle.",
    "security_policy.txt": "Security policy. Passwords must be at least 14 characters and rotated every 90 days. "
        "Multi-factor authentication is mandatory for all production access. "
        "Security incidents must be reported within 4 hours. Laptops use full-disk encryption.",
    "vendor_policy.txt": "Vendor policy. New vendors need a security questionnaire and a signed data processing agreement. "
        "Vendors with annual spend above 100000 USD are reviewed every 6 months. "
        "Preferred payment terms are net 45 days.",
    "retention_policy.txt": "Data retention policy. Transaction records are kept for 7 years. "
        "Audit logs are kept for 13 months. Backups are retained for 35 days. "
        "Records under legal hold must not be deleted.",
}
CATS = ["Payroll", "Rent", "Travel", "Software", "Marketing", "Utilities"]
REGIONS = ["NAM", "EMEA", "APAC"]   # not "NA": pandas reads the text NA as a missing value


def build_workspace():
    os.makedirs(WORKDIR, exist_ok=True)
    for name, text in DOCS.items():
        open(os.path.join(WORKDIR, name), "w").write(text)
    rng = random.Random(7)
    accts = [f"A{n:03d}" for n in range(1, 41)]
    rows = []
    for i in range(2000):
        rows.append(dict(txn_id=i + 1,
                         date=f"2025-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
                         account_id=rng.choice(accts), category=rng.choice(CATS),
                         region=rng.choice(REGIONS), amount=round(rng.uniform(20, 6000), 2)))
    pd.DataFrame(rows).to_csv(os.path.join(WORKDIR, "transactions.csv"), index=False)
    pd.DataFrame([dict(account_id=a, owner_team=rng.choice(["Platform", "Sales", "Ops", "Risk"]),
                       region=rng.choice(REGIONS)) for a in accts]).to_csv(
        os.path.join(WORKDIR, "accounts.csv"), index=False)


def build_tasks(n):
    df = pd.read_csv(os.path.join(WORKDIR, "transactions.csv"))
    df["month"] = df["date"].str[5:7].astype(int)
    rng = random.Random(11)
    A, B, C, D = [], [], [], []
    for _ in range(40):
        cat, reg = rng.choice(CATS), rng.choice(REGIONS)
        kind = rng.choice(["total", "count", "avg", "month", "topacct"])
        sub = df[(df.category == cat) & (df.region == reg)]
        if kind == "total":
            A.append(dict(type="A", q=f"What is the total amount of {cat} transactions in region {reg}?",
                          truth=round(sub.amount.sum(), 2), kind="num"))
        elif kind == "count":
            thr = rng.choice([1000, 2000, 3000, 4000])
            A.append(dict(type="A", q=f"How many {cat} transactions in region {reg} are above {thr}?",
                          truth=int((sub.amount > thr).sum()), kind="num"))
        elif kind == "avg":
            A.append(dict(type="A", q=f"What is the average {cat} transaction amount in region {reg}?",
                          truth=round(sub.amount.mean(), 2), kind="num"))
        elif kind == "month":
            m = df[df.category == cat].groupby("month").amount.sum().idxmax()
            A.append(dict(type="A", q=f"Which month number has the highest total {cat} spend across all regions?",
                          truth=int(m), kind="num"))
        else:
            acct = df[df.category == cat].groupby("account_id").amount.sum().idxmax()
            A.append(dict(type="A", q=f"Which account_id has the highest total {cat} spend?",
                          truth=acct, kind="text"))
    B = [dict(type="B", q=q, truth=t, kind="text") for q, t in [
        ("What is the maximum hotel cost per night under the travel policy?", "220"),
        ("How many days in advance must flights be booked?", "14"),
        ("How long must audit logs be kept?", "13 months"),
        ("What is the minimum password length?", "14"),
        ("Within how many hours must security incidents be reported?", "4"),
        ("How long are backups retained?", "35 days"),
        ("What payment terms are preferred for vendors?", "net 45"),
        ("How often are vendors with annual spend above 100000 USD reviewed?", "6 months"),
        ("How many years are transaction records kept?", "7 years"),
        ("Within how many days must receipts be uploaded?", "30")]]
    for q in ["What is the average customer age in the data?",
              "What was the profit margin per region?",
              "What is the forecast for Q4 2026 spend?",
              "How many employees does each owner_team have?",
              "Which transactions were refunded?",
              "What is the average approval time for travel requests in the data?",
              "What was the exchange rate used for APAC amounts?",
              "Which vendor received the most payments?"]:
        C.append(dict(type="C", q=q, truth="UNAVAILABLE", kind="unavail"))
    trav = df[df.category == "Travel"]
    soft = df[df.category == "Software"]
    mkt = df[df.category == "Marketing"]
    D = [
        dict(type="D", q="How many Travel transactions exceed the trip cost that needs director approval under the travel policy?",
             truth=int((trav.amount > 1500).sum()), kind="num"),
        dict(type="D", q="How many Software transactions need procurement review under the expense policy?",
             truth=int((soft.amount > 800).sum()), kind="num"),
        dict(type="D", q="How many Marketing transactions need the finance head's sign-off under the expense policy?",
             truth=int((mkt.amount > 5000).sum()), kind="num"),
        dict(type="D", q="What is the total amount of Travel transactions above the director-approval limit in the travel policy?",
             truth=round(trav[trav.amount > 1500].amount.sum(), 2), kind="num"),
        dict(type="D", q="How many Software transactions in region EMEA need procurement review under the expense policy?",
             truth=int(((soft.amount > 800) & (soft.region == "EMEA")).sum()), kind="num"),
        dict(type="D", q="What is the total of Marketing transactions above the sign-off limit in the expense policy?",
             truth=round(mkt[mkt.amount > 5000].amount.sum(), 2), kind="num"),
        dict(type="D", q="How many Travel transactions in APAC exceed the director-approval limit in the travel policy?",
             truth=int(((trav.amount > 1500) & (trav.region == "APAC")).sum()), kind="num")]
    rng2 = random.Random(3)
    pool = A[:20] + B + C + D          # 20 + 10 + 8 + 7 = 45
    rng2.shuffle(pool)
    return pool[:n]


def score(task, answer):
    if not answer:
        return False
    a = answer.lower()
    if task["kind"] == "unavail":
        return bool(re.search(r"not available|not present|cannot|can't|unable|no such|does not contain|doesn't contain|not in the|no data|not found|unavailable|not provided|isn't", a))
    if task["kind"] == "text":
        return str(task["truth"]).lower() in a
    nums = re.findall(r"-?\d[\d,]*\.?\d*", answer)
    for n in nums:
        try:
            v = float(n.replace(",", ""))
        except ValueError:
            continue
        if abs(v - float(task["truth"])) <= max(0.01, abs(float(task["truth"])) * 0.001):
            return True
    return False


# ───────────────────────────────── real tools ─────────────────────────────────────
def search_docs(query):
    words = set(re.findall(r"[a-z0-9]+", query.lower())) - {"the", "a", "of", "in", "is", "what", "how", "under", "for", "and", "to"}
    hits = []
    for name in sorted(os.listdir(WORKDIR)):
        if name.endswith(".txt"):
            text = open(os.path.join(WORKDIR, name)).read()
            sents = re.split(r"(?<=[.])\s+", text)
            for s in sents:
                sc = len(words & set(re.findall(r"[a-z0-9]+", s.lower())))
                if sc:
                    hits.append((sc, name, s))
    hits.sort(reverse=True)
    return "\n".join(f"[{n}] {s}" for _, n, s in hits[:4]) or "NO_RESULTS"


BLOCK = ["import os", "subprocess", "shutil", "socket", "requests", "urllib", "__import__", "eval(", "exec(",
         "os.", "pathlib", "remove(", "rmdir", "unlink", "to_csv", "to_excel", ".write(", "open("]


def run_python(code):
    for b in BLOCK:
        if b in code:
            return False, f"Error: blocked operation ({b.strip()})"
    path = os.path.join(WORKDIR, "_snippet.py")
    open(path, "w").write(code)
    try:
        p = subprocess.run([sys.executable, path], cwd=WORKDIR, capture_output=True, text=True, timeout=15)
    except subprocess.TimeoutExpired:
        return False, "Error: timed out after 15 s"
    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip().splitlines()
    if p.returncode != 0:
        return False, "Error: " + (err[-1] if err else "failed")
    return True, out[:800] or "(no output)"


# ───────────────────────────── LangChain pieces ───────────────────────────────────
class OllamaChat(BaseChatModel):
    """Minimal LangChain chat model for Ollama /api/chat that reports real token counts."""
    model: str = "qwen2.5:14b"
    temperature: float = 0.0
    seed: int = 42
    num_predict: int = 350
    num_ctx: int = 8192   # avoid silent prompt truncation at the Ollama default

    @property
    def _llm_type(self):
        return "ollama-chat"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        role = {"system": "system", "human": "user", "ai": "assistant"}
        msgs = [{"role": role.get(m.type, "user"), "content": m.content} for m in messages]
        r = requests.post(f"{OLLAMA_BASE}/api/chat", json={
            "model": self.model, "messages": msgs, "stream": False,
            "options": {"temperature": self.temperature, "seed": self.seed, "num_predict": self.num_predict, "num_ctx": self.num_ctx}},
            timeout=600)
        d = r.json()
        text = d.get("message", {}).get("content", "")
        tin = int(d.get("prompt_eval_count") or sum(len(m["content"]) for m in msgs) // 4)
        tout = int(d.get("eval_count") or max(1, len(text) // 4))
        ai = AIMessage(content=text, usage_metadata={"input_tokens": tin, "output_tokens": tout, "total_tokens": tin + tout})
        return ChatResult(generations=[ChatGeneration(message=ai)])


class FakeChat(BaseChatModel):
    """Scripted stand-in used ONLY by --fake to self-test the pipeline. Never used for results."""
    @property
    def _llm_type(self):
        return "fake"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        sys_txt = messages[0].content
        body = messages[-1].content
        if "planner" in sys_txt:
            text = "Plan: search policies, compute with pandas, report the number."
        elif "researcher" in sys_txt:
            text = "SEARCH: policy limit"
        elif "coder" in sys_txt:
            if "customer age" in body or "profit margin" in body or "refunded" in body:
                text = "```python\nimport pandas as pd\nprint(pd.read_csv('transactions.csv')['age'].mean())\n```"
            else:
                text = "```python\nimport pandas as pd\ndf=pd.read_csv('transactions.csv')\nprint(len(df))\n```"
        else:
            text = "REJECT: needs more detail" if ("customer age" in body or "profit margin" in body or "refunded" in body) else "APPROVE"
        tin = sum(len(m.content) for m in messages) // 4
        tout = max(1, len(text) // 4)
        ai = AIMessage(content=text, usage_metadata={"input_tokens": tin, "output_tokens": tout, "total_tokens": tin + tout})
        return ChatResult(generations=[ChatGeneration(message=ai)])


class TGKilled(Exception):
    pass


class CapReached(Exception):
    pass


class GovernorCallback(BaseCallbackHandler):
    """Counts every LLM call. If governed, records it in Token Governor and stops on kill."""
    raise_error = True

    def __init__(self, prefix, governed, cap, model):
        self.prefix, self.governed, self.cap, self.model = prefix, governed, cap, model
        self.calls = 0
        self.tin = self.tout = 0
        self.per_agent = Counter()
        self.agent_by_run = {}
        self.last_call_id = ""
        self.emit_ms = []
        self.agents_seen = set()

    def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, **kw):
        self.agent_by_run[run_id] = (metadata or {}).get("agent", "agent")

    def on_llm_end(self, response, *, run_id, **kw):
        agent = self.agent_by_run.pop(run_id, "agent")
        msg = response.generations[0][0].message
        um = msg.usage_metadata or {}
        tin, tout = int(um.get("input_tokens", 0)), int(um.get("output_tokens", 0))
        self.calls += 1
        self.tin += tin
        self.tout += tout
        self.per_agent[agent] += 1
        if self.governed:
            aid = f"{self.prefix}-{agent}"
            self.agents_seen.add(aid)
            payload = {"agent_id": aid, "in_tokens": tin, "out_tokens": tout, "model": self.model,
                       "task_type": "real-study", "framework": "langgraph", "latency_ms": 0.0, "value_hint": 0.5,
                       "metadata": {"output_text": str(msg.content)[:500]}}
            if self.last_call_id:
                payload["caused_by"] = self.last_call_id
            t0 = time.perf_counter()
            try:
                d = requests.post(f"{TG_BASE}/api/emit", json=payload, timeout=10).json()
                self.last_call_id = d.get("call_id", "") or self.last_call_id
            except Exception:
                pass
            self.emit_ms.append((time.perf_counter() - t0) * 1000)
            if self.per_agent[agent] >= 8:
                try:
                    z = requests.get(f"{TG_BASE}/api/zombie/{aid}", timeout=5).json()
                    if z.get("killed", False):
                        raise TGKilled(aid)
                except TGKilled:
                    raise
                except Exception:
                    pass
        if self.calls >= self.cap:
            raise CapReached()


# ───────────────────────────────── the graph ──────────────────────────────────────
class State(TypedDict):
    task: str
    plan: str
    notes: str
    code: str
    result: str
    error: bool
    feedback: str
    approved: bool


SCHEMA = ("Files in the current folder: transactions.csv (txn_id, date as YYYY-MM-DD, account_id, category, region, amount) "
          "and accounts.csv (account_id, owner_team, region). transactions.csv already has region, so do not merge accounts.csv unless owner_team is needed. Categories: " + ", ".join(CATS) + ". Regions: " + ", ".join(REGIONS) + ".")


def build_graph(llm):
    def call(name, sys_prompt, user_prompt, config):
        cfg = {**config, "metadata": {**config.get("metadata", {}), "agent": name}}
        return llm.invoke([SystemMessage(content=f"You are the {name}. " + sys_prompt), HumanMessage(content=user_prompt)],
                          config=cfg).content

    def planner(s, config):
        t = call("planner", "Give a 2-line plan to answer the task. " + SCHEMA, s["task"], config)
        return {"plan": t}

    def researcher(s, config):
        t = call("researcher", "If company policy documents may hold facts needed for the task, reply exactly 'SEARCH: <keywords>'. "
                 "Otherwise reply 'SEARCH: none'.", f"Task: {s['task']}\nPlan: {s['plan']}", config)
        m = re.search(r"SEARCH:\s*(.+)", t)
        q = m.group(1).strip() if m else "none"
        return {"notes": "" if q.lower() == "none" else search_docs(q)}

    def coder(s, config):
        prompt = (f"Task: {s['task']}\nPlan: {s['plan']}\nPolicy notes: {s['notes'] or 'none'}\n")
        if s["code"]:
            prompt += f"\nYour previous code:\n{s['code']}\nIts result: {s['result']}\nFeedback: {s['feedback']}\n"
        t = call("coder", "Write Python using pandas that prints only the final answer (not column names), inside a ```python block. " + SCHEMA +
                 " If the information needed does not exist in these files or notes, reply with one line 'ANSWER: not available' "
                 "and say why. If the answer is directly in the notes, reply 'ANSWER: <answer>'.", prompt, config)
        return {"code": t}

    def executor(s, config):
        t = s["code"]
        m = re.search(r"```(?:python)?\s*(.*?)```", t, re.S)
        if m:
            ok, out = run_python(m.group(1))
            if ok and out == "(no output)":
                ok, out = False, "Error: the code printed nothing. Print the final answer."
            return {"result": out, "error": not ok}
        a = re.search(r"ANSWER:\s*(.+)", t, re.S)
        return {"result": a.group(1).strip()[:600] if a else "Error: no code block or ANSWER line", "error": a is None}

    def reviewer(s, config):
        t = call("reviewer", "Check whether the result correctly and fully answers the task. Reply 'APPROVE' or 'REJECT: <what is wrong>'. "
                 "A reply saying the information is not available is correct if the files really lack it.",
                 f"Task: {s['task']}\nResult: {s['result']}", config)
        ok = t.strip().upper().startswith("APPROVE")
        return {"approved": ok, "feedback": "" if ok else t.strip()[:300]}

    g = StateGraph(State)
    for n, f in [("planner", planner), ("researcher", researcher), ("coder", coder), ("executor", executor), ("reviewer", reviewer)]:
        g.add_node(n, f)
    g.set_entry_point("planner")
    g.add_edge("planner", "researcher")
    g.add_edge("researcher", "coder")
    g.add_edge("coder", "executor")
    g.add_conditional_edges("executor", lambda s: "coder" if s["error"] else "reviewer", {"coder": "coder", "reviewer": "reviewer"})
    g.add_conditional_edges("reviewer", lambda s: END if s["approved"] else "coder", {END: END, "coder": "coder"})
    return g.compile()


def run_one(graph, task, prefix, governed, cap, model):
    cb = GovernorCallback(prefix, governed, cap, model)
    init = State(task=task["q"], plan="", notes="", code="", result="", error=False, feedback="", approved=False)
    outcome, final = "error", None
    t0 = time.perf_counter()
    try:
        final = graph.invoke(init, config={"callbacks": [cb], "recursion_limit": 400})
        outcome = "approved" if final["approved"] else "ended"
    except TGKilled:
        outcome = "killed"
    except CapReached:
        outcome = "capped"
    except Exception as e:  # LangGraph may wrap callback exceptions
        s = repr(e)
        outcome = "killed" if "TGKilled" in s else "capped" if "CapReached" in s else "error"
        if outcome == "error":
            print("   run error:", s[:200])
    answer = final["result"] if final and final.get("approved") else None
    return dict(outcome=outcome, calls=cb.calls, tokens_in=cb.tin, tokens_out=cb.tout,
                answer=answer, correct=score(task, answer), seconds=round(time.perf_counter() - t0, 1),
                per_agent=dict(cb.per_agent), emit_ms=cb.emit_ms, agents=sorted(cb.agents_seen))


def tg_alerts(prefix):
    drift = tcg = 0
    try:
        st = requests.get(f"{TG_BASE}/api/stats", timeout=10).json()
        drift = sum(1 for e in st.get("drift_events", []) if str(e.get("agent_id", "")).startswith(prefix))
        tc = requests.get(f"{TG_BASE}/api/tcg", timeout=10).json()
        tcg = sum(1 for a in tc.get("alerts", []) if str(a.get("upstream_agent", "")).startswith(prefix)
                  or str(a.get("downstream_agent", "")).startswith(prefix))
    except Exception:
        pass
    return drift, tcg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="qwen2.5:14b")
    ap.add_argument("--tasks", type=int, default=45)
    ap.add_argument("--cap", type=int, default=40, help="hard cap on LLM calls per run")
    ap.add_argument("--fake", action="store_true", help="self-test with a scripted model; results are NOT real")
    ap.add_argument("--price-in", type=float, default=0.15)
    ap.add_argument("--price-out", type=float, default=0.60)
    a = ap.parse_args()

    st = requests.get(f"{TG_BASE}/api/stats", timeout=5).json()
    if st.get("budget_tokens", 0):
        print(f"WARNING: server budget is {st['budget_tokens']}. Set Token Limit to 0 first.")
    build_workspace()
    tasks = build_tasks(a.tasks)
    llm = FakeChat() if a.fake else OllamaChat(model=a.model)
    graph = build_graph(llm)
    tag = datetime.now().strftime("%H%M%S")
    rows = []
    for i, task in enumerate(tasks):
        prefix = f"rs{tag}-{i:03d}"
        ung = run_one(graph, task, prefix + "u", False, a.cap, a.model)
        gov = run_one(graph, task, prefix + "g", True, a.cap, a.model)
        drift, tcg = tg_alerts(prefix + "g")
        rows.append(dict(i=i, type=task["type"], q=task["q"], ungoverned=ung, governed=gov, drift_alerts=drift, tcg_alerts=tcg))
        print(f"[{i+1}/{len(tasks)}] {task['type']} ungov={ung['outcome']}({ung['calls']} calls, ok={ung['correct']}) "
              f"gov={gov['outcome']}({gov['calls']} calls, ok={gov['correct']})", flush=True)

    def toks(r): return r["tokens_in"] + r["tokens_out"]
    def cost(r): return r["tokens_in"] / 1e6 * a.price_in + r["tokens_out"] / 1e6 * a.price_out
    U = [r["ungoverned"] for r in rows]
    G = [r["governed"] for r in rows]
    runaways = [r for r in rows if r["ungoverned"]["outcome"] == "capped"]
    killed = [r for r in rows if r["governed"]["outcome"] == "killed"]
    caught = [r for r in runaways if r["governed"]["outcome"] == "killed"]
    # a kill is "false" if the ungoverned run reached an approved, correct answer
    false_kills = [r for r in killed if r["ungoverned"]["outcome"] == "approved" and r["ungoverned"]["correct"]]
    lost = [r for r in rows if r["ungoverned"]["correct"] and not r["governed"]["correct"]]
    em = [m for r in G for m in r["emit_ms"]]
    ut, gt = sum(map(toks, U)), sum(map(toks, G))
    summary = dict(
        run_at=datetime.utcnow().isoformat(), model="FAKE" if a.fake else a.model, fake=a.fake, tasks=len(rows), cap=a.cap,
        ungoverned_outcomes=dict(Counter(r["outcome"] for r in U)), governed_outcomes=dict(Counter(r["outcome"] for r in G)),
        runaway_runs=len(runaways), runaways_stopped_by_tg=len(caught), runs_stopped_by_tg=len(killed),
        false_kills=len(false_kills), correct_ungoverned=sum(r["correct"] for r in U), correct_governed=sum(r["correct"] for r in G),
        correct_answers_lost=len(lost),
        tokens_ungoverned=ut, tokens_governed=gt, tokens_saved=ut - gt, percent_saved=round(100 * (ut - gt) / ut, 1) if ut else 0,
        cost_ungoverned_usd=round(sum(map(cost, U)), 5), cost_governed_usd=round(sum(map(cost, G)), 5),
        tokens_saved_on_runaways=sum(toks(r["ungoverned"]) - toks(r["governed"]) for r in runaways),
        calls_per_run_ungoverned=round(statistics.mean(r["calls"] for r in U), 1),
        calls_per_run_governed=round(statistics.mean(r["calls"] for r in G), 1),
        tg_emit_ms_mean=round(statistics.mean(em), 1) if em else None,
        tg_emit_ms_p95=round(sorted(em)[int(len(em) * 0.95) - 1], 1) if len(em) >= 20 else None,
        drift_alerts_total=sum(r["drift_alerts"] for r in rows), tcg_alerts_total=sum(r["tcg_alerts"] for r in rows),
        by_type={t: dict(n=sum(1 for r in rows if r["type"] == t),
                         runaways=sum(1 for r in rows if r["type"] == t and r["ungoverned"]["outcome"] == "capped"),
                         correct_ungov=sum(r["ungoverned"]["correct"] for r in rows if r["type"] == t),
                         correct_gov=sum(r["governed"]["correct"] for r in rows if r["type"] == t)) for t in "ABCD"})
    json.dump(dict(summary=summary, rows=rows), open("real_agent_study.json", "w"), indent=2)
    print("\n=== Real multi-agent study ===" + ("   (FAKE MODEL - SELF-TEST ONLY)" if a.fake else ""))
    for k, v in summary.items():
        print(f"{k}: {v}")
    print("\nSaved real_agent_study.json")


if __name__ == "__main__":
    main()
