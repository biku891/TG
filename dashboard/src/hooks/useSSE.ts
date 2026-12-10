import { useEffect, useRef, useState } from "react";
import type { DashboardSnapshot } from "../types";


function buildInitialSnapshot(): DashboardSnapshot {
  return {
    total_calls: 0, total_tokens: 0, total_cost_usd: 0,
    budget_tokens: 0, budget_used_pct: 0, avg_latency_ms: 0,
    avg_roi_score: 0, worst_roi_agent: "", best_roi_agent: "",
    policies_applied: 0, drift_active: false, drift_ratio: 1.0,
    patched_frameworks: [], policy_mode: "balanced",
    spans: [], agent_profiles: [], drift_events: [],
    tokens_by_model: {}, cost_by_model: {},
  };
}

export function useSSE(apiKey?: string) {
  const [snapshot, setSnapshot] = useState<DashboardSnapshot>(buildInitialSnapshot());
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const esRef = useRef<EventSource | null>(null);

  useEffect(() => {
    const es = new EventSource(`/stream`);
    esRef.current = es;

    es.onopen = () => { setConnected(true); setError(null); };

    es.onmessage = (e) => {
      try {
        const msg = JSON.parse(e.data);
        if (msg.type === "snapshot") {
          setSnapshot(msg.data as DashboardSnapshot);
        } else if (msg.type === "span") {
          setSnapshot(prev => ({
            ...prev,
            spans: [msg.data, ...prev.spans].slice(0, 500),
          }));
        }
      } catch { /* ignore parse errors */ }
    };

    es.onerror = () => {
      setConnected(false);
      setError("Connection lost — retrying…");
    };

    return () => { es.close(); };
  }, [apiKey]);

  return { snapshot, connected, error };
}

export async function fetchStats(apiKey?: string): Promise<DashboardSnapshot | null> {
  const headers: Record<string, string> = {};
  if (apiKey) headers["X-TG-API-Key"] = apiKey;
  try {
    const r = await fetch(`/api/stats`, { headers });
    if (!r.ok) return null;
    return await r.json();
  } catch { return null; }
}
