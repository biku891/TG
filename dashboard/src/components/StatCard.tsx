interface Props {
  label: string;
  value: string | number;
  sub?: string;
  accent?: "green" | "yellow" | "red" | "blue" | "violet" | "cyan" | "amber" | "emerald" | "rose" | "default";
}

const accentColorMap: Record<string, string> = {
  green:   "#10B981",
  emerald: "#10B981",
  yellow:  "#F59E0B",
  amber:   "#F59E0B",
  red:     "#F43F5E",
  rose:    "#F43F5E",
  blue:    "#7c3aed",
  violet:  "#7c3aed",
  cyan:    "#06B6D4",
  default: "#A78BFA",
};

const valueColorMap: Record<string, string> = {
  green:   "var(--c-green)",
  emerald: "var(--c-green)",
  yellow:  "var(--c-yellow)",
  amber:   "var(--c-yellow)",
  red:     "var(--c-red)",
  rose:    "var(--c-red)",
  blue:    "var(--c-violet)",
  violet:  "var(--c-violet)",
  cyan:    "var(--c-cyan)",
  default: "var(--text)",
};

export function StatCard({ label, value, sub, accent = "default" }: Props) {
  const accentColor = accentColorMap[accent] ?? accentColorMap.default;
  const valueColor  = valueColorMap[accent]  ?? valueColorMap.default;

  return (
    <div
      className="stat-card"
      data-accent={accent === "default" ? undefined : (accent === "blue" ? "violet" : accent === "green" ? "emerald" : accent)}
    >
      <p style={{ fontSize: 11, color: "var(--muted)", fontWeight: 600, letterSpacing: "0.04em", textTransform: "uppercase" }}>
        {label}
      </p>
      <p style={{
        fontSize: 24, fontWeight: 700, letterSpacing: "-0.03em",
        color: valueColor,
        fontFamily: "JetBrains Mono, ui-monospace, monospace",
        lineHeight: 1.1,
      }}>
        {value}
      </p>
      {sub && (
        <p style={{ fontSize: 11, color: "var(--muted)", marginTop: 2 }}>{sub}</p>
      )}

      {/* bottom glow line */}
      <div style={{
        position: "absolute", bottom: 0, left: "10%", right: "10%", height: 1,
        background: `linear-gradient(90deg, transparent, ${accentColor}30, transparent)`,
      }} />
    </div>
  );
}
