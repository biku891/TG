import type { ModelRecommendation } from "../types";

interface Props {
  recommendations: Record<string, ModelRecommendation>;
}

function QualityBar({ score }: { score: number }) {
  const pct = score * 100;
  const color =
    score >= 0.85
      ? "#22c55e"
      : score >= 0.7
      ? "#84cc16"
      : score >= 0.5
      ? "#f59e0b"
      : "#ef4444";
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8, flex: 1 }}>
      <div
        style={{
          flex: 1,
          height: 6,
          background: "var(--border)",
          borderRadius: 3,
          overflow: "hidden",
        }}
      >
        <div
          style={{
            height: "100%",
            width: `${pct}%`,
            background: color,
            borderRadius: 3,
          }}
        />
      </div>
      <span style={{ fontSize: 12, color, minWidth: 36, textAlign: "right" }}>
        {pct.toFixed(0)}%
      </span>
    </div>
  );
}

function RecommendationCard({
  taskType,
  rec,
}: {
  taskType: string;
  rec: ModelRecommendation;
}) {
  return (
    <div
      style={{
        background: "var(--surface)",
        border: "1px solid var(--border)",
        borderRadius: 10,
        padding: "16px 20px",
        marginBottom: 12,
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          marginBottom: 12,
        }}
      >
        <div>
          <span
            style={{
              fontWeight: 700,
              fontSize: 15,
              textTransform: "capitalize",
            }}
          >
            {taskType.replace(/_/g, " ")}
          </span>
          <div
            style={{
              fontSize: 11,
              color: "var(--muted)",
              marginTop: 2,
            }}
          >
            {rec.sample_count} samples &nbsp;·&nbsp; Pareto rank #{rec.pareto_rank}
          </div>
        </div>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 8,
            background: "var(--accent)1a",
            border: "1px solid var(--accent)33",
            borderRadius: 8,
            padding: "8px 14px",
          }}
        >
          <span style={{ fontSize: 18 }}>🏆</span>
          <div>
            <div
              style={{
                fontFamily: "monospace",
                fontWeight: 700,
                fontSize: 14,
                color: "var(--accent)",
              }}
            >
              {rec.recommended_model}
            </div>
            <div style={{ fontSize: 10, color: "var(--muted)" }}>
              Best value
            </div>
          </div>
        </div>
      </div>

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "1fr 1fr",
          gap: 12,
          marginBottom: 10,
        }}
      >
        <div>
          <div
            style={{
              fontSize: 11,
              color: "var(--muted)",
              marginBottom: 4,
            }}
          >
            Avg Quality Score
          </div>
          <QualityBar score={rec.avg_quality_score} />
        </div>
        <div>
          <div
            style={{
              fontSize: 11,
              color: "var(--muted)",
              marginBottom: 4,
            }}
          >
            Avg Cost / Call
          </div>
          <div style={{ fontSize: 14, fontWeight: 600 }}>
            ${(rec.avg_cost_per_call ?? 0).toFixed(5)}
          </div>
        </div>
      </div>

      <div
        style={{
          fontSize: 12,
          color: "var(--muted)",
          background: "var(--bg)",
          borderRadius: 6,
          padding: "8px 10px",
        }}
      >
        💡 {rec.reason}
      </div>
    </div>
  );
}

export default function ModelRouterPanel({ recommendations }: Props) {
  const entries = Object.entries(recommendations ?? {});

  if (entries.length === 0) {
    return (
      <div style={{ padding: 32, textAlign: "center", color: "var(--muted)" }}>
        <div style={{ fontSize: 40, marginBottom: 12 }}>🔀</div>
        <div style={{ fontSize: 15 }}>No model data yet.</div>
        <div style={{ fontSize: 13, marginTop: 6 }}>
          The router needs at least 3 samples per (model, task_type) pair before recommending.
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
          gov.emit(..., task_type="summarization", value_hint=0.9)
        </code>
      </div>
    );
  }

  // Compute aggregate stats
  const models = new Set(entries.map(([, r]) => r.recommended_model));
  const avgQuality =
    entries.reduce((s, [, r]) => s + (r.avg_quality_score ?? 0), 0) /
    entries.length;
  const avgCost =
    entries.reduce((s, [, r]) => s + (r.avg_cost_per_call ?? 0), 0) /
    entries.length;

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
          {
            label: "Task Types",
            value: entries.length,
            color: "var(--accent)",
          },
          {
            label: "Models Tracked",
            value: models.size,
            color: "var(--accent)",
          },
          {
            label: "Avg Quality",
            value: `${(avgQuality * 100).toFixed(0)}%`,
            color: avgQuality >= 0.75 ? "#22c55e" : "#f59e0b",
          },
          {
            label: "Avg Cost/Call",
            value: `$${avgCost.toFixed(5)}`,
            color: "var(--accent)",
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
              style={{
                fontSize: 18,
                fontWeight: 700,
                color: s.color,
              }}
            >
              {s.value}
            </div>
            <div
              style={{
                fontSize: 11,
                color: "var(--muted)",
                marginTop: 2,
              }}
            >
              {s.label}
            </div>
          </div>
        ))}
      </div>

      {/* Models found */}
      <div
        style={{
          marginBottom: 16,
          display: "flex",
          gap: 8,
          flexWrap: "wrap",
        }}
      >
        <span style={{ fontSize: 12, color: "var(--muted)", lineHeight: "24px" }}>
          Models observed:
        </span>
        {[...models].map((m) => (
          <span
            key={m}
            style={{
              background: "var(--surface)",
              border: "1px solid var(--border)",
              borderRadius: 4,
              padding: "2px 8px",
              fontSize: 12,
              fontFamily: "monospace",
            }}
          >
            {m}
          </span>
        ))}
      </div>

      {/* Per-task recommendations */}
      {entries
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([taskType, rec]) => (
          <RecommendationCard key={taskType} taskType={taskType} rec={rec} />
        ))}
    </div>
  );
}
