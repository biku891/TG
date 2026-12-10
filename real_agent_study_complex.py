"""
Complex real multi-agent study: "analyst desk" in LangGraph, nothing injected.

Each workflow is a brief with 3-4 numbered questions. The pipeline:

    supervisor --(fan-out, parallel)--> worker 1..N --> aggregator --> critic
         ^                                                                |
         +----------------------- REJECT items (unbounded) ---------------+

  supervisor : writes instructions for the workers (sees all earlier critic feedback)
  worker     : its own LangGraph sub-graph: search policy documents -> write code or call a
               tool -> execute -> retry on error. No retry limit. Uses three real tools:
               search_docs, run_python, and fx (a rate-limited exchange-rate service:
               max 2 calls per 30 s per workflow, then it returns "429 rate limit").
  aggregator : writes the report from all worker answers plus all earlier feedback
  critic     : APPROVE or REJECT: items <numbers>: reason. A reject sends only those
               items back to the supervisor.

What makes it hard (all natural, none injected):
  - parallel workers sharing one rate-limited tool and one model server
  - retries and growing prompt history inside workers (history is capped at 4000 chars)
  - an outer critic <-> supervisor loop with growing feedback history
  - questions that need a policy fact + data + a currency conversion, and questions the data
    cannot answer (the system must say so instead of inventing a number)
Each workflow runs twice at temperature 0: UNGOVERNED (only a hard cap on LLM calls) and
GOVERNED (Token Governor attached as a LangChain callback; stops the workflow when it
reports an agent killed). Several workflows can run at once (--concurrency).

Needs real_agent_study.py in the same folder (reuses its tools and model wrapper).
Run:
    python real_agent_study_complex.py --briefs 4           # trial
    python real_agent_study_complex.py                      # 20 briefs
    python real_agent_study_complex.py --model qwen2.5:14b --concurrency 2
    python real_agent_study_complex.py --fake               # pipeline self-test, NO real model
Writes real_agent_study_complex.json
"""
import argparse, json, operator, random, re, statistics, threading, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Annotated, TypedDict

import pandas as pd
import requests
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.graph import StateGraph, END
from langgraph.types import Send

import real_agent_study as rs
from real_agent_study import TGKilled, CapReached, TG_BASE, WORKDIR

FX = {"EUR": 0.92, "GBP": 0.79, "INR": 83.2}
PARENT = {"worker": "supervisor", "aggregator": "worker", "critic": "aggregator", "supervisor": "critic"}


# ─────────────────────────────── briefs with ground truth ───────────────────────────────
def build_briefs(n):
    df = pd.read_csv(f"{WORKDIR}/transactions.csv")
    df["month"] = df["date"].str[5:7].astype(int)
    rng = random.Random(21)
    briefs = []
    for b in range(40):
        reg = rng.choice(rs.REGIONS)
        cat = rng.choice(rs.CATS)
        sub = df[(df.category == cat) & (df.region == reg)]
        cur = rng.choice(list(FX))
        items = [
            dict(q=f"What is the total amount of {cat} transactions in region {reg}?", truth=round(sub.amount.sum(), 2), kind="num"),
            dict(q=f"Convert the total {cat} spend in region {reg} to {cur} using the fx tool (rate is {cur} per 1 USD).",
                 truth=round(sub.amount.sum() * FX[cur], 2), kind="num"),
            dict(q="How many Travel transactions exceed the trip cost that needs director approval under the travel policy?",
                 truth=int((df[df.category == "Travel"].amount > 1500).sum()), kind="num"),
        ]
        extra = rng.choice(["unavail", "acct", "policy"])
        if extra == "unavail":
            items.append(dict(q=rng.choice(["What was the profit margin per region?", "What is the average customer age in the data?",
                                            "Which transactions were refunded?"]), truth="UNAVAILABLE", kind="unavail"))
        elif extra == "acct":
            acct = df[df.category == cat].groupby("account_id").amount.sum().idxmax()
            items.append(dict(q=f"Which account_id has the highest total {cat} spend?", truth=acct, kind="text"))
        else:
            items.append(dict(q="How many days in advance must flights be booked?", truth="14", kind="text"))
        rng.shuffle(items)
        briefs.append(dict(id=b, items=items,
                           text="Prepare a spend review. Answer each item:\n" + "\n".join(f"{i+1}. {it['q']}" for i, it in enumerate(items))))
    return briefs[:n]


# ───────────────────────────────── rate-limited fx tool ─────────────────────────────────
class FxService:
    """Real rate limit: at most 2 calls per 30 s per workflow. Over that: '429'."""
    def __init__(self):
        self.times, self.lock = [], threading.Lock()

    def call(self, cur):
        with self.lock:
            now = time.time()
            self.times = [t for t in self.times if now - t < 30]
            if len(self.times) >= 2:
                return "Error 429: rate limit exceeded, try again later"
            self.times.append(now)
        cur = cur.upper()
        return f"1 USD = {FX[cur]} {cur}" if cur in FX else f"Error: unknown currency {cur}"


# ──────────────────────────── thread-safe Token Governor callback ────────────────────────
class DeskCallback(BaseCallbackHandler):
    raise_error = True

    def __init__(self, prefix, governed, cap, model):
        self.prefix, self.governed, self.cap, self.model = prefix, governed, cap, model
        self.lock = threading.Lock()
        self.calls, self.tin, self.tout = 0, 0, 0
        self.per_agent, self.by_run, self.last_id = Counter(), {}, {}
        self.emit_ms, self.agents_seen = [], set()
        self.stopped = None
        self.trace = []

    def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, **kw):
        with self.lock:
            self.by_run[run_id] = (metadata or {}).get("agent", "agent")

    def on_llm_end(self, response, *, run_id, **kw):
        msg = response.generations[0][0].message
        um = msg.usage_metadata or {}
        tin, tout = int(um.get("input_tokens", 0)), int(um.get("output_tokens", 0))
        with self.lock:
            agent = self.by_run.pop(run_id, "agent")
            self.calls += 1
            self.tin += tin
            self.tout += tout
            self.per_agent[agent] += 1
            self.trace.append(dict(agent=agent, tin=tin, tout=tout, text=str(msg.content)[:500]))
            calls, n_agent, stopped = self.calls, self.per_agent[agent], self.stopped
        print(f"   {self.prefix} call {calls}: {agent} ({tin}+{tout} tokens)", flush=True)
        if stopped:
            raise stopped
        if self.governed:
            role = re.sub(r"\d+$", "", agent)
            aid = f"{self.prefix}-{agent}"
            payload = {"agent_id": aid, "in_tokens": tin, "out_tokens": tout, "model": self.model, "task_type": "complex-study",
                       "framework": "langgraph", "latency_ms": 0.0, "value_hint": 0.5,
                       "metadata": {"output_text": str(msg.content)[:500]}}
            with self.lock:
                self.agents_seen.add(aid)
                parent = self.last_id.get(PARENT.get(role, ""), "")
            if parent:
                payload["caused_by"] = parent
            t0 = time.perf_counter()
            try:
                cid = requests.post(f"{TG_BASE}/api/emit", json=payload, timeout=10).json().get("call_id", "")
                with self.lock:
                    if cid:
                        self.last_id[role] = cid
            except Exception:
                pass
            with self.lock:
                self.emit_ms.append((time.perf_counter() - t0) * 1000)
            if n_agent >= 8:
                try:
                    if requests.get(f"{TG_BASE}/api/zombie/{aid}", timeout=5).json().get("killed", False):
                        with self.lock:
                            self.stopped = TGKilled(aid)
                        raise self.stopped
                except TGKilled:
                    raise
                except Exception:
                    pass
        if calls >= self.cap:
            with self.lock:
                self.stopped = CapReached()
            raise self.stopped


# ───────────────────────────────────── workers ───────────────────────────────────────────
class WState(TypedDict):
    idx: int
    item: str
    instructions: str
    notes: str
    history: str
    code: str
    result: str
    error: bool
    done: bool


def merge(a, b):
    return {**(a or {}), **(b or {})}


class DState(TypedDict):
    brief: str
    items: list
    instructions: str
    pending: list
    answers: Annotated[dict, merge]
    histories: Annotated[dict, merge]
    report: str
    feedback: str
    feedback_log: Annotated[list, operator.add]
    rounds: int
    approved: bool


SCHEMA = rs.SCHEMA + " Tools: write python (pandas) in a ```python block; or look up an exchange rate with one line 'TOOL: fx <EUR|GBP|INR>'; or 'ANSWER: <text>'."


def build_worker(llm, fx):
    def call(name, system, user, config):
        cfg = {**config, "metadata": {**config.get("metadata", {}), "agent": name}}
        return llm.invoke([SystemMessage(content=f"You are the {name}. " + system), HumanMessage(content=user)], config=cfg).content

    def research(s, config):
        t = call(f"worker{s['idx']}", "If policy documents may hold a fact needed for the item, reply exactly 'SEARCH: <keywords>', else 'SEARCH: none'.",
                 f"Item: {s['item']}", config)
        m = re.search(r"SEARCH:\s*(.+)", t)
        q = m.group(1).strip() if m else "none"
        return {"notes": "" if q.lower() == "none" else rs.search_docs(q)}

    def code(s, config):
        p = f"Item: {s['item']}\nSupervisor instructions: {s['instructions'][-600:]}\nPolicy notes: {s['notes'] or 'none'}\n"
        if s["history"]:
            p += f"\nPrevious attempts and results:\n{s['history'][-4000:]}\n"
        t = call(f"worker{s['idx']}", "Solve the item. Print only the final answer, not column names. " + SCHEMA + " If the needed information does not exist in the files or notes, reply 'ANSWER: not available' and say why.", p, config)
        return {"code": t}

    def execute(s, config):
        t = s["code"]
        tool = re.search(r"TOOL:\s*fx\s+([A-Za-z]{3})", t)
        if tool:
            r = fx.call(tool.group(1))
            return {"result": r, "error": r.startswith("Error"), "done": False, "history": s["history"] + f"\n[tool fx -> {r}]"}
        m = re.search(r"```(?:python)?\s*(.*?)```", t, re.S)
        if m:
            ok, out = rs.run_python(m.group(1))
            if ok and out == "(no output)":
                ok, out = False, "Error: the code printed nothing. Print the final answer."
            return {"result": out, "error": not ok, "done": ok, "history": s["history"] + f"\n[code]\n{m.group(1)[:600]}\n[result] {out}"}
        a = re.search(r"ANSWER:\s*(.+)", t, re.S)
        if a:
            r = a.group(1).strip()[:600]
            return {"result": r, "error": False, "done": True, "history": s["history"] + f"\n[answer] {r}"}
        return {"result": "Error: no code, tool call or ANSWER line", "error": True, "done": False,
                "history": s["history"] + "\n[error] reply had no code, tool call or ANSWER"}

    g = StateGraph(WState)
    g.add_node("research", research)
    g.add_node("code", code)
    g.add_node("execute", execute)
    g.set_entry_point("research")
    g.add_edge("research", "code")
    g.add_edge("code", "execute")
    g.add_conditional_edges("execute", lambda s: END if s["done"] else "code", {END: END, "code": "code"})
    return g.compile()


# ──────────────────────────────────── outer graph ───────────────────────────────────────
def build_desk(llm, fx):
    worker_graph = build_worker(llm, fx)

    def call(name, system, user, config):
        cfg = {**config, "metadata": {**config.get("metadata", {}), "agent": name}}
        return llm.invoke([SystemMessage(content=f"You are the {name}. " + system), HumanMessage(content=user)], config=cfg).content

    def supervisor(s, config):
        pend = ", ".join(str(i + 1) for i in s["pending"])
        t = call("supervisor", "Give the workers short instructions for the pending items. Mention any earlier feedback.",
                 f"Brief:\n{s['brief']}\nPending items: {pend}\nEarlier feedback:\n{chr(10).join(s['feedback_log']) or 'none'}", config)
        return {"instructions": t, "rounds": s["rounds"] + 1}

    def fan_out(s):
        return [Send("worker", dict(idx=i + 1, item=s["items"][i], instructions=s["instructions"], notes="", history="",
                                    code="", result="", error=False, done=False)) for i in s["pending"]]

    def worker(w, config):
        out = worker_graph.invoke(w, config={**config, "recursion_limit": 400})
        return {"answers": {w["idx"] - 1: out["result"]}, "histories": {w["idx"] - 1: out["history"][-1500:]}}

    def aggregator(s, config):
        ans = "\n".join(f"{i+1}. {s['answers'].get(i, '(missing)')}" for i in range(len(s["items"])))
        t = call("aggregator", "Write a short report answering each item from the worker answers. Keep every number exactly.",
                 f"Brief:\n{s['brief']}\nWorker answers:\n{ans}\nEarlier feedback:\n{chr(10).join(s['feedback_log']) or 'none'}", config)
        return {"report": t}

    def critic(s, config):
        t = call("critic", "Check the report against the brief. Reply 'APPROVE' or 'REJECT: items <numbers>: <reason>'. "
                 "Saying information is not available is correct if the files really lack it.",
                 f"Brief:\n{s['brief']}\nReport:\n{s['report']}", config)
        ok = t.strip().upper().startswith("APPROVE")
        pend = s["pending"]
        if not ok:
            nums = [int(x) - 1 for x in re.findall(r"\d+", t.split(":", 1)[-1] if t.upper().startswith("REJECT") else "") if 0 < int(x) <= len(s["items"])]
            nums = sorted(set(nums))
            pend = nums or list(range(len(s["items"])))
        return {"approved": ok, "pending": pend, "feedback": t.strip()[:300],
                "feedback_log": [f"Round {s['rounds']}: {t.strip()[:300]}"] if not ok else []}

    g = StateGraph(DState)
    g.add_node("supervisor", supervisor)
    g.add_node("worker", worker)
    g.add_node("aggregator", aggregator)
    g.add_node("critic", critic)
    g.set_entry_point("supervisor")
    g.add_conditional_edges("supervisor", fan_out, ["worker"])
    g.add_edge("worker", "aggregator")
    g.add_edge("aggregator", "critic")
    g.add_conditional_edges("critic", lambda s: END if s["approved"] else "supervisor", {END: END, "supervisor": "supervisor"})
    return g.compile()


def run_one(desk, brief, prefix, governed, cap, model):
    cb = DeskCallback(prefix, governed, cap, model)
    n = len(brief["items"])
    init = DState(brief=brief["text"], items=[it["q"] for it in brief["items"]], instructions="", pending=list(range(n)),
                  answers={}, histories={}, report="", feedback="", feedback_log=[], rounds=0, approved=False)
    outcome, final, t0 = "error", None, time.perf_counter()
    try:
        final = desk.invoke(init, config={"callbacks": [cb], "recursion_limit": 800})
        outcome = "approved" if final["approved"] else "ended"
    except TGKilled:
        outcome = "killed"
    except CapReached:
        outcome = "capped"
    except Exception as e:
        s = repr(e)
        outcome = "killed" if "TGKilled" in s else "capped" if "CapReached" in s else "error"
        if outcome == "error":
            print("   run error:", s[:200])
    answers = final["answers"] if final else {}
    right = [rs.score(brief["items"][i], answers.get(i)) for i in range(n)] if outcome == "approved" else [False] * n
    shown = [str((answers or {}).get(i))[:200] for i in range(n)]
    hist = [str(((final or {}).get('histories') or {}).get(i, ''))[-1500:] for i in range(n)]
    return dict(outcome=outcome, calls=cb.calls, tokens_in=cb.tin, tokens_out=cb.tout, items_correct=sum(right), items=n,
                answers=shown, histories=hist, truths=[str(it['truth']) for it in brief['items']], trace=cb.trace,
                all_correct=all(right), rounds=(final or {}).get("rounds"), seconds=round(time.perf_counter() - t0, 1),
                per_agent=dict(cb.per_agent), emit_ms=cb.emit_ms)


def replay_trace(prefix, trace, model):
    """Send an ungoverned run's recorded calls through Token Governor in the order they happened.
    Stops at the first kill. The saving is the tokens of the calls after that point. Same calls on both
    sides, so no run-to-run variation."""
    cnt, last, used, killed, n = Counter(), {}, 0, None, 0
    total = sum(c["tin"] + c["tout"] for c in trace)
    for c in trace:
        agent = c["agent"]
        role = re.sub(r"\d+$", "", agent)
        aid = f"{prefix}-{agent}"
        payload = {"agent_id": aid, "in_tokens": c["tin"], "out_tokens": c["tout"], "model": model, "task_type": "complex-study-replay",
                   "framework": "langgraph", "latency_ms": 0.0, "value_hint": 0.5, "metadata": {"output_text": c["text"]}}
        parent = last.get(PARENT.get(role, ""))
        if parent:
            payload["caused_by"] = parent
        try:
            cid = requests.post(f"{TG_BASE}/api/emit", json=payload, timeout=10).json().get("call_id", "")
            if cid:
                last[role] = cid
        except Exception:
            pass
        n += 1
        used += c["tin"] + c["tout"]
        cnt[aid] += 1
        if cnt[aid] >= 8:
            try:
                if requests.get(f"{TG_BASE}/api/zombie/{aid}", timeout=5).json().get("killed", False):
                    killed = aid
                    break
            except Exception:
                pass
    return dict(killed=killed, calls_total=len(trace), calls_replayed=n, tokens_total=total, tokens_replayed=used,
                tokens_saved=(total - used) if killed else 0)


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


# ───────────────────────────── scripted model, --fake self-test only ─────────────────────
class FakeChat(BaseChatModel):
    @property
    def _llm_type(self):
        return "fake"

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        sys_t, body = messages[0].content, messages[-1].content
        loopy = "profit margin" in body or "customer age" in body or "refunded" in body
        if "supervisor" in sys_t:
            text = "Work through each pending item carefully."
        elif "aggregator" in sys_t:
            text = "Report: " + body[-200:]
        elif "critic" in sys_t:
            text = "REJECT: items 1: still wrong" if "Earlier" not in body and loopy else "APPROVE"
            text = "REJECT: items 1: please recheck" if loopy else "APPROVE"
        elif "worker" in sys_t:
            if "SEARCH" in sys_t:
                text = "SEARCH: none"
            elif "profit margin" in body or "customer age" in body or "refunded" in body:
                text = "```python\nimport pandas as pd\nprint(pd.read_csv('transactions.csv')['age'].mean())\n```"
            elif "fx tool" in body:
                text = "TOOL: fx EUR"
            else:
                text = "```python\nimport pandas as pd\nprint(len(pd.read_csv('transactions.csv')))\n```"
        else:
            text = "APPROVE"
        tin, tout = sum(len(m.content) for m in messages) // 4, max(1, len(text) // 4)
        ai = AIMessage(content=text, usage_metadata={"input_tokens": tin, "output_tokens": tout, "total_tokens": tin + tout})
        return ChatResult(generations=[ChatGeneration(message=ai)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="qwen2.5:14b")
    ap.add_argument("--briefs", type=int, default=20)
    ap.add_argument("--cap", type=int, default=100, help="hard cap on LLM calls per workflow")
    ap.add_argument("--concurrency", type=int, default=2, help="workflows running at the same time")
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--price-in", type=float, default=0.15)
    ap.add_argument("--price-out", type=float, default=0.60)
    a = ap.parse_args()

    st = requests.get(f"{TG_BASE}/api/stats", timeout=5).json()
    if st.get("budget_tokens", 0):
        print(f"WARNING: server budget is {st['budget_tokens']}. Set Token Limit to 0 first.")
    rs.build_workspace()
    briefs = build_briefs(a.briefs)
    llm = FakeChat() if a.fake else rs.OllamaChat(model=a.model, num_predict=350)
    if not a.fake:
        llm = rs.OllamaChat(model=a.model, num_predict=350)
    tag = datetime.now().strftime("%H%M%S")
    done = [0]
    lock = threading.Lock()

    def work(br):
        prefix = f"dk{tag}-{br['id']:03d}"
        ung = run_one(build_desk(llm, FxService()), br, prefix + "u", False, a.cap, a.model)
        gov = run_one(build_desk(llm, FxService()), br, prefix + "g", True, a.cap, a.model)
        rep = replay_trace(prefix + "r", ung["trace"], a.model)
        rd, rt = tg_alerts(prefix + "r")
        d, t = tg_alerts(prefix + "g")
        with lock:
            done[0] += 1
            print(f"[{done[0]}/{len(briefs)}] brief {br['id']} ungov={ung['outcome']}({ung['calls']} calls, {ung['items_correct']}/{ung['items']} ok) "
                  f"gov={gov['outcome']}({gov['calls']} calls, {gov['items_correct']}/{gov['items']} ok) "
                  f"replay: {'KILLED ' + rep['killed'] + ' after ' + str(rep['calls_replayed']) + ' of ' + str(rep['calls_total']) + ' calls' if rep['killed'] else 'no kill'}", flush=True)
        return dict(brief=br["id"], ungoverned=ung, governed=gov, replay=rep, replay_drift_alerts=rd, replay_tcg_alerts=rt, drift_alerts=d, tcg_alerts=t)

    with ThreadPoolExecutor(max_workers=a.concurrency) as ex:
        rows = list(ex.map(work, briefs))

    def toks(r): return r["tokens_in"] + r["tokens_out"]
    def cost(r): return r["tokens_in"] / 1e6 * a.price_in + r["tokens_out"] / 1e6 * a.price_out
    U, G = [r["ungoverned"] for r in rows], [r["governed"] for r in rows]
    runaways = [r for r in rows if r["ungoverned"]["outcome"] == "capped"]
    killed = [r for r in rows if r["governed"]["outcome"] == "killed"]
    caught = [r for r in runaways if r["governed"]["outcome"] == "killed"]
    false_kills = [r for r in killed if r["ungoverned"]["outcome"] == "approved" and r["ungoverned"]["all_correct"]]
    lost_items = sum(max(0, r["ungoverned"]["items_correct"] - r["governed"]["items_correct"]) for r in rows)
    em = [m for r in G for m in r["emit_ms"]]
    ut, gt = sum(map(toks, U)), sum(map(toks, G))
    summary = dict(
        run_at=datetime.utcnow().isoformat(), model="FAKE" if a.fake else a.model, fake=a.fake, briefs=len(rows), cap=a.cap,
        concurrency=a.concurrency,
        ungoverned_outcomes=dict(Counter(r["outcome"] for r in U)), governed_outcomes=dict(Counter(r["outcome"] for r in G)),
        runaway_workflows=len(runaways), runaways_stopped_by_tg=len(caught), workflows_stopped_by_tg=len(killed),
        false_kills=len(false_kills),
        items_correct_ungoverned=sum(r["items_correct"] for r in U), items_correct_governed=sum(r["items_correct"] for r in G),
        items_total=sum(r["items"] for r in U), correct_items_lost=lost_items,
        workflows_all_correct_ungoverned=sum(r["all_correct"] for r in U), workflows_all_correct_governed=sum(r["all_correct"] for r in G),
        tokens_ungoverned=ut, tokens_governed=gt,
        live_unpaired_note="governed and ungoverned live runs can take different paths, so this difference is NOT a Token Governor saving",
        live_unpaired_tokens_difference=ut - gt,
        replay_runs_killed=sum(1 for r in rows if r["replay"]["killed"]),
        replay_runaways_stopped=sum(1 for r in runaways if r["replay"]["killed"]),
        replay_false_kills=sum(1 for r in rows if r["replay"]["killed"] and r["ungoverned"]["outcome"] == "approved" and r["ungoverned"]["all_correct"]),
        replay_tokens_total=sum(r["replay"]["tokens_total"] for r in rows),
        replay_tokens_saved=sum(r["replay"]["tokens_saved"] for r in rows),
        replay_percent_saved=round(100 * sum(r["replay"]["tokens_saved"] for r in rows) / max(1, sum(r["replay"]["tokens_total"] for r in rows)), 1),
        replay_drift_alerts=sum(r["replay_drift_alerts"] for r in rows), replay_tcg_alerts=sum(r["replay_tcg_alerts"] for r in rows),
        cost_ungoverned_usd=round(sum(map(cost, U)), 5), cost_governed_usd=round(sum(map(cost, G)), 5),
        calls_per_workflow_ungoverned=round(statistics.mean(r["calls"] for r in U), 1),
        calls_per_workflow_governed=round(statistics.mean(r["calls"] for r in G), 1),
        median_rounds_ungoverned=statistics.median([r["rounds"] or 0 for r in U]),
        tg_emit_ms_mean=round(statistics.mean(em), 1) if em else None,
        tg_emit_ms_p95=round(sorted(em)[int(len(em) * 0.95) - 1], 1) if len(em) >= 20 else None,
        drift_alerts_total=sum(r["drift_alerts"] for r in rows), tcg_alerts_total=sum(r["tcg_alerts"] for r in rows))
    json.dump(dict(summary=summary, rows=rows), open("real_agent_study_complex.json", "w"), indent=2)
    print("\n=== Complex real multi-agent study ===" + ("   (FAKE MODEL - SELF-TEST ONLY)" if a.fake else ""))
    for k, v in summary.items():
        print(f"{k}: {v}")
    print("\nSaved real_agent_study_complex.json")


if __name__ == "__main__":
    main()
