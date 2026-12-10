# Token Governor v2.0

Enterprise-grade **autonomous token governance** for LLM agents.

The first tool that **actively governs** token usage — not just observes it.

## Install

```bash
pip install token-governor
```

## Usage

```python
import token_governor  # auto-patches all installed LLM frameworks

# That's it. All your LLM calls are now governed.
```

## Dashboard

```bash
token-governor dashboard
# → http://localhost:7788
```

## Features

- **7 Autonomous Policies** — budget reroute, context pruning, model downgrade, quality guard, tool routing, cache injection, memory compression
- **Token ROI Score** — value per kilotoken, per agent
- **Agent Fingerprinting** — auto-detects RAG, ReAct, writer-critic, and 7 more patterns
- **Drift Detection** — fires alerts when any call spikes >2.5x baseline
- **SQLite + Postgres** persistence with WAL mode
- **Prometheus /metrics** endpoint
- **API key auth** for dashboard and SSE stream
- **Structured JSON logging** via structlog
- **12 frameworks** auto-patched: anthropic, openai, langchain, crewai, llama_index, dspy, google, groq, mistral, autogen, haystack, cohere

## Configuration

All settings via environment variables (`TG_` prefix). See `.env.example`.

```bash
TG_POLICY_MODE=aggressive      # aggressive | balanced | quality | observer
TG_BUDGET_TOKENS=100000        # 0 = unlimited
TG_API_KEY=your-secret-key
TG_DATABASE_URL=postgresql+asyncpg://user:pass@localhost/tg
```
