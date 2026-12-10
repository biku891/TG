"""
Token Governor demo server: one page, two modes.

  LIVE    runs the real LangGraph agent team with the model you pick (Ollama).
          Token Governor can be switched on or off to show the difference.
  REPLAY  plays back the calls recorded from a real run, through your running Token Governor
          server, so the Token Governor dashboard moves too. Fast and repeatable.

Start:   python demo_server.py            then open  http://127.0.0.1:8765
Needs:   real_agent_study.py and real_agent_study_complex.py in the same folder (or on the path),
         the Token Governor server running (Token Limit 0), Ollama running for LIVE mode,
         and demo_replay_data.json (recorded run, included) for REPLAY mode.
         If real_agent_study_complex.json exists next to this file it is used for REPLAY instead.
Options: --port 8765   --fake (scripted model for a plumbing test only; the page shows a TEST badge)
"""
import argparse, json, os, queue, re, sys, threading, time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import real_agent_study as rs
import real_agent_study_complex as C

TG_BASE, OLLAMA_BASE = rs.TG_BASE, rs.OLLAMA_BASE
MODELS = ["qwen2.5:7b", "qwen2.5:14b", "phi3:mini"]      # add a model later by adding one line here
ARGS = None


class UserStopped(Exception):
    pass


# ───────────────────────────── helpers ─────────────────────────────
def replay_file():
    for name in ("demo_replay_data.json", "real_agent_study_complex.json"):
        p = os.path.join(HERE, name)
        if os.path.exists(p):
            d = json.load(open(p))
            if d["rows"] and d["rows"][0]["ungoverned"].get("trace"):
                return name, d
    return None, None


def installed_models():
    try:
        tags = requests.get(f"{OLLAMA_BASE}/api/tags", timeout=3).json().get("models", [])
        return {m["name"] for m in tags}
    except Exception:
        return None


def tg_up():
    try:
        return requests.get(f"{TG_BASE}/api/stats", timeout=3).ok
    except Exception:
        return False


def kill_reason(agent_id):
    """Token Governor's own explanation for why it stopped this agent."""
    try:
        for a in reversed(requests.get(f"{TG_BASE}/api/zombies", timeout=5).json()):
            if a.get("agent_id") == agent_id:
                m = re.search(r"Reason: (.*)", a.get("postmortem", ""))
                return m.group(1).strip() if m else ""
    except Exception:
        pass
    return ""


class AlertWatcher:
    """Reports new drift and causality alerts for this run's agent ids."""
    def __init__(self, prefix, emit):
        self.prefix, self.emit, self.d, self.t = prefix, emit, 0, 0

    def check(self):
        try:
            st = requests.get(f"{TG_BASE}/api/stats", timeout=5).json()
            ev = [e for e in st.get("drift_events", []) if str(e.get("agent_id", "")).startswith(self.prefix)]
            for e in ev[self.d:]:
                r = float(e.get("actual_tokens", 0)) / max(float(e.get("baseline_tokens", 1)), 1.0)
                if r >= 2.0:   # only show clearly large jumps
                    self.emit({"type": "alert", "kind": "drift", "agent": str(e["agent_id"]).split("-")[-1],
                               "ratio": round(r, 1)})
            self.d = len(ev)
            tc = requests.get(f"{TG_BASE}/api/tcg", timeout=5).json()
            al = [a for a in tc.get("alerts", []) if str(a.get("upstream_agent", "")).startswith(self.prefix)
                  or str(a.get("downstream_agent", "")).startswith(self.prefix)]
            for a in al[self.t:]:
                self.emit({"type": "alert", "kind": "tcg", "agent": str(a.get("downstream_agent", "")).split("-")[-1],
                           "ratio": round(float(a.get("ratio", 0)), 1)})
            self.t = len(al)
        except Exception:
            pass


# ───────────────────────────── live mode ─────────────────────────────
class DemoCallback(C.DeskCallback):
    def __init__(self, prefix, governed, cap, model, emit, abort):
        super().__init__(prefix, governed, cap, model)
        self.emit, self.abort = emit, abort
        self.watch = AlertWatcher(prefix, emit)
        self.demo_lock = threading.Lock()   # keeps call numbers in order when workers run in parallel

    def on_llm_end(self, response, *, run_id, **kw):
        if self.abort.is_set():
            raise UserStopped()
        with self.demo_lock:
            try:
                super().on_llm_end(response, run_id=run_id, **kw)
            finally:
                with self.lock:
                    c, n = self.trace[-1], self.calls
                    tot = self.tin + self.tout
                self.emit({"type": "call", "n": n, "agent": c["agent"], "tin": c["tin"], "tout": c["tout"],
                           "total": tot, "text": c["text"][:160], "full": c["text"]})
        if self.governed:
            self.watch.check()


def run_live(brief_id, model, tg_on, cap, emit, abort):
    brief = C.build_briefs(40)[brief_id]
    prefix = "demo" + datetime.now().strftime("%H%M%S") + ("L" if tg_on else "N")
    llm = C.FakeChat() if ARGS.fake else rs.OllamaChat(model=model, num_predict=350)
    cb = DemoCallback(prefix, tg_on, cap, model, emit, abort)
    desk = C.build_desk(llm, C.FxService())
    n = len(brief["items"])
    init = C.DState(brief=brief["text"], items=[it["q"] for it in brief["items"]], instructions="", pending=list(range(n)),
                    answers={}, histories={}, report="", feedback="", feedback_log=[], rounds=0, approved=False)
    emit({"type": "start", "mode": "live", "model": model, "tg_on": tg_on, "cap": cap, "brief": brief["text"]})
    t0, outcome = time.time(), "finished"
    try:
        desk.invoke(init, config={"callbacks": [cb], "recursion_limit": 800})
    except C.TGKilled:
        outcome = "killed"
    except C.CapReached:
        outcome = "capped"
    except UserStopped:
        outcome = "stopped"
    except Exception as e:
        s = repr(e)
        outcome = "killed" if "TGKilled" in s else "capped" if "CapReached" in s else "stopped" if "UserStopped" in s else "error"
        if outcome == "error":
            emit({"type": "error", "message": s[:300]})
    tot = cb.tin + cb.tout
    killed, reason = None, ""
    if cb.stopped is not None and isinstance(cb.stopped, C.TGKilled):
        killed = str(cb.stopped.args[0]).split("-")[-1]
        reason = kill_reason(str(cb.stopped.args[0]))
    if outcome == "killed":
        emit({"type": "kill", "agent": killed, "n": cb.calls, "tokens_used": tot, "saved": None, "total": None, "reason": reason})
    emit({"type": "done", "mode": "live", "outcome": outcome, "calls": cb.calls, "tokens": tot,
          "seconds": round(time.time() - t0, 1), "cap": cap, "tg_on": tg_on, "killed_agent": killed})


# ───────────────────────────── replay mode ─────────────────────────────
def run_replay(brief_idx, speed, emit, abort):
    name, data = replay_file()
    row = data["rows"][brief_idx]
    trace = row["ungoverned"]["trace"]
    model = data["summary"].get("model", "recorded")
    total = sum(c["tin"] + c["tout"] for c in trace)
    prefix = "demo" + datetime.now().strftime("%H%M%S") + "R"
    watch = AlertWatcher(prefix, emit)
    emit({"type": "start", "mode": "replay", "model": model, "tg_on": True, "cap": len(trace),
          "brief": C.build_briefs(40)[row["brief"]]["text"], "recorded_calls": len(trace), "recorded_tokens": total,
          "recorded_at": data["summary"].get("run_at", "")[:10]})
    cnt, last, used, killed, t0 = {}, {}, 0, None, time.time()
    for i, c in enumerate(trace):
        if abort.is_set():
            break
        agent = c["agent"]
        role = re.sub(r"\d+$", "", agent)
        aid = f"{prefix}-{agent}"
        payload = {"agent_id": aid, "in_tokens": c["tin"], "out_tokens": c["tout"], "model": model, "task_type": "demo-replay",
                   "framework": "langgraph", "latency_ms": 0.0, "value_hint": 0.5, "metadata": {"output_text": c["text"]}}
        if last.get(C.PARENT.get(role, "")):
            payload["caused_by"] = last[C.PARENT[role]]
        try:
            cid = requests.post(f"{TG_BASE}/api/emit", json=payload, timeout=10).json().get("call_id", "")
            if cid:
                last[role] = cid
        except Exception:
            pass
        used += c["tin"] + c["tout"]
        cnt[aid] = cnt.get(aid, 0) + 1
        emit({"type": "call", "n": i + 1, "agent": agent, "tin": c["tin"], "tout": c["tout"], "total": used, "text": c["text"][:160]})
        watch.check()
        if cnt[aid] >= 8:
            try:
                if requests.get(f"{TG_BASE}/api/zombie/{aid}", timeout=5).json().get("killed", False):
                    killed = agent
                    break
            except Exception:
                pass
        time.sleep(0.35 / speed)
    saved = (total - used) if killed else 0
    if killed:
        emit({"type": "kill", "agent": killed, "n": i + 1, "tokens_used": used, "saved": saved, "total": total,
              "calls_total": len(trace), "reason": kill_reason(f"{prefix}-{killed}")})
    emit({"type": "done", "mode": "replay", "outcome": "killed" if killed else "finished", "calls": i + 1, "tokens": used,
          "total_tokens": total, "total_calls": len(trace), "saved": saved, "seconds": round(time.time() - t0, 1),
          "killed_agent": killed, "tg_on": True})


# ───────────────────────────── http ─────────────────────────────
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path in ("/", "/index.html"):
            b = open(os.path.join(HERE, "demo_index.html"), "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif u.path == "/api/state":
            inst = installed_models()
            name, data = replay_file()
            briefs = C.build_briefs(40)
            self._json({
                "models": [{"name": m, "installed": (inst is None) or any(x == m or x.startswith(m + ":") or x.split(":latest")[0] == m for x in inst)} for m in MODELS],
                "ollama_up": inst is not None, "tg_up": tg_up(), "tg_dashboard": TG_BASE, "test_mode": bool(ARGS.fake),
                "live_briefs": [{"id": b["id"], "items": [it["q"] for it in b["items"]]} for b in briefs[:8]],
                "replay": None if not data else {
                    "note": data["summary"].get("note", ""), "file": name, "model": data["summary"]["model"], "date": data["summary"]["run_at"][:10],
                    "briefs": [{"idx": i, "id": r["brief"], "calls": len(r["ungoverned"]["trace"]),
                                "outcome": r["ungoverned"]["outcome"],
                                "tokens": sum(c["tin"] + c["tout"] for c in r["ungoverned"]["trace"]),
                                "items": [it["q"] for it in briefs[r["brief"]]["items"]]} for i, r in enumerate(data["rows"])]}})
        elif u.path == "/run":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            qu, abort = queue.Queue(), threading.Event()

            log = []

            def put(ev):
                log.append(ev)
                qu.put(ev)

            def save():
                try:
                    d = os.path.join(HERE, "demo_runs")
                    os.makedirs(d, exist_ok=True)
                    nm = f"{q.get('mode', 'live')}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
                    json.dump({"params": q, "test_mode": bool(ARGS.fake), "events": log}, open(os.path.join(d, nm), "w"), indent=1)
                    print("saved", os.path.join(d, nm))
                except Exception as e:
                    print("save failed", e)

            def worker():
                try:
                    if q.get("mode") == "replay":
                        run_replay(int(q.get("brief", 0)), float(q.get("speed", 1)), put, abort)
                    else:
                        run_live(int(q.get("brief", 0)), q.get("model", MODELS[0]), q.get("tg", "1") == "1", int(q.get("cap", 100)), put, abort)
                except Exception as e:
                    put({"type": "error", "message": repr(e)[:300]})
                    put({"type": "done", "outcome": "error", "calls": 0, "tokens": 0})
                finally:
                    save()
                    qu.put(None)
            threading.Thread(target=worker, daemon=True).start()
            try:
                while True:
                    try:
                        ev = qu.get(timeout=15)
                    except queue.Empty:
                        self.wfile.write(b": keep-alive\n\n")
                        self.wfile.flush()
                        continue
                    if ev is None:
                        break
                    self.wfile.write(("data: " + json.dumps(ev) + "\n\n").encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                abort.set()
        else:
            self._json({"error": "not found"}, 404)


def main():
    global ARGS
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--fake", action="store_true", help="scripted model for a plumbing test only")
    ARGS = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", ARGS.port), H)
    rs.build_workspace()
    print(f"Demo running at http://127.0.0.1:{ARGS.port}   (Token Governor expected at {TG_BASE})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
