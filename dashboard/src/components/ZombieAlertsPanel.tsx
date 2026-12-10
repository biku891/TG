import type { ZombieAlert } from "../types";

interface Props {
  alerts: ZombieAlert[];
}

function ZombieCard({ alert }: { alert: ZombieAlert }) {
  const score = alert.zombie_score ?? 0;
  const scoreColor =
    score > 0.9 ? "#ef4444" : score > 0.7 ? "#f59e0b" : "#22c55e";
  const ts = new Date(alert.timestamp * 1000).toLocaleTimeString();

  return (
    <div
      style={{
        background: "var(--surface)",
        border: `1px solid ${alert.killed ? "#ef4444" : "var(--border)"}`,
        borderLeft: `4px solid ${alert.killed ? "#ef4444" : "#f59e0b"}`,
        borderRadius: 8,
        padding: "14px 16px",
        marginBottom: 10,
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-start",
        }}
      >
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span style={{ fontSize: 18 }}>{alert.killed ? "☠️" : "🧟"}</span>
            <span style={{ fontWeight: 600, fontSize: 14 }}>{alert.agent_id}</span>
            {alert.killed && (
              <span
                style={{
                  background: "#ef4444",
                  color: "#fff",
                  borderRadius: 4,
                  padding: "1px 6px",
                  fontSize: 10,
                  fontWeight: 700,
                }}
              >
                KILLED
              </span>
            )}
          </div>
          <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 2 }}>
            session: {alert.session_id} &nbsp;·&nbsp; {ts}
          </div>
        </div>
        <div style={{ textAlign: "right" }}>
          <div style={{ fontSize: 22, fontWeight: 800, color: scoreColor }}>
            {(score * 100).toFixed(0)}%
          </div>
          <div style={{ fontSize: 10, color: "var(--muted)" }}>zombie score</div>
        </div>
      </div>

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(3, 1fr)",
          gap: 8,
          marginTop: 12,
        }}
      >
        {[
          { label: "Loop Calls", value: alert.loop_calls },
          {
            label: "Tokens Wasted",
            value: alert.total_tokens.toLocaleString(),
          },
          {
            label: "Unique Output Ratio",
            value: `${((alert.unique_output_ratio ?? 0) * 100).toFixed(1)}%`,
          },
        ].map((m) => (
          <div
            key={m.label}
            style={{
              background: "var(--bg)",
              borderRadius: 6,
              padding: "8px 10px",
              textAlign: "center",
            }}
          >
            <div style={{ fontSize: 15, fontWeight: 700 }}>{m.value}</div>
            <div style={{ fontSize: 10, color: "var(--muted)" }}>{m.label}</div>
          </div>
        ))}
      </div>

      {alert.postmortem && (
        <div
          style={{
            marginTop: 10,
            fontSize: 12,
            color: "var(--muted)",
            background: "var(--bg)",
            borderRadius: 6,
            padding: "8px 10px",
            fontFamily: "monospace",
          }}
        >
          {alert.postmortem}
        </div>
      )}
    </div>
  );
}

export default function ZombieAlertsPanel({ alerts }: Props) {
  if (alerts.length === 0) {
    return (
      <div style={{ padding: 32, textAlign: "center", color: "var(--muted)" }}>
        <div style={{ fontSize: 40, marginBottom: 12 }}>✅</div>
        <div style={{ fontSize: 15 }}>No zombie loops detected.</div>
        <div style={{ fontSize: 13, marginTop: 6 }}>
          The Zombie Terminator is watching — repeated outputs are auto-killed.
        </div>
      </div>
    );
  }

  const killed = alerts.filter((a) => a.killed).length;
  const active = alerts.filter((a) => !a.killed).length;
  const totalWasted = alerts.reduce((s, a) => s + (a.total_tokens ?? 0), 0);
  const avgScore =
    alerts.reduce((s, a) => s + (a.zombie_score ?? 0), 0) / alerts.length;

  return (
    <div>
      {/* Summary */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(4, 1fr)",
          gap: 12,
          marginBottom: 20,
        }}
      >
        {[
          { label: "Total Alerts", value: alerts.length, color: "var(--c-yellow)" },
          { label: "Killed", value: killed, color: "var(--c-red-2)" },
          { label: "Active", value: active, color: "var(--c-yellow)" },
          {
            label: "Tokens Wasted",
            value: totalWasted.toLocaleString(),
            color: "var(--c-red-2)",
          },
        ].map((s) => (
          <div
            key={s.label}
            style={{
              background: "var(--surface)",
              border: "1px solid var(--border)",
              borderRadius: 8,
              padding: "12px 16px",
              textAlign: "center",
            }}
          >
            <div style={{ fontSize: 20, fontWeight: 700, color: s.color }}>
              {s.value}
            </div>
            <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 2 }}>
              {s.label}
            </div>
          </div>
        ))}
      </div>

      {/* Avg score bar */}
      <div style={{ marginBottom: 20 }}>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            fontSize: 12,
            color: "var(--muted)",
            marginBottom: 4,
          }}
        >
          <span>Average Zombie Score (kill threshold: 70%)</span>
          <span>{(avgScore * 100).toFixed(1)}%</span>
        </div>
        <div
          style={{
            height: 6,
            background: "var(--border)",
            borderRadius: 3,
            overflow: "hidden",
          }}
        >
          <div
            style={{
              height: "100%",
              width: `${avgScore * 100}%`,
              background: avgScore > 0.7 ? "#ef4444" : "#f59e0b",
              borderRadius: 3,
            }}
          />
        </div>
      </div>

      {/* Alert cards — most recent first */}
      {[...alerts]
        .sort((a, b) => b.timestamp - a.timestamp)
        .map((alert) => (
          <ZombieCard key={alert.alert_id} alert={alert} />
        ))}
    </div>
  );
}
