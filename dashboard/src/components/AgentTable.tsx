import { clsx } from "clsx";
import type { AgentProfile } from "../types";

const patternBadge = (p: string) => {
  const map: Record<string, string> = {
    "RAG agent":           "badge badge-blue",
    "ReAct agent":         "badge badge-green",
    "writer-critic loop":  "badge badge-purple",
    "single-shot agent":   "badge badge-gray",
    "tool-use agent":      "badge badge-yellow",
    "agentic pipeline":    "badge badge-blue",
    "chain-of-thought agent": "badge badge-green",
    "deep-research agent": "badge badge-purple",
    "multi-draft agent":   "badge badge-yellow",
    "eval-driven agent":   "badge badge-red",
  };
  return map[p] ?? "badge badge-gray";
};

interface Props { agents: AgentProfile[]; }

export function AgentTable({ agents }: Props) {
  const sorted = [...agents].sort((a, b) => b.call_count - a.call_count);

  return (
    <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden">
      <div className="px-5 py-3 border-b border-gray-800">
        <h2 className="text-sm font-semibold text-gray-200">Agent Fingerprints</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-gray-500 uppercase tracking-wider border-b border-gray-800">
              <th className="py-2 pl-5 pr-3 font-medium">Agent ID</th>
              <th className="py-2 px-3 font-medium">Pattern</th>
              <th className="py-2 px-3 font-medium">Framework</th>
              <th className="py-2 px-3 font-medium text-right">Calls</th>
              <th className="py-2 px-3 font-medium text-right">Avg ROI</th>
            </tr>
          </thead>
          <tbody>
            {sorted.length === 0 ? (
              <tr>
                <td colSpan={5} className="py-10 text-center text-gray-600 text-sm">
                  No agents profiled yet
                </td>
              </tr>
            ) : sorted.map(a => (
              <tr key={a.agent_id} className="border-b border-gray-800/60 hover:bg-gray-800/30">
                <td className="py-2 pl-5 pr-3 font-mono text-xs text-gray-300 max-w-[180px] truncate">
                  {a.agent_id}
                </td>
                <td className="py-2 px-3">
                  <span className={patternBadge(a.detected_pattern)}>
                    {a.detected_pattern}
                  </span>
                </td>
                <td className="py-2 px-3 text-xs text-gray-400">{a.framework || "—"}</td>
                <td className="py-2 px-3 text-xs font-mono text-right text-gray-300">
                  {a.call_count}
                </td>
                <td className={clsx(
                  "py-2 px-3 text-xs font-mono text-right",
                  a.avg_roi_score > 5  ? "text-emerald-400" :
                  a.avg_roi_score > 1  ? "text-gray-300"    : "text-red-400"
                )}>
                  {a.avg_roi_score.toFixed(2)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
