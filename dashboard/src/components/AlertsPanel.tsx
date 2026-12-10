import type { AlertRecord } from "../types";

interface Props {
  alerts: AlertRecord[];
}

const SEV_COLOR: Record<string, string> = {
  critical: "text-red-400 bg-red-900/30 border-red-700",
  high:     "text-orange-400 bg-orange-900/30 border-orange-700",
  medium:   "text-yellow-400 bg-yellow-900/30 border-yellow-700",
  low:      "text-blue-400 bg-blue-900/30 border-blue-700",
  info:     "text-gray-400 bg-gray-800/30 border-gray-600",
};

const SEV_ICON: Record<string, string> = {
  critical: "🔴",
  high:     "🟠",
  medium:   "🟡",
  low:      "🔵",
  info:     "⚪",
};

function fmt(ts: number) {
  return new Date(ts * 1000).toLocaleString();
}

export default function AlertsPanel({ alerts }: Props) {
  const sorted = [...alerts].sort((a, b) => b.timestamp - a.timestamp);

  const criticalCount = alerts.filter(a => a.severity === "critical").length;
  const highCount     = alerts.filter(a => a.severity === "high").length;
  const delivered     = alerts.filter(a => a.delivered).length;

  return (
    <div className="space-y-4">
      {/* Summary row */}
      <div className="grid grid-cols-4 gap-3">
        {[
          { label: "Total Alerts", value: alerts.length, color: "text-white" },
          { label: "Critical",     value: criticalCount, color: "text-red-400" },
          { label: "High",         value: highCount,     color: "text-orange-400" },
          { label: "Delivered",    value: delivered,     color: "text-green-400" },
        ].map(({ label, value, color }) => (
          <div key={label} className="bg-gray-800 rounded-lg p-4 text-center">
            <div className={`text-2xl font-bold ${color}`}>{value}</div>
            <div className="text-xs text-gray-400 mt-1">{label}</div>
          </div>
        ))}
      </div>

      {/* Alert list */}
      {sorted.length === 0 ? (
        <div className="text-center text-gray-500 py-12">
          <div className="text-4xl mb-3">🔕</div>
          <div className="text-lg font-medium">No alerts fired yet</div>
          <div className="text-sm mt-1">Alerts appear here when zombies, budget limits, or drift events trigger</div>
        </div>
      ) : (
        <div className="space-y-2">
          {sorted.map(alert => {
            const colorCls = SEV_COLOR[alert.severity] ?? SEV_COLOR.info;
            const icon     = SEV_ICON[alert.severity]  ?? "⚪";
            return (
              <div key={alert.id} className={`rounded-lg border p-4 ${colorCls}`}>
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="text-lg">{icon}</span>
                    <div>
                      <div className="font-semibold">{alert.title}</div>
                      <div className="text-sm opacity-80 mt-0.5">{alert.body}</div>
                    </div>
                  </div>
                  <div className="text-right flex-shrink-0">
                    <div className="text-xs opacity-60">{fmt(alert.timestamp)}</div>
                    <div className="text-xs mt-1">
                      {alert.delivered
                        ? <span className="text-green-400">✓ sent via {alert.channels.join(", ") || "dashboard"}</span>
                        : <span className="text-gray-500">dashboard only</span>}
                    </div>
                  </div>
                </div>
                {/* Extra data fields */}
                {Object.keys(alert.data).length > 0 && (
                  <div className="flex flex-wrap gap-3 mt-3 pt-3 border-t border-current/20 text-xs">
                    {Object.entries(alert.data).map(([k, v]) => (
                      <div key={k}>
                        <span className="opacity-50">{k}: </span>
                        <span className="font-mono">{String(v)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
