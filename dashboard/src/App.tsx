import { useState, useMemo, useEffect, useCallback } from "react";
import {
  Activity, Zap, TrendingUp, AlertTriangle,
  Shield, WifiOff, ChevronRight, Settings,
  Coins, Skull, Trophy, GitBranch, Bell, LogOut, HelpCircle, Sun, Moon,
} from "lucide-react";
import { clsx } from "clsx";
import { StatCard } from "./components/StatCard";
import { TraceTree } from "./components/TraceTree";
import { AgentTable } from "./components/AgentTable";
import { DriftAlerts } from "./components/DriftAlerts";
import { SettingsPanel } from "./components/SettingsPanel";
import { CostByModelChart, TokenPieChart, RoiLineChart } from "./components/Charts";
import BudgetPoolPanel from "./components/BudgetPoolPanel";
import ZombieAlertsPanel from "./components/ZombieAlertsPanel";
import OutcomesPanel from "./components/OutcomesPanel";
import ModelRouterPanel from "./components/ModelRouterPanel";
import AlertsPanel from "./components/AlertsPanel";
import { TCGPanel } from "./components/TCGPanel";
import { FAQPanel } from "./components/FAQPanel";
import { LoginPage } from "./components/LoginPage";
import { useSSE } from "./hooks/useSSE";
import type { ExtendedSnapshot } from "./types";

type Tab = "overview" | "traces" | "agents" | "drift" | "pools" | "zombies" | "outcomes" | "router" | "alerts" | "tcg" | "faq" | "settings";

function fmt(n: number, dec = 2) {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000)     return `${(n / 1_000).toFixed(1)}K`;
  return n.toFixed(dec);
}

// ── Dashboard (authenticated) ────────────────────────────────────────────────
function Dashboard({ onLogout }: { onLogout: () => void }) {
  const [light, setLight] = useState(() => document.documentElement.classList.contains("light"));
  const toggleTheme = useCallback(() => {
    const next = !light;
    const root = document.documentElement;
    root.classList.toggle("light", next);
    root.classList.toggle("dark", !next);
    try { localStorage.setItem("tg-theme", next ? "light" : "dark"); } catch { /* ignore */ }
    setLight(next);
  }, [light]);
  const [tab, setTab] = useState<Tab>("overview");
  const [projects, setProjects] = useState<string[]>(["default"]);
  const [activeProject, setActiveProject] = useState<string>("default");
  const [showProjectMenu, setShowProjectMenu] = useState(false);

  const fetchProjects = useCallback(() => {
    fetch("/api/projects", { credentials: "include" }).then(r => r.json()).then(d => {
      setProjects(d.projects ?? ["default"]);
      setActiveProject(d.active ?? "default");
    }).catch(() => {});
  }, []);

  useEffect(() => { fetchProjects(); }, [fetchProjects]);

  const switchProject = (name: string) => {
    fetch(`/api/project/switch/${name}`, { method: "GET", credentials: "include" })
      .then(() => { setActiveProject(name); setShowProjectMenu(false); fetchProjects(); })
      .catch(() => {});
  };

  const { snapshot: _snapshot, connected, error } = useSSE(undefined);
  const snapshot = _snapshot as unknown as ExtendedSnapshot;

  // ── Derived chart data ───────────────────────────────────────────────────
  const modelCostData = useMemo(() =>
    Object.entries(snapshot.cost_by_model)
      .map(([model, cost]) => ({
        model: model.length > 18 ? model.slice(0, 18) + "…" : model,
        cost,
        tokens: snapshot.tokens_by_model[model] ?? 0,
      }))
      .sort((a, b) => b.cost - a.cost)
      .slice(0, 8),
    [snapshot.cost_by_model, snapshot.tokens_by_model]
  );

  const roiPoints = useMemo(() =>
    snapshot.spans
      .slice(0, 50)
      .reverse()
      .map((s, i) => ({ call: i + 1, roi: s.roi_score })),
    [snapshot.spans]
  );

  const budgetColor =
    snapshot.budget_used_pct > 90 ? "red" :
    snapshot.budget_used_pct > 70 ? "yellow" : "green";

  // Advanced feature data with safe defaults
  const budgetPools = snapshot.budget_pools ?? [];
  const zombieAlerts = snapshot.zombie_alerts ?? [];
  const outcomes = snapshot.outcomes ?? [];
  const outcomeStats = snapshot.outcome_stats ?? {
    total_outcomes: 0, resolved_outcomes: 0,
    total_cost_usd: 0, total_value_usd: 0, avg_roi_ratio: 0,
  };
  const modelRecommendations = snapshot.model_recommendations ?? {};
  const alertHistory = snapshot.alert_history ?? [];

  // Badge counts for tabs
  const poolsExhausted = budgetPools.filter((p) => p.exhausted).length;
  const poolsThrottling = budgetPools.filter((p) => p.throttling && !p.exhausted).length;
  const criticalAlerts = alertHistory.filter((a) => a.severity === "critical" || a.severity === "high").length;

  const tabs: { id: Tab; label: string; icon: React.ReactNode; badge?: string | number }[] = [
    { id: "overview",  label: "Overview",  icon: <Activity className="w-4 h-4" /> },
    { id: "traces",    label: "Traces",    icon: <Zap className="w-4 h-4" /> },
    { id: "agents",    label: "Agents",    icon: <TrendingUp className="w-4 h-4" /> },
    { id: "drift",     label: "Drift",     icon: <AlertTriangle className="w-4 h-4" /> },
    { id: "pools",     label: "Pools",     icon: <Coins className="w-4 h-4" />,
      badge: poolsExhausted > 0 ? poolsExhausted : poolsThrottling > 0 ? "!" : undefined },
    { id: "zombies",   label: "Zombies",   icon: <Skull className="w-4 h-4" />,
      badge: zombieAlerts.length > 0 ? zombieAlerts.length : undefined },
    { id: "outcomes",  label: "Outcomes",  icon: <Trophy className="w-4 h-4" /> },
    { id: "router",    label: "Router",    icon: <GitBranch className="w-4 h-4" /> },
    { id: "alerts",    label: "Alerts",    icon: <Bell className="w-4 h-4" />,
      badge: criticalAlerts > 0 ? criticalAlerts : undefined },
    { id: "tcg",       label: "Graph",     icon: <GitBranch className="w-4 h-4" /> },
    { id: "faq",       label: "FAQ",       icon: <HelpCircle className="w-4 h-4" /> },
    { id: "settings",  label: "Settings",  icon: <Settings className="w-4 h-4" /> },
  ];

  return (
    <div className="min-h-screen" style={{ background: "var(--bg)" }}>

      {/* ── Top nav ─────────────────────────────────────────────────────── */}
      <header className="sticky top-0 z-20" style={{
        background: "var(--nav)",
        borderBottom: "1px solid var(--nav-line)",
        backdropFilter: "blur(16px)",
      }}>

        <div className="max-w-7xl mx-auto px-6 h-14 flex items-center justify-between relative">
          {/* Logo */}
          <div className="flex items-center gap-3">
            <div
              className="logo-mark w-8 h-8 rounded-xl flex items-center justify-center flex-shrink-0"
              style={{ background: "linear-gradient(135deg, #7c3aed 0%, #5b21b6 100%)" }}
            >
              <Shield className="w-4 h-4 text-white" />
            </div>
            <div className="flex flex-col leading-none">
              <span style={{ fontWeight: 600, fontSize: 14, color: "var(--text)", letterSpacing: "-0.02em" }}>
                Token Governor
              </span>
              <span style={{ fontSize: 10, color: "var(--muted)", fontFamily: "JetBrains Mono, monospace", marginTop: 1 }}>
                AI Infrastructure Control Plane
              </span>
            </div>
            <span className="badge badge-blue" style={{ marginLeft: 4 }}>
              {snapshot.policy_mode}
            </span>
          </div>

          <div className="flex items-center gap-3">
            {/* Frameworks */}
            <div className="hidden md:flex items-center gap-1.5">
              {snapshot.patched_frameworks.map(f => (
                <span key={f} className="badge badge-green">{f}</span>
              ))}
            </div>

            {/* Project switcher */}
            <div className="relative">
              <button
                onClick={() => setShowProjectMenu(p => !p)}
                className="flex items-center gap-2 transition-colors"
                style={{
                  fontSize: 12, fontWeight: 500,
                  color: "var(--text-3)", padding: "6px 12px",
                  background: "rgba(255,255,255,0.04)",
                  border: "1px solid rgba(255,255,255,0.07)",
                  borderRadius: 8,
                }}
              >
                <span style={{ color: "var(--c-violet-2)" }}>◈</span>
                <span>{activeProject}</span>
                <ChevronRight className="w-3 h-3 rotate-90" style={{ opacity: 0.5 }} />
              </button>
              {showProjectMenu && (
                <div className="absolute top-full mt-1.5 right-0 z-50" style={{
                  background: "#0D1526",
                  border: "1px solid rgba(167,139,250,0.15)",
                  borderRadius: 10,
                  boxShadow: "0 8px 32px rgba(0,0,0,0.6), 0 0 0 1px rgba(0,0,0,0.3)",
                  minWidth: 160, overflow: "hidden",
                }}>
                  {projects.map(p => (
                    <button
                      key={p}
                      onClick={() => switchProject(p)}
                      className="w-full text-left transition-colors"
                      style={{
                        padding: "9px 14px", fontSize: 13,
                        color: p === activeProject ? "#C4B5FD" : "#94A3B8",
                        background: p === activeProject ? "rgba(124,58,237,0.1)" : "transparent",
                        display: "flex", alignItems: "center", gap: 8,
                      }}
                    >
                      {p === activeProject && <span style={{ color: "var(--c-violet-2)", fontSize: 10 }}>●</span>}
                      {p}
                    </button>
                  ))}
                </div>
              )}
            </div>

            {/* Live status */}
            <div className="flex items-center gap-1.5" style={{ fontSize: 12 }}>
              {connected ? (
                <>
                  <span style={{ width: 6, height: 6, borderRadius: "50%", background: "#10B981", display: "inline-block",
                    boxShadow: "0 0 6px rgba(16,185,129,0.6)", animation: "pulse 2s infinite" }} />
                  <span style={{ color: "var(--c-green)" }}>live</span>
                </>
              ) : (
                <>
                  <WifiOff className="w-3.5 h-3.5" style={{ color: "var(--c-red-2)" }} />
                  <span style={{ color: "var(--c-red-2)" }}>{error ?? "disconnected"}</span>
                </>
              )}
            </div>

            {/* Theme toggle */}
            <button
              onClick={toggleTheme}
              title={light ? "Switch to dark theme" : "Switch to light theme"}
              aria-label="Toggle theme"
              style={{ color: "var(--muted)", padding: 6, borderRadius: 6 }}
            >
              {light ? <Moon className="w-4 h-4" /> : <Sun className="w-4 h-4" />}
            </button>

            {/* Logout */}
            <button
              onClick={onLogout}
              title="Sign out"
              aria-label="Sign out"
              style={{ color: "var(--muted)", padding: 6, borderRadius: 6 }}
            >
              <LogOut className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* ── Tab strip ───────────────────────────────────────────────────── */}
        <div className="max-w-7xl mx-auto px-6 pb-3 relative">
          <div className="flex gap-1 overflow-x-auto" style={{ scrollbarWidth: "none" }}>
            {tabs.map(t => (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className={clsx("tab-pill", tab === t.id && "active")}
              >
                {t.icon}
                {t.label}
                {t.id === "drift" && snapshot.drift_active && (
                  <span style={{ width: 5, height: 5, borderRadius: "50%", background: "#F43F5E",
                    boxShadow: "0 0 4px rgba(244,63,94,0.8)" }} />
                )}
                {t.badge !== undefined && (
                  <span style={{
                    padding: "1px 5px", borderRadius: 20, fontSize: 10, fontWeight: 700,
                    background: "rgba(244,63,94,0.85)", color: "#fff", lineHeight: 1.4,
                    boxShadow: "0 0 8px rgba(244,63,94,0.4)",
                  }}>
                    {t.badge}
                  </span>
                )}
              </button>
            ))}
          </div>
        </div>
      </header>

      {/* ── Main content ────────────────────────────────────────────────── */}
      <main className="max-w-7xl mx-auto px-6 py-6 space-y-6">

        {/* ── OVERVIEW ─────────────────────────────────────────────────── */}
        {tab === "overview" && (
          <>
            {/* Stats row */}
            <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-8 gap-3">
              <div className="lg:col-span-1">
                <StatCard
                  label="Total Calls"
                  value={fmt(snapshot.total_calls, 0)}
                  accent="blue"
                />
              </div>
              <div className="lg:col-span-1">
                <StatCard
                  label="Total Tokens"
                  value={fmt(snapshot.total_tokens, 0)}
                  accent="blue"
                />
              </div>
              <div className="lg:col-span-1">
                <StatCard
                  label="Total Cost"
                  value={`$${snapshot.total_cost_usd.toFixed(4)}`}
                  accent="default"
                />
              </div>
              <div className="lg:col-span-1">
                <StatCard
                  label="Avg Latency"
                  value={`${snapshot.avg_latency_ms.toFixed(0)}ms`}
                  accent={snapshot.avg_latency_ms > 2000 ? "red" : "default"}
                />
              </div>
              <div className="lg:col-span-1">
                <StatCard
                  label="Avg ROI"
                  value={snapshot.avg_roi_score.toFixed(2)}
                  sub="value / kilotoken"
                  accent="green"
                />
              </div>
              <div className="lg:col-span-1">
                <StatCard
                  label="Policies Applied"
                  value={snapshot.policies_applied}
                  accent={snapshot.policies_applied > 0 ? "yellow" : "default"}
                />
              </div>
              <div className="lg:col-span-1">
                <StatCard
                  label="Budget Used"
                  value={snapshot.budget_tokens > 0
                    ? `${snapshot.budget_used_pct.toFixed(1)}%`
                    : "Unlimited"}
                  accent={snapshot.budget_tokens > 0 ? budgetColor : "default"}
                />
              </div>
              <div className="lg:col-span-1">
                <StatCard
                  label="Drift Active"
                  value={snapshot.drift_active ? "YES" : "No"}
                  sub={snapshot.drift_active ? `${snapshot.drift_ratio.toFixed(1)}× baseline` : "stable"}
                  accent={snapshot.drift_active ? "red" : "green"}
                />
              </div>
            </div>

            {/* Budget bar */}
            {snapshot.budget_tokens > 0 && (
              <div className="panel px-5 py-4">
                <div className="flex justify-between mb-3" style={{ fontSize: 12 }}>
                  <span style={{ color: "var(--muted)", fontWeight: 500 }}>Token Budget</span>
                  <span className="mono" style={{ color: "var(--text-3)" }}>
                    {snapshot.total_tokens.toLocaleString()} / {snapshot.budget_tokens.toLocaleString()}
                  </span>
                </div>
                <div style={{ height: 4, background: "rgba(255,255,255,0.05)", borderRadius: 4, overflow: "hidden" }}>
                  <div
                    style={{
                      height: "100%", borderRadius: 4, transition: "width 0.6s ease",
                      width: `${Math.min(100, snapshot.budget_used_pct)}%`,
                      background: snapshot.budget_used_pct > 90
                        ? "linear-gradient(90deg, #F43F5E, #FB7185)"
                        : snapshot.budget_used_pct > 70
                        ? "linear-gradient(90deg, #F59E0B, #FCD34D)"
                        : "linear-gradient(90deg, #7c3aed, #A78BFA)",
                      boxShadow: snapshot.budget_used_pct > 90
                        ? "0 0 8px rgba(244,63,94,0.5)"
                        : "0 0 8px rgba(124,58,237,0.4)",
                    }}
                  />
                </div>
              </div>
            )}

            {/* ROI + Best/Worst agents */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div className="md:col-span-2 panel p-5">
                <h3 style={{ fontSize: 11, color: "var(--muted)", fontWeight: 600, letterSpacing: "0.04em", textTransform: "uppercase", marginBottom: 12 }}>
                  ROI Score (last 50 calls)
                </h3>
                <RoiLineChart points={roiPoints} />
              </div>
              <div className="panel p-5 flex flex-col gap-5">
                <div>
                  <p style={{ fontSize: 11, color: "var(--muted)", fontWeight: 600, letterSpacing: "0.04em", textTransform: "uppercase", marginBottom: 6 }}>Best ROI Agent</p>
                  <p className="mono" style={{ fontSize: 13, color: "var(--c-green)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {snapshot.best_roi_agent || "—"}
                  </p>
                </div>
                <div>
                  <p style={{ fontSize: 11, color: "var(--muted)", fontWeight: 600, letterSpacing: "0.04em", textTransform: "uppercase", marginBottom: 6 }}>Worst ROI Agent</p>
                  <p className="mono" style={{ fontSize: 13, color: "var(--c-red)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {snapshot.worst_roi_agent || "—"}
                  </p>
                </div>
                <div>
                  <p style={{ fontSize: 11, color: "var(--muted)", fontWeight: 600, letterSpacing: "0.04em", textTransform: "uppercase", marginBottom: 6 }}>Drift Ratio</p>
                  <p className="mono" style={{ fontSize: 13, color: snapshot.drift_active ? "var(--c-red)" : "var(--muted)" }}>
                    {snapshot.drift_ratio.toFixed(2)}×
                  </p>
                </div>
              </div>
            </div>

            {/* Charts row */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="panel p-5">
                <h3 style={{ fontSize: 11, color: "var(--muted)", fontWeight: 600, letterSpacing: "0.04em", textTransform: "uppercase", marginBottom: 12 }}>
                  Cost by Model
                </h3>
                <CostByModelChart data={modelCostData} />
              </div>
              <div className="panel p-5">
                <h3 style={{ fontSize: 11, color: "var(--muted)", fontWeight: 600, letterSpacing: "0.04em", textTransform: "uppercase", marginBottom: 12 }}>
                  Tokens by Model
                </h3>
                <TokenPieChart data={modelCostData} />
              </div>
            </div>

            {/* Recent spans preview */}
            <div className="panel">
              <div className="panel-header">
                <h3 style={{ fontSize: 13, fontWeight: 600, color: "var(--text-2)" }}>Recent Spans</h3>
                <button
                  onClick={() => setTab("traces")}
                  style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 12, color: "var(--c-violet-2)" }}
                >
                  View trace tree <ChevronRight className="w-3 h-3" />
                </button>
              </div>
              <TraceTree spans={snapshot.spans.slice(0, 10)} />
            </div>
          </>
        )}

        {/* ── TRACES ───────────────────────────────────────────────────── */}
        {tab === "traces" && (
          <TraceTree spans={snapshot.spans} />
        )}

        {/* ── AGENTS ───────────────────────────────────────────────────── */}
        {tab === "agents" && (
          <AgentTable agents={snapshot.agent_profiles} />
        )}

        {/* ── DRIFT ────────────────────────────────────────────────────── */}
        {tab === "drift" && (
          <DriftAlerts events={snapshot.drift_events} />
        )}

        {/* ── POOLS ────────────────────────────────────────────────────── */}
        {tab === "pools" && (
          <div className="panel p-6">
            <div className="flex items-center gap-3 mb-5">
              <Coins className="w-5 h-5" style={{ color: "var(--c-violet-2)" }} />
              <h2 style={{ fontSize: 15, fontWeight: 600, color: "var(--text)" }}>Budget Pools</h2>
              <span style={{ fontSize: 12, color: "var(--muted)" }}>Shared token budgets across agents</span>
            </div>
            <BudgetPoolPanel pools={budgetPools} />
          </div>
        )}

        {/* ── ZOMBIES ──────────────────────────────────────────────────── */}
        {tab === "zombies" && (
          <div className="panel p-6">
            <div className="flex items-center gap-3 mb-5">
              <Skull className="w-5 h-5 text-yellow-400" />
              <h2 style={{ fontSize: 15, fontWeight: 600, color: "var(--text)" }}>Zombie Loop Terminator</h2>
              <span className="text-xs text-gray-500">Detects & kills repetitive agent loops</span>
            </div>
            <ZombieAlertsPanel alerts={zombieAlerts} />
          </div>
        )}

        {/* ── OUTCOMES ─────────────────────────────────────────────────── */}
        {tab === "outcomes" && (
          <div className="panel p-6">
            <div className="flex items-center gap-3 mb-5">
              <Trophy className="w-5 h-5 text-green-400" />
              <h2 style={{ fontSize: 15, fontWeight: 600, color: "var(--text)" }}>Outcome Attribution & ROI</h2>
              <span style={{ fontSize: 12, color: "var(--muted)" }}>Track business value per LLM call</span>
            </div>
            <OutcomesPanel outcomes={outcomes} stats={outcomeStats} />
          </div>
        )}

        {/* ── MODEL ROUTER ─────────────────────────────────────────────── */}
        {tab === "router" && (
          <div className="panel p-6">
            <div className="flex items-center gap-3 mb-5">
              <GitBranch className="w-5 h-5 text-purple-400" />
              <h2 style={{ fontSize: 15, fontWeight: 600, color: "var(--text)" }}>Model Router</h2>
              <span style={{ fontSize: 12, color: "var(--muted)" }}>Cheapest model that meets quality threshold</span>
            </div>
            <ModelRouterPanel recommendations={modelRecommendations} />
          </div>
        )}

        {/* ── ALERTS ───────────────────────────────────────────────────── */}
        {tab === "alerts" && (
          <div className="panel p-6">
            <div className="flex items-center gap-3 mb-5">
              <Bell className="w-5 h-5 text-yellow-400" />
              <h2 style={{ fontSize: 15, fontWeight: 600, color: "var(--text)" }}>Alert History</h2>
              <span style={{ fontSize: 12, color: "var(--muted)" }}>Last 50 events — configure via /api/alerts/configure</span>
            </div>
            <AlertsPanel alerts={alertHistory} />
          </div>
        )}

        {/* ── TCG ──────────────────────────────────────────────────────── */}
        {tab === "tcg" && (
          <div className="panel">
            <TCGPanel />
          </div>
        )}

        {/* ── FAQ ──────────────────────────────────────────────────────── */}
        {tab === "faq" && (
          <FAQPanel />
        )}

        {/* ── SETTINGS ─────────────────────────────────────────────────── */}
        {tab === "settings" && (
          <SettingsPanel apiKey={undefined} />
        )}
      </main>
    </div>
  );
}

// ── Root ─────────────────────────────────────────────────────────────────────
export default function App() {
  // null = unknown (checking), false = not logged in, string = logged in
  const [authUser, setAuthUser] = useState<string | null | false>(null);

  useEffect(() => {
    fetch("/api/stats", { credentials: "include" })
      .then(r => {
        if (r.status === 401) setAuthUser(false);
        else setAuthUser("authenticated");
      })
      .catch(() => setAuthUser("authenticated")); // server offline → show dashboard anyway
  }, []);

  const handleLogout = useCallback(() => {
    fetch("/auth/logout", { method: "POST", credentials: "include" })
      .finally(() => setAuthUser(false));
  }, []);

  if (authUser === null) return <div className="min-h-screen bg-gray-950" />;
  if (authUser === false) return <LoginPage onLoginSuccess={(u) => setAuthUser(u)} />;
  return <Dashboard onLogout={handleLogout} />;
}
