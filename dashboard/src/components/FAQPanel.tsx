import { useState } from "react";
import type { ReactNode } from "react";
import { ChevronRight, ChevronDown } from "lucide-react";
import { clsx } from "clsx";

interface FAQItem {
  q: string;
  a: string | ReactNode;
  tag?: string;
}

const faqs: FAQItem[] = [
  // ── Getting Started ──────────────────────────────────────────────────────
  {
    tag: "Getting Started",
    q: "What is Token Governor and why should I use it?",
    a: (
      <>
        Token Governor is a lightweight observability and control layer for LLM-based applications. It sits between your code and your LLM calls and gives you:
        <ul className="mt-2 space-y-1 list-disc list-inside text-gray-300">
          <li><strong className="text-white">Drift detection</strong> — alerts when token usage shifts unexpectedly</li>
          <li><strong className="text-white">Zombie detection</strong> — kills agents that stop making progress</li>
          <li><strong className="text-white">Budget pools</strong> — hard token caps per agent group or project</li>
          <li><strong className="text-white">Token Causality Graph (TCG)</strong> — shows how upstream agents amplify downstream costs</li>
          <li><strong className="text-white">Model router</strong> — recommends cheaper models when ROI is low</li>
        </ul>
        <p className="mt-2">You get all of this with ~5 lines of integration code and no external service dependencies.</p>
      </>
    ),
  },
  {
    tag: "Getting Started",
    q: "How do I add Token Governor to my existing code?",
    a: (
      <>
        <p>Three steps:</p>
        <pre className="mt-2 bg-gray-950 rounded-lg p-3 text-xs text-green-400 overflow-x-auto">{`from token_governor import TokenGovernor, GovernorSettings

gov = TokenGovernor(settings=GovernorSettings(
    budget_tokens=100_000,
    enable_tcg=True,
))
gov.start_dashboard()   # opens the UI at http://localhost:7788

# Around each LLM call:
call_id = gov.emit(
    agent_id="my-agent",
    in_tokens=prompt_tokens,
    out_tokens=completion_tokens,
    model="gpt-4o-mini",
    latency_ms=elapsed_ms,
    value_hint=0.8,          # 0–1: how valuable was this call?
    caused_by=parent_call_id # optional: for TCG causality tracking
)`}</pre>
      </>
    ),
  },
  {
    tag: "Getting Started",
    q: "What is value_hint and why does it matter?",
    a: (
      <>
        <p><code className="text-green-400 text-xs">value_hint</code> is a 0–1 float you supply to tell the governor how valuable the output of a call was relative to its cost.</p>
        <ul className="mt-2 space-y-1 list-disc list-inside text-gray-300">
          <li><strong className="text-white">1.0</strong> — the output was highly valuable (a successful customer query, a shipped PR)</li>
          <li><strong className="text-white">0.5</strong> — neutral or uncertain</li>
          <li><strong className="text-white">0.1</strong> — low-value output (boilerplate, retried failure, ignored result)</li>
        </ul>
        <p className="mt-2">The governor uses this to compute ROI scores, decide whether to <em>downgrade</em> the model, and populate the Policy column. Without it, policy actions never fire and the Policy column stays blank.</p>
      </>
    ),
  },

  // ── Dashboard Tabs ───────────────────────────────────────────────────────
  {
    tag: "Dashboard Tabs",
    q: "What does each tab show?",
    a: (
      <div className="space-y-2">
        {[
          ["Overview", "High-level KPIs: total tokens, cost, budget %, active agents, ROI trend, top models by cost."],
          ["Traces", "Every individual LLM call as a tree. Click to see tokens, latency, model, policy actions taken."],
          ["Agents", "Per-agent aggregates: call count, total tokens, avg latency, drift status, zombie status."],
          ["Drift", "Alerts when an agent's token usage moves outside its baseline (rolling average ± threshold)."],
          ["Pools", "Named budget buckets shared across agents. Shows exhausted / throttling state. Requires gov.create_pool() in code."],
          ["Zombies", "Agents that have stopped making measurable progress. Requires zombie detection to be enabled in Settings."],
          ["Outcomes", "Business results linked to LLM calls: ROI ratios, resolved vs pending. Requires gov.record_outcome() in code."],
          ["Router", "Model recommendations: which model the governor suggested and why. Requires gov.recommend_model() in code."],
          ["Alerts", "Full history of all alerts: cost spikes, amplification, zombie kills, budget exhaustion."],
          ["Graph (TCG)", "Token Causality Graph: which agents are amplifying which downstream agents, with amplification ratio colour-coded."],
          ["FAQ", "You are here."],
          ["Settings", "Live-edit all governor settings without restarting: budget, thresholds, TCG, zombie params."],
        ].map(([tab, desc]) => (
          <div key={tab} className="flex gap-2">
            <span className="text-purple-400 font-mono text-xs whitespace-nowrap pt-0.5">{tab}</span>
            <span className="text-gray-300 text-sm">{desc}</span>
          </div>
        ))}
      </div>
    ),
  },
  {
    tag: "Dashboard Tabs",
    q: "Why are Pools, Outcomes, or Router tabs empty?",
    a: (
      <>
        <p>These tabs require explicit API calls that you must make in your code:</p>
        <pre className="mt-2 bg-gray-950 rounded-lg p-3 text-xs text-green-400 overflow-x-auto">{`# Pools tab — create and register agents to pools
gov.create_pool("search-pool", budget_tokens=50_000)
gov.register_to_pool("my-agent", "search-pool")

# Outcomes tab — record a business result for a call
gov.record_outcome(call_id, value=0.9, label="query resolved")

# Router tab — ask for a model recommendation
model = gov.recommend_model(task_type="summarise", budget_tokens=2000)`}</pre>
        <p className="mt-2">Alternatively, run <code className="text-green-400 text-xs">python benchmark_suite.py</code> which seeds all tabs automatically.</p>
      </>
    ),
  },

  // ── Latency & Policy ─────────────────────────────────────────────────────
  {
    tag: "Latency & Policy",
    q: "Why does the Latency column show 0 ms?",
    a: (
      <>
        <p>Latency is only non-zero when you pass <code className="text-green-400 text-xs">latency_ms</code> to <code className="text-green-400 text-xs">gov.emit()</code>:</p>
        <pre className="mt-2 bg-gray-950 rounded-lg p-3 text-xs text-green-400 overflow-x-auto">{`import time
t0 = time.time()
response = client.chat.completions.create(...)
latency_ms = (time.time() - t0) * 1000

gov.emit(..., latency_ms=latency_ms)`}</pre>
        <p className="mt-2">The benchmark suite uses synthetic tokens with no real HTTP calls, so latency is simulated. In production, measure the wall-clock time around your actual LLM call.</p>
      </>
    ),
  },
  {
    tag: "Latency & Policy",
    q: "Why is the Policy column always blank?",
    a: (
      <>
        <p>Policy actions fire when ROI is below the configured threshold. ROI requires <code className="text-green-400 text-xs">value_hint</code> to be passed. Without it, the governor has no signal and no policy fires.</p>
        <p className="mt-2">Pass <code className="text-green-400 text-xs">value_hint</code> in every <code className="text-green-400 text-xs">gov.emit()</code> call. Policy actions you will then see include:</p>
        <ul className="mt-1 space-y-1 list-disc list-inside text-gray-300 text-sm">
          <li><strong className="text-white">downgrade</strong> — switched to a cheaper model (ROI low)</li>
          <li><strong className="text-white">throttle</strong> — rate limited (pool near exhaustion)</li>
          <li><strong className="text-white">warn</strong> — flagged but allowed (budget approaching)</li>
          <li><strong className="text-white">block</strong> — call rejected (budget fully exhausted)</li>
        </ul>
      </>
    ),
  },

  // ── TCG ─────────────────────────────────────────────────────────────────
  {
    tag: "Token Causality Graph",
    q: "What is the Token Causality Graph (TCG)?",
    a: (
      <>
        <p>The TCG tracks how one agent's output tokens cause another agent to consume more tokens downstream. The key metric is the <strong className="text-white">amplification ratio</strong>:</p>
        <pre className="mt-2 bg-gray-950 rounded-lg p-3 text-xs text-green-400 overflow-x-auto">{`amplification_ratio = downstream_tokens / upstream_out_tokens`}</pre>
        <p className="mt-2">An 8× ratio means: for every token Agent A outputs, Agent B uses 8 tokens. When this exceeds your threshold (default 5×), an <strong className="text-white">AmplificationAlert</strong> fires.</p>
        <p className="mt-2">Colour coding on the Graph tab:</p>
        <ul className="mt-1 space-y-1 list-disc list-inside text-sm">
          <li><span className="text-green-400">Green</span> — ratio &lt;3× (healthy)</li>
          <li><span className="text-yellow-400">Yellow</span> — ratio 3–6× (watch)</li>
          <li><span className="text-red-400">Red</span> — ratio ≥6× (alert)</li>
        </ul>
      </>
    ),
  },
  {
    tag: "Token Causality Graph",
    q: "How do I make the Graph tab show data?",
    a: (
      <>
        <p>Pass <code className="text-green-400 text-xs">caused_by=parent_call_id</code> when emitting from a downstream agent:</p>
        <pre className="mt-2 bg-gray-950 rounded-lg p-3 text-xs text-green-400 overflow-x-auto">{`# Step 1: Planner runs first
planner_id = gov.emit(agent_id="planner", in_tokens=100, out_tokens=200, ...)

# Step 2: Researcher is CAUSED BY the planner's output
researcher_id = gov.emit(
    agent_id="researcher",
    in_tokens=1500,
    out_tokens=800,
    caused_by=planner_id,   # <-- this is the key
    ...
)`}</pre>
        <p className="mt-2">Or run the standalone demo: <code className="text-green-400 text-xs">python test_tcg_live.py</code></p>
      </>
    ),
  },

  // ── LangChain / Integrations ─────────────────────────────────────────────
  {
    tag: "Integrations",
    q: "How do I integrate with LangChain?",
    a: (
      <>
        <p>Subclass <code className="text-green-400 text-xs">BaseCallbackHandler</code> and call <code className="text-green-400 text-xs">gov.emit()</code> inside <code className="text-green-400 text-xs">on_llm_end</code>:</p>
        <pre className="mt-2 bg-gray-950 rounded-lg p-3 text-xs text-green-400 overflow-x-auto">{`from langchain.callbacks.base import BaseCallbackHandler
import time

class GovCallback(BaseCallbackHandler):
    def __init__(self, gov, agent_id):
        self.gov = gov
        self.agent_id = agent_id
        self._t0 = None

    def on_llm_start(self, *args, **kwargs):
        self._t0 = time.time()

    def on_llm_end(self, response, **kwargs):
        usage = response.generations[0][0].message.usage_metadata
        self.gov.emit(
            agent_id=self.agent_id,
            in_tokens=usage["input_tokens"],
            out_tokens=usage["output_tokens"],
            model="phi3:mini",
            latency_ms=(time.time() - self._t0) * 1000,
            value_hint=0.8,
        )

# Then attach it:
llm = ChatOllama(model="phi3:mini",
                 callbacks=[GovCallback(gov, "my-agent")])`}</pre>
      </>
    ),
  },
  {
    tag: "Integrations",
    q: "Which models are supported?",
    a: (
      <>
        <p>Token Governor is model-agnostic — it works with any LLM as long as you pass token counts to <code className="text-green-400 text-xs">gov.emit()</code>. Tested configurations include:</p>
        <ul className="mt-2 space-y-1 list-disc list-inside text-gray-300 text-sm">
          <li><strong className="text-white">Local (Ollama)</strong> — phi3:mini, qwen2.5:7b, llama3.2, mistral</li>
          <li><strong className="text-white">OpenAI</strong> — gpt-4o, gpt-4o-mini, o1-mini</li>
          <li><strong className="text-white">Anthropic</strong> — claude-3-5-haiku, claude-3-5-sonnet</li>
          <li><strong className="text-white">Azure / Bedrock / Vertex</strong> — any that return token usage metadata</li>
        </ul>
      </>
    ),
  },

  // ── Settings ─────────────────────────────────────────────────────────────
  {
    tag: "Settings",
    q: "Can I configure Token Governor without changing code?",
    a: (
      <>
        <p>Yes — open the <strong className="text-white">Settings</strong> tab in this dashboard. Changes apply live without restarting:</p>
        <ul className="mt-2 space-y-1 list-disc list-inside text-gray-300 text-sm">
          <li>Total budget (tokens and USD cost limit)</li>
          <li>Policy mode: observe / warn / enforce</li>
          <li>Drift sensitivity and rolling window</li>
          <li>Zombie detection timeout</li>
          <li>TCG on/off and amplification threshold</li>
          <li>Model downgrade list</li>
        </ul>
        <p className="mt-2">Settings are also accessible via the REST API: <code className="text-green-400 text-xs">GET/POST /api/settings</code></p>
      </>
    ),
  },
  {
    tag: "Settings",
    q: "What is the difference between observe, warn, and enforce policy modes?",
    a: (
      <>
        <ul className="space-y-2">
          <li><strong className="text-white">observe</strong> — tokens and costs are tracked and shown in the dashboard, but no action is ever taken. Use this while getting familiar with your baselines.</li>
          <li><strong className="text-white">warn</strong> — alerts fire (shown in the Alerts tab and dashboard) but calls are never blocked or throttled. Good for production while tuning thresholds.</li>
          <li><strong className="text-white">enforce</strong> — policy actions fire: budget-exhausted calls are blocked, low-ROI calls are downgraded to a cheaper model, and throttling activates when pools are near exhaustion.</li>
        </ul>
      </>
    ),
  },

  // ── Running & Benchmarking ───────────────────────────────────────────────
  {
    tag: "Running & Benchmarking",
    q: "How do I run the benchmark to see all dashboard features?",
    a: (
      <>
        <pre className="bg-gray-950 rounded-lg p-3 text-xs text-green-400 overflow-x-auto">{`# 1. Start the governor / dashboard (in one terminal)
python -c "
from token_governor import TokenGovernor, GovernorSettings
gov = TokenGovernor(settings=GovernorSettings(budget_tokens=1_000_000))
gov.start_dashboard()
import time; time.sleep(3600)
"

# 2. Run the full benchmark (in another terminal)
python benchmark_suite.py

# 3. See the Graph tab with causality data
python test_tcg_live.py

# 4. See parallel agents interleaving on the Traces tab
python parallel_demo.py`}</pre>
      </>
    ),
  },
  {
    tag: "Running & Benchmarking",
    q: "Why don't I see TCG data when I run the benchmark?",
    a: (
      <p>The benchmark uses synthetic tokens and never passes <code className="text-green-400 text-xs">caused_by</code>, so no edges are created in the graph. Run <code className="text-green-400 text-xs">python test_tcg_live.py</code> instead — it explicitly chains agents with <code className="text-green-400 text-xs">caused_by</code> and triggers amplification alerts you can see on the Graph tab.</p>
    ),
  },
];

const tagColors: Record<string, string> = {
  "Getting Started":        "bg-blue-900/40 text-blue-300 border border-blue-700/40",
  "Dashboard Tabs":         "bg-purple-900/40 text-purple-300 border border-purple-700/40",
  "Latency & Policy":       "bg-yellow-900/40 text-yellow-300 border border-yellow-700/40",
  "Token Causality Graph":  "bg-green-900/40 text-green-300 border border-green-700/40",
  "Integrations":           "bg-orange-900/40 text-orange-300 border border-orange-700/40",
  "Settings":               "bg-teal-900/40 text-teal-300 border border-teal-700/40",
  "Running & Benchmarking": "bg-pink-900/40 text-pink-300 border border-pink-700/40",
};

const allTags = Array.from(new Set(faqs.map(f => f.tag).filter(Boolean))) as string[];

export function FAQPanel() {
  const [openIndex, setOpenIndex] = useState<number | null>(null);
  const [activeTag, setActiveTag] = useState<string | null>(null);

  const filtered = activeTag ? faqs.filter(f => f.tag === activeTag) : faqs;

  return (
    <div className="p-6 max-w-3xl mx-auto space-y-6">
      {/* Header */}
      <div>
        <h2 className="text-lg font-semibold text-white">Frequently Asked Questions</h2>
        <p className="text-sm text-gray-400 mt-1">
          Everything you should know before using Token Governor in production.
        </p>
      </div>

      {/* Tag filter */}
      <div className="flex flex-wrap gap-2">
        <button
          onClick={() => { setActiveTag(null); setOpenIndex(null); }}
          className={clsx(
            "px-3 py-1 rounded-full text-xs font-medium transition-colors",
            activeTag === null
              ? "bg-gray-100 text-gray-900"
              : "bg-gray-800 text-gray-400 hover:bg-gray-700 hover:text-white"
          )}
        >
          All
        </button>
        {allTags.map(tag => (
          <button
            key={tag}
            onClick={() => { setActiveTag(t => t === tag ? null : tag); setOpenIndex(null); }}
            className={clsx(
              "px-3 py-1 rounded-full text-xs font-medium transition-colors",
              activeTag === tag
                ? "bg-gray-100 text-gray-900"
                : "bg-gray-800 text-gray-400 hover:bg-gray-700 hover:text-white"
            )}
          >
            {tag}
          </button>
        ))}
      </div>

      {/* FAQ list */}
      <div className="space-y-2">
        {filtered.map((item) => {
          // Use a stable key based on content (not filtered index)
          const globalIndex = faqs.indexOf(item);
          const isOpen = openIndex === globalIndex;

          return (
            <div
              key={globalIndex}
              className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden"
            >
              <button
                className="w-full flex items-start gap-3 px-5 py-4 text-left hover:bg-gray-800/60 transition-colors"
                onClick={() => setOpenIndex(isOpen ? null : globalIndex)}
              >
                <span className="mt-0.5 text-gray-500 flex-shrink-0">
                  {isOpen
                    ? <ChevronDown className="w-4 h-4" />
                    : <ChevronRight className="w-4 h-4" />
                  }
                </span>
                <span className="flex-1 min-w-0">
                  <span className="text-sm font-medium text-white">{item.q}</span>
                  {item.tag && (
                    <span className={clsx(
                      "ml-2 px-2 py-0.5 rounded text-[10px] font-medium align-middle",
                      tagColors[item.tag] ?? "bg-gray-800 text-gray-400"
                    )}>
                      {item.tag}
                    </span>
                  )}
                </span>
              </button>

              {isOpen && (
                <div className="px-5 pb-5 pt-1 text-sm text-gray-300 border-t border-gray-800 leading-relaxed">
                  {item.a}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Footer */}
      <p className="text-xs text-gray-600 text-center pt-2">
        Still have questions? Check <code className="text-gray-500">README.md</code> or open an issue on GitHub.
      </p>
    </div>
  );
}
