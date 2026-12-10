import type { OutcomeRecord } from "../types";

interface OutcomeStats {
  total_outcomes: number;
  resolved_outcomes: number;
  total_cost_usd: number;
  total_value_usd: number;
  avg_roi_ratio: number;
}

interface Props {
  outcomes: OutcomeRecord[];
  stats: OutcomeStats;
}

function ROIBadge({ roi }: { roi: number }) {
  const color =
    roi >= 10
      ? "#22c55e"
      : roi >= 3
      ? "#84cc16"
      : roi >= 1
      ? "#f59e0b"
      : "#ef4444";
  const label =
    roi >= 10
      ? "🚀 Excellent"
      : roi >= 3
      ? "✅ Good"
      : roi >= 1
      ? "⚠️ Break-even"
      : "❌ Loss";
  return (
    <span
      style={{
        background: color + "22",
        color,
        border: `1px solid ${color}44`,
        borderRadius: 4,
        padding: "2px 7px",
        fontSize: 11,
        fontWeight: 600,
      }}
    >
      {label}
    </span>
  );
}

function OutcomeRow({ outcome }: { outcome: OutcomeRecord }) {
  const ts = new Date(outcome.created_at * 1000).toLocaleString();
  const resolvedTs = outcome.resolved_at
    ? new Date(outcome.resolved_at * 1000).toLocaleString()
    : null;

  return (
    <div
      style={{
        background: "var(--surface)",
        border: "1px solid var(--border)",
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
          marginBottom: 8,
        }}
      >
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span
              style={{
                fontWeight: 600,
                fontSize: 14,
                fontFamily: "monospace",
                color: "var(--accent)",
              }}
            >
              {outcome.outcome_id}
            </span>
            {outcome.resolved ? (
              <span
                style={{
                  background: "#22c55e22",
                  color: "var(--c-green-2)",
                  borderRadius: 4,
                  padding: "1px 6px",
                  fontSize: 10,
                  fontWeight: 700,
                }}
              >
                RESOLVED
              </span>
            ) : (
              <span
                style={{
                  background: "#64748b22",
                  color: "var(--muted)",
                  borderRadius: 4,
                  padding: "1px 6px",
                  fontSize: 10,
                  fontWeight: 700,
                }}
              >
                PENDING
              </span>
            )}
            {outcome.resolved && <ROIBadge roi={outcome.roi_ratio} />}
          </div>
          {outcome.description && (
            <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 3 }}>
              {outcome.description}
            </div>
          )}
        </div>
        {outcome.resolved && (
          <div style={{ textAlign: "right" }}>
            <div
              style={{
                fontSize: 22,
                fontWeight: 800,
                color: outcome.roi_ratio >= 1 ? "#22c55e" : "#ef4444",
              }}
            >
              {outcome.roi_ratio.toFixed(1)}×
            </div>
            <div style={{ fontSize: 10, color: "var(--muted)" }}>ROI</div>
          </div>
        )}
      </div>

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(4, 1fr)",
          gap: 8,
        }}
      >
        {[
          { label: "Agent", value: outcome.agent_id || "—" },
          {
            label: "Calls Tagged",
            value: outcome.call_ids.length,
          },
          {
            label: "Cost",
            value: `$${(outcome.cost_usd ?? 0).toFixed(4)}`,
          },
          {
            label: "Value",
            value: outcome.resolved ? `$${outcome.value_usd.toFixed(2)}` : "—",
          },
        ].map((m) => (
          <div
            key={m.label}
            style={{
              background: "var(--bg)",
              borderRadius: 6,
              padding: "7px 10px",
              textAlign: "center",
            }}
          >
            <div
              style={{
                fontSize: 13,
                fontWeight: 600,
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
            >
              {m.value}
            </div>
            <div style={{ fontSize: 10, color: "var(--muted)" }}>{m.label}</div>
          </div>
        ))}
      </div>

      <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 8 }}>
        Created: {ts}
        {resolvedTs && <> &nbsp;·&nbsp; Resolved: {resolvedTs}</>}
      </div>
    </div>
  );
}

export default function OutcomesPanel({ outcomes, stats }: Props) {
  if (outcomes.length === 0) {
    return (
      <div style={{ padding: 32, textAlign: "center", color: "var(--muted)" }}>
        <div style={{ fontSize: 40, marginBottom: 12 }}>💎</div>
        <div style={{ fontSize: 15 }}>No outcomes tracked yet.</div>
        <div style={{ fontSize: 13, marginTop: 6 }}>
          Tag LLM calls to outcomes and resolve them with business value to compute ROI.
        </div>
        <code
          style={{
            display: "block",
            marginTop: 10,
            fontSize: 12,
            background: "var(--surface)",
            padding: "8px 12px",
            borderRadius: 6,
            textAlign: "left",
          }}
        >
          gov.emit(..., outcome_id="sale-001")
          <br />
          gov.resolve_outcome("sale-001", value_usd=120.0)
        </code>
      </div>
    );
  }

  const resolved = outcomes.filter((o) => o.resolved);
  const pending = outcomes.filter((o) => !o.resolved);

  return (
    <div>
      {/* Summary */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(5, 1fr)",
          gap: 12,
          marginBottom: 20,
        }}
      >
        {[
          {
            label: "Total Outcomes",
            value: stats.total_outcomes,
            color: "var(--accent)",
          },
          {
            label: "Resolved",
            value: stats.resolved_outcomes,
            color: "var(--c-green-2)",
          },
          {
            label: "Total Cost",
            value: `$${(stats.total_cost_usd ?? 0).toFixed(4)}`,
            color: "var(--c-red-2)",
          },
          {
            label: "Total Value",
            value: `$${(stats.total_value_usd ?? 0).toFixed(2)}`,
            color: "var(--c-green-2)",
          },
          {
            label: "Avg ROI",
            value: `${(stats.avg_roi_ratio ?? 0).toFixed(1)}×`,
            color:
              (stats.avg_roi_ratio ?? 0) >= 3 ? "#22c55e" : "#f59e0b",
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
            <div
              style={{ fontSize: 18, fontWeight: 700, color: s.color }}
            >
              {s.value}
            </div>
            <div
              style={{ fontSize: 10, color: "var(--muted)", marginTop: 2 }}
            >
              {s.label}
            </div>
          </div>
        ))}
      </div>

      {/* Resolved outcomes */}
      {resolved.length > 0 && (
        <>
          <div
            style={{
              fontSize: 12,
              fontWeight: 600,
              color: "var(--muted)",
              marginBottom: 8,
              textTransform: "uppercase",
              letterSpacing: 1,
            }}
          >
            Resolved ({resolved.length})
          </div>
          {resolved
            .sort((a, b) => (b.resolved_at ?? 0) - (a.resolved_at ?? 0))
            .map((o) => (
              <OutcomeRow key={o.outcome_id} outcome={o} />
            ))}
        </>
      )}

      {/* Pending outcomes */}
      {pending.length > 0 && (
        <>
          <div
            style={{
              fontSize: 12,
              fontWeight: 600,
              color: "var(--muted)",
              marginBottom: 8,
              marginTop: resolved.length > 0 ? 16 : 0,
              textTransform: "uppercase",
              letterSpacing: 1,
            }}
          >
            Pending ({pending.length})
          </div>
          {pending
            .sort((a, b) => b.created_at - a.created_at)
            .map((o) => (
              <OutcomeRow key={o.outcome_id} outcome={o} />
            ))}
        </>
      )}
    </div>
  );
}
