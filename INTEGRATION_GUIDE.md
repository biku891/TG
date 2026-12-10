# Token Governor v2 — Integration Guide

How any developer can install Token Governor and plug it into their project.

---

## 1. Install

```bash
pip install -e "path/to/token_governor"   # from source (local)
# OR once published to PyPI:
pip install token-governor
```

---

## 2. Start the Dashboard

```bash
# Windows
start.bat

# Mac / Linux
python -m token_governor dashboard
```

Open **http://localhost:7788** — the dashboard is now live.

---

## 3. Plug into Your Code

There are three integration styles. Pick the one that fits your project.

---

### Style A — Zero-code Auto-patch (OpenAI / Anthropic / LangChain)

Just import Token Governor **before** your LLM library.
It monkey-patches the SDK automatically — no other changes needed.

```python
import token_governor          # <-- add this one line at the top
import openai

client = openai.OpenAI(api_key="sk-...")
response = client.chat.completions.create(
    model="gpt-4o",
    messages=[{"role": "user", "content": "Hello!"}]
)
# Token Governor already recorded this call — nothing else to do.
```

Same for Anthropic:

```python
import token_governor          # <-- one line
import anthropic

client = anthropic.Anthropic(api_key="sk-ant-...")
msg = client.messages.create(
    model="claude-3-5-sonnet-20241022",
    max_tokens=1024,
    messages=[{"role": "user", "content": "Hello!"}]
)
# Automatically tracked.
```

---

### Style B — Manual `emit()` (any LLM, any framework)

Use this when you call LLMs directly via HTTP, or use a framework
Token Governor doesn't auto-patch.

```python
from token_governor import TokenGovernor

gov = TokenGovernor()

# Your LLM call (whatever it is)
response = your_llm_client.call(prompt="...")

# Then record it manually
gov.emit(
    in_tokens  = 500,          # prompt tokens
    out_tokens = 150,          # completion tokens
    model      = "gpt-4o",    # model name
    framework  = "openai",    # openai | anthropic | langchain | custom
    agent_id   = "my-agent",  # label shown on the Agents tab
    latency_ms = 820,         # how long the call took
    value_hint = 0.8,         # 0.0 (low value) → 1.0 (high value)
)
```

**`emit()` full signature:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `in_tokens` | int | ✅ | Prompt / input token count |
| `out_tokens` | int | ✅ | Completion / output token count |
| `model` | str | ✅ | Model name e.g. `"gpt-4o"` |
| `framework` | str | ✅ | Framework name |
| `agent_id` | str | — | Agent label (default: `"default"`) |
| `task_type` | str | — | `"generation"` / `"embedding"` / `"classification"` |
| `latency_ms` | float | — | End-to-end latency in milliseconds |
| `value_hint` | float | — | Business value 0.0–1.0 (affects ROI score) |
| `metadata` | dict | — | Any extra key/value pairs |

---

### Style C — Multi-agent System

Label each agent separately so the **Agents tab** shows per-agent stats,
ROI rankings, and drift alerts per agent.

```python
from token_governor import TokenGovernor

gov = TokenGovernor()

# Agent 1
gov.emit(in_tokens=800, out_tokens=200, model="gpt-4o",
         framework="openai", agent_id="research-agent", latency_ms=1200)

# Agent 2
gov.emit(in_tokens=300, out_tokens=100, model="claude-3-5-sonnet",
         framework="anthropic", agent_id="summarizer-agent", latency_ms=600)

# Agent 3
gov.emit(in_tokens=150, out_tokens=50, model="gpt-4o-mini",
         framework="openai", agent_id="qa-agent", latency_ms=300)
```

---

## 4. Read Stats Programmatically

```python
from token_governor import TokenGovernor

gov = TokenGovernor()

stats = gov.get_stats()

print(stats["total_calls"])       # number of calls recorded
print(stats["total_tokens"])      # total tokens used
print(stats["total_cost_usd"])    # estimated cost in USD
print(stats["avg_latency_ms"])    # average latency
print(stats["avg_roi_score"])     # average ROI (0.0–1.0)
print(stats["drift_active"])      # True if token spike detected
print(stats["drift_ratio"])       # current vs baseline token ratio
print(stats["best_roi_agent"])    # most efficient agent
print(stats["worst_roi_agent"])   # least efficient agent
print(stats["tokens_by_model"])   # dict: model → token count
print(stats["cost_by_model"])     # dict: model → cost in USD
print(stats["agent_profiles"])    # dict: per-agent full stats
```

---

## 5. Configuration (Optional)

Create a `.env` file in your project root to override defaults:

```env
# Dashboard
TG_DASHBOARD_PORT=7788
TG_DASHBOARD_HOST=0.0.0.0

# Governance mode: conservative | balanced | aggressive
TG_MODE=balanced

# Token budget (alerts when exceeded)
TG_BUDGET_TOKENS=1000000

# Disable auto-patching (use manual emit instead)
TG_AUTO_PATCH=false

# Log level: debug | info | warning | error
TG_LOG_LEVEL=info
```

Or pass settings in code:

```python
from token_governor import TokenGovernor, Settings

gov = TokenGovernor(settings=Settings(
    dashboard_port=8080,
    mode="conservative",
    budget_tokens=500_000,
))
```

---

## 6. Quick Test

Run this to populate the dashboard with 50 simulated calls
(including a drift spike):

```bash
python test_dashboard.py
```

---

## 7. What Shows on the Dashboard

| Tab | What you see |
|-----|-------------|
| **Overview** | Total calls, tokens, cost, latency — live counters |
| **Traces** | Every individual LLM call with tokens, cost, ROI, latency |
| **Agents** | Per-agent breakdown — token usage, cost, ROI score, ranking |
| **Settings** | Governance mode, budget limits, drift thresholds |

---

## 8. Framework Support

| Framework | Auto-patch | Manual emit |
|-----------|-----------|-------------|
| OpenAI SDK | ✅ | ✅ |
| Anthropic SDK | ✅ | ✅ |
| LangChain | ✅ | ✅ |
| Any other | ❌ | ✅ |

---

## 9. Minimal Working Example (copy-paste)

```python
# install: pip install token-governor
from token_governor import TokenGovernor

gov = TokenGovernor()
gov.emit(
    in_tokens=500,
    out_tokens=150,
    model="gpt-4o",
    framework="openai",
    agent_id="my-agent",
    latency_ms=800,
)

stats = gov.get_stats()
print(f"Cost so far: ${stats['total_cost_usd']:.4f}")
print(f"Drift active: {stats['drift_active']}")
```

Open **http://localhost:7788** to see it on the dashboard.
