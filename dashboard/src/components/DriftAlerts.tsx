import { AlertTriangle, CheckCircle } from "lucide-react";
import type { DriftEvent } from "../types";

interface Props { events: DriftEvent[]; }

export function DriftAlerts({ events }: Props) {
  const recent = [...events]
    .sort((a, b) => b.timestamp - a.timestamp)
    .slice(0, 20);

  return (
    <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden">
      <div className="px-5 py-3 border-b border-gray-800 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-gray-200">Drift Events</h2>
        {events.length > 0 && (
          <span className="badge badge-red">{events.length} total</span>
        )}
      </div>
      <div className="divide-y divide-gray-800/60">
        {recent.length === 0 ? (
          <div className="py-10 text-center text-gray-600 text-sm">
            No drift events — token usage is stable
          </div>
        ) : recent.map(e => (
          <div key={`${e.span_id}-${e.timestamp}`}
               className="flex items-start gap-3 px-5 py-3 hover:bg-gray-800/30">
            {e.event_type === "drift_alert" ? (
              <AlertTriangle className={`w-4 h-4 mt-0.5 shrink-0 ${
                e.severity === "high" ? "text-red-400" : "text-yellow-400"
              }`} />
            ) : (
              <CheckCircle className="w-4 h-4 mt-0.5 shrink-0 text-emerald-400" />
            )}
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2">
                <span className="text-xs font-mono text-gray-300 truncate">
                  {e.agent_id}
                </span>
                <span className={`badge ${
                  e.event_type === "drift_alert"
                    ? e.severity === "high" ? "badge-red" : "badge-yellow"
                    : "badge-green"
                }`}>
                  {e.event_type === "drift_alert" ? `${e.severity} drift` : "resolved"}
                </span>
              </div>
              <p className="text-xs text-gray-500 mt-0.5">
                {e.event_type === "drift_alert"
                  ? `${e.ratio.toFixed(1)}× baseline token usage`
                  : "Usage returned to normal"}
                <span className="ml-2">
                  {new Date(e.timestamp * 1000).toLocaleTimeString()}
                </span>
              </p>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
