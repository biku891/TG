import { useEffect, useState, useCallback } from "react";

interface Edge {
  upstream_agent: string;
  downstream_agent: string;
  call_count: number;
  amplification_ratio: number;
  cascade_cost_tokens: number;
  total_upstream_out_tokens: number;
  total_downstream_tokens: number;
}

interface TCGSummary {
  total_edges: number;
  top_amplifier_agent: string | null;
  max_amplification_ratio: number;
  total_cascade_cost_tokens: number;
}

interface TCGAlert {
  upstream_agent: string;
  downstream_agent: string;
  amplification_ratio: number;
  cascade_cost_tokens: number;
}

interface TCGData {
  edges: Edge[];
  summary: TCGSummary;
  alerts: TCGAlert[];
}

function ratioColor(ratio: number): string {
  if (ratio >= 6)  return "text-red-400";
  if (ratio >= 3)  return "text-yellow-400";
  return "text-green-400";
}

function RatioBar({ ratio, max }: { ratio: number; max: number }) {
  const pct = max > 0 ? Math.min(100, (ratio / max) * 100) : 0;
  const color = ratio >= 6 ? "bg-red-500" : ratio >= 3 ? "bg-yellow-500" : "bg-green-500";
  return (
    <div className="flex items-center gap-2">
      <div className="flex-1 bg-white/10 rounded-full h-1.5">
        <div className={`${color} h-1.5 rounded-full transition-all`} style={{ width: `${pct}%` }} />
      </div>
      <span className={`text-xs font-mono w-10 text-right ${ratioColor(ratio)}`}>{ratio.toFixed(1)}×</span>
    </div>
  );
}

export function TCGPanel() {
  const [data, setData] = useState<TCGData | null>(null);
  const [offline, setOffline] = useState(false);

  const load = useCallback(() => {
    fetch("/api/tcg")
      .then(r => r.json())
      .then(d => { setData(d); setOffline(false); })
      .catch(() => setOffline(true));
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(load, 2000);
    return () => clearInterval(id);
  }, [load]);

  if (offline) return (
    <div className="p-10 flex flex-col items-center justify-center gap-4 text-center">
      <div className="w-12 h-12 rounded-full bg-yellow-500/10 border border-yellow-500/30 flex items-center justify-center text-2xl">⏳</div>
      <div>
        <p className="text-white/70 font-medium text-sm">Waiting for backend</p>
        <p className="text-white/30 text-xs mt-1">Start the governor to see TCG data</p>
      </div>
      <pre className="bg-white/5 border border-white/10 rounded-lg px-4 py-2 text-xs text-green-400 text-left">
        python -m token_governor dashboard
      </pre>
      <p className="text-white/20 text-xs">Retrying every 2 seconds…</p>
    </div>
  );

  if (!data) return (
    <div className="p-6 text-white/40 text-sm">Loading TCG data…</div>
  );

  const maxRatio = data.edges.length > 0
    ? Math.max(...data.edges.map(e => e.amplification_ratio))
    : 1;

  return (
    <div className="p-4 space-y-4">

      {/* Header */}
      <div>
        <h2 className="text-white font-semibold text-sm">Token Causality Graph</h2>
        <p className="text-white/40 text-xs mt-0.5">
          Tracks how much each agent's output amplifies downstream token usage
        </p>
      </div>

      {/* Summary cards */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[
          { label: "Causal Edges",       value: data.summary.total_edges },
          { label: "Top Amplifier",      value: data.summary.top_amplifier_agent ?? "—" },
          { label: "Max Ratio",          value: data.summary.max_amplification_ratio > 0 ? `${data.summary.max_amplification_ratio.toFixed(1)}×` : "—" },
          { label: "Cascade Cost",       value: `${data.summary.total_cascade_cost_tokens.toLocaleString()} tok` },
        ].map(c => (
          <div key={c.label} className="bg-white/5 rounded-lg p-3 border border-white/10">
            <div className="text-white/40 text-xs">{c.label}</div>
            <div className="text-white font-semibold text-sm mt-1 truncate">{String(c.value)}</div>
          </div>
        ))}
      </div>

      {/* Active alerts */}
      {data.alerts.length > 0 && (
        <div className="space-y-2">
          <h3 className="text-white/60 text-xs font-medium uppercase tracking-wider">
            🚨 Amplification Alerts ({data.alerts.length})
          </h3>
          {data.alerts.map((a, i) => (
            <div key={i} className="bg-red-500/10 border border-red-500/30 rounded-lg p-3 flex items-center justify-between">
              <div className="text-sm">
                <span className="text-red-300 font-mono">{a.upstream_agent}</span>
                <span className="text-white/40 mx-2">→</span>
                <span className="text-red-300 font-mono">{a.downstream_agent}</span>
              </div>
              <div className="text-right">
                <div className="text-red-400 font-semibold text-sm">{a.amplification_ratio.toFixed(1)}× amplification</div>
                <div className="text-white/40 text-xs">+{a.cascade_cost_tokens.toLocaleString()} cascade tokens</div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Edge table */}
      <div className="space-y-2">
        <h3 className="text-white/60 text-xs font-medium uppercase tracking-wider">
          Causal Edges {data.edges.length > 0 ? `(${data.edges.length})` : ""}
        </h3>

        {data.edges.length === 0 ? (
          <div className="bg-white/5 rounded-lg p-6 text-center">
            <div className="text-white/30 text-sm">No causal edges yet</div>
            <div className="text-white/20 text-xs mt-1">
              Run <code className="bg-white/10 px-1 rounded">python test_tcg_live.py</code> to generate a causal chain
            </div>
          </div>
        ) : (
          <div className="bg-white/5 rounded-lg border border-white/10 overflow-hidden">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-white/10 text-white/40">
                  <th className="text-left p-3 font-medium">Upstream Agent</th>
                  <th className="text-left p-3 font-medium">Downstream Agent</th>
                  <th className="text-right p-3 font-medium">Calls</th>
                  <th className="p-3 font-medium w-40">Amplification</th>
                  <th className="text-right p-3 font-medium">Cascade Cost</th>
                </tr>
              </thead>
              <tbody>
                {[...data.edges]
                  .sort((a, b) => b.amplification_ratio - a.amplification_ratio)
                  .map((e, i) => (
                  <tr key={i} className="border-b border-white/5 hover:bg-white/5 transition-colors">
                    <td className="p-3 font-mono text-cyan-400">{e.upstream_agent}</td>
                    <td className="p-3 font-mono text-purple-400">{e.downstream_agent}</td>
                    <td className="p-3 text-right text-white/60">{e.call_count}</td>
                    <td className="p-3">
                      <RatioBar ratio={e.amplification_ratio} max={maxRatio} />
                    </td>
                    <td className="p-3 text-right text-white/60">
                      +{e.cascade_cost_tokens.toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* How to interpret */}
      <div className="bg-white/5 rounded-lg p-3 border border-white/10 text-xs text-white/40 space-y-1">
        <div className="text-white/60 font-medium mb-1">How to read this</div>
        <div><span className="text-green-400">■</span> &lt;3× — normal amplification</div>
        <div><span className="text-yellow-400">■</span> 3–6× — elevated, monitor this edge</div>
        <div><span className="text-red-400">■</span> ≥6× — alert threshold breached</div>
        <div className="pt-1">Cascade cost = downstream tokens − upstream output tokens</div>
      </div>
    </div>
  );
}
