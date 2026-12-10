import type { BudgetPool } from "../types";

interface Props {
  pools: BudgetPool[];
  onCreatePool?: () => void;
}

function PoolBar({ pool }: { pool: BudgetPool }) {
  const pct = pool.used_pct ?? 0;
  const color = pool.exhausted
    ? "#ef4444"
    : pool.throttling
    ? "#f59e0b"
    : pct > 60
    ? "#f59e0b"
    : "#22c55e";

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
          marginBottom: 8,
        }}
      >
        <div>
          <span style={{ fontWeight: 600, fontSize: 15 }}>{pool.name}</span>
          <span
            style={{ marginLeft: 8, fontSize: 11, color: "var(--muted)", fontFamily: "monospace" }}
          >
            {pool.pool_id}
          </span>
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          {pool.exhausted && (
            <span
              style={{
                background: "#ef4444",
                color: "#fff",
                borderRadius: 4,
                padding: "2px 8px",
                fontSize: 11,
                fontWeight: 700,
              }}
            >
              EXHAUSTED
            </span>
          )}
          {pool.throttling && !pool.exhausted && (
            <span
              style={{
                background: "#f59e0b",
                color: "#000",
                borderRadius: 4,
                padding: "2px 8px",
                fontSize: 11,
                fontWeight: 700,
              }}
            >
              THROTTLING
            </span>
          )}
          <span style={{ fontSize: 13, color: "var(--muted)" }}>
            {pool.used_tokens.toLocaleString()} / {pool.budget_tokens.toLocaleString()} tok
          </span>
        </div>
      </div>

      <div
        style={{
          height: 8,
          background: "var(--border)",
          borderRadius: 4,
          overflow: "hidden",
          marginBottom: 8,
        }}
      >
        <div
          style={{
            height: "100%",
            width: `${Math.min(pct, 100)}%`,
            background: color,
            borderRadius: 4,
            transition: "width 0.4s ease",
          }}
        />
      </div>

      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12 }}>
        <span style={{ color: "var(--muted)" }}>
          Throttle at {pool.throttle_at_pct}% &nbsp;·&nbsp; Agents:{" "}
          {pool.agents.length > 0 ? pool.agents.join(", ") : "none"}
        </span>
        <span style={{ color }}>
          {pct.toFixed(1)}% used &nbsp;·&nbsp;{" "}
          {(pool.remaining_tokens ?? pool.budget_tokens - pool.used_tokens).toLocaleString()} remaining
        </span>
      </div>
    </div>
  );
}

export default function BudgetPoolPanel({ pools }: Props) {
  if (pools.length === 0) {
    return (
      <div style={{ padding: 32, textAlign: "center", color: "var(--muted)" }}>
        <div style={{ fontSize: 40, marginBottom: 12 }}>💰</div>
        <div style={{ fontSize: 15 }}>No budget pools yet.</div>
        <div style={{ fontSize: 13, marginTop: 6 }}>
          Create a pool via <code>gov.create_pool()</code> or POST{" "}
          <code>/api/pool/create</code>
        </div>
      </div>
    );
  }

  const totalBudget = pools.reduce((s, p) => s + p.budget_tokens, 0);
  const totalUsed = pools.reduce((s, p) => s + p.used_tokens, 0);
  const exhausted = pools.filter((p) => p.exhausted).length;
  const throttling = pools.filter((p) => p.throttling && !p.exhausted).length;

  return (
    <div>
      {/* Summary row */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(4, 1fr)",
          gap: 12,
          marginBottom: 20,
        }}
      >
        {[
          { label: "Total Pools", value: pools.length, color: "var(--accent)" },
          {
            label: "Total Budget",
            value: totalBudget.toLocaleString() + " tok",
            color: "var(--accent)",
          },
          { label: "Exhausted", value: exhausted, color: exhausted > 0 ? "#ef4444" : "var(--muted)" },
          {
            label: "Throttling",
            value: throttling,
            color: throttling > 0 ? "#f59e0b" : "var(--muted)",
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
            <div style={{ fontSize: 20, fontWeight: 700, color: s.color }}>{s.value}</div>
            <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 2 }}>{s.label}</div>
          </div>
        ))}
      </div>

      {/* Overall bar */}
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
          <span>Combined usage across all pools</span>
          <span>
            {totalUsed.toLocaleString()} / {totalBudget.toLocaleString()}
          </span>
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
              width: `${totalBudget ? (totalUsed / totalBudget) * 100 : 0}%`,
              background: "var(--accent)",
              borderRadius: 3,
            }}
          />
        </div>
      </div>

      {/* Individual pools */}
      {pools.map((pool) => (
        <PoolBar key={pool.pool_id} pool={pool} />
      ))}
    </div>
  );
}
