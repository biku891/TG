import {
  BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer,
  LineChart, Line, CartesianGrid, PieChart, Pie, Cell, Legend,
} from "recharts";

const COLORS = ["#38bdf8", "#a78bfa", "#34d399", "#fb923c", "#f472b6", "#facc15", "#60a5fa"];

// ── Cost by model bar chart ─────────────────────────────────────────────────

interface ModelData { model: string; cost: number; tokens: number; }

export function CostByModelChart({ data }: { data: ModelData[] }) {
  if (!data.length) return <EmptyChart label="No model data yet" />;
  return (
    <ResponsiveContainer width="100%" height={200}>
      <BarChart data={data} margin={{ top: 4, right: 8, bottom: 24, left: 8 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="#1f2937" />
        <XAxis
          dataKey="model"
          tick={{ fontSize: 10, fill: "#6b7280" }}
          angle={-30}
          textAnchor="end"
          interval={0}
        />
        <YAxis tick={{ fontSize: 10, fill: "#6b7280" }} />
        <Tooltip
          contentStyle={{ background: "#111827", border: "1px solid #374151", borderRadius: 8 }}
          labelStyle={{ color: "var(--text)", fontSize: 12 }}
          itemStyle={{ color: "#38bdf8", fontSize: 11 }}
          formatter={(v) => [`$${Number(v).toFixed(5)}`, "Cost"]}
        />
        <Bar dataKey="cost" fill="#0ea5e9" radius={[4, 4, 0, 0]} />
      </BarChart>
    </ResponsiveContainer>
  );
}

// ── Token usage pie chart ───────────────────────────────────────────────────

export function TokenPieChart({ data }: { data: ModelData[] }) {
  if (!data.length) return <EmptyChart label="No token data yet" />;
  return (
    <ResponsiveContainer width="100%" height={200}>
      <PieChart>
        <Pie
          data={data}
          dataKey="tokens"
          nameKey="model"
          cx="50%"
          cy="50%"
          innerRadius={50}
          outerRadius={80}
          paddingAngle={2}
        >
          {data.map((_, i) => (
            <Cell key={i} fill={COLORS[i % COLORS.length]} />
          ))}
        </Pie>
        <Tooltip
          contentStyle={{ background: "#111827", border: "1px solid #374151", borderRadius: 8 }}
          itemStyle={{ fontSize: 11 }}
          formatter={(v) => [Number(v).toLocaleString(), "tokens"]}
        />
        <Legend
          formatter={(v) => <span style={{ fontSize: 11, color: "var(--text-3)" }}>{v}</span>}
        />
      </PieChart>
    </ResponsiveContainer>
  );
}

// ── ROI over time line chart ────────────────────────────────────────────────

interface RoiPoint { call: number; roi: number; }

export function RoiLineChart({ points }: { points: RoiPoint[] }) {
  if (!points.length) return <EmptyChart label="No ROI data yet" />;
  return (
    <ResponsiveContainer width="100%" height={160}>
      <LineChart data={points} margin={{ top: 4, right: 8, bottom: 4, left: 8 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="#1f2937" />
        <XAxis dataKey="call" tick={{ fontSize: 10, fill: "#6b7280" }} />
        <YAxis tick={{ fontSize: 10, fill: "#6b7280" }} />
        <Tooltip
          contentStyle={{ background: "#111827", border: "1px solid #374151", borderRadius: 8 }}
          itemStyle={{ color: "var(--c-green-2)", fontSize: 11 }}
          formatter={(v) => [Number(v).toFixed(2), "ROI"]}
        />
        <Line
          type="monotone"
          dataKey="roi"
          stroke="#34d399"
          strokeWidth={2}
          dot={false}
          activeDot={{ r: 4 }}
        />
      </LineChart>
    </ResponsiveContainer>
  );
}

// ── Empty state ─────────────────────────────────────────────────────────────

function EmptyChart({ label }: { label: string }) {
  return (
    <div className="flex items-center justify-center h-[160px] text-gray-600 text-sm">
      {label}
    </div>
  );
}
