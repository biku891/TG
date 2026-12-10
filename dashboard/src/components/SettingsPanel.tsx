/**
 * SettingsPanel — full runtime configuration UI.
 * All settings POST to /api/settings and take effect immediately.
 * No code or .env changes required.
 */
import { useState, useEffect } from "react";
import { Save, RefreshCw, Eye, EyeOff, CheckCircle, XCircle } from "lucide-react";
import { clsx } from "clsx";

interface RuntimeSettings {
  // Core
  policy_mode: string;
  // Budget
  budget_tokens: number;
  budget_window_seconds: number;
  // Cost limits
  max_cost_per_call_usd: number;
  max_cost_total_usd: number;
  // Drift
  drift_threshold: number;
  drift_baseline_calls: number;
  // Features
  enable_roi_scoring: boolean;
  enable_fingerprinting: boolean;
  enable_drift_detection: boolean;
  enable_cache_injection: boolean;
  // Thresholds
  value_score_low_threshold: number;
  roi_ewma_alpha: number;
  context_bloat_ratio: number;
  // TCG
  enable_tcg: boolean;
  tcg_amplification_threshold: number;
  // Downgrade models
  downgrade_model_openai: string;
  downgrade_model_anthropic: string;
  downgrade_model_google: string;
  // Auth
  auth_enabled: boolean;
  // Logging
  log_level: string;
  log_json: boolean;
}

const POLICY_MODES = ["observer", "balanced", "aggressive", "quality"] as const;
const LOG_LEVELS   = ["DEBUG", "INFO", "WARNING", "ERROR"] as const;

function Label({ children, hint }: { children: React.ReactNode; hint?: string }) {
  return (
    <div className="mb-1">
      <span className="text-xs font-medium text-gray-300">{children}</span>
      {hint && <p className="text-xs text-gray-600 mt-0.5">{hint}</p>}
    </div>
  );
}

function Toggle({
  value, onChange, label, hint,
}: { value: boolean; onChange: (v: boolean) => void; label: string; hint?: string }) {
  return (
    <div className="flex items-start justify-between gap-4">
      <div>
        <p className="text-xs font-medium text-gray-300">{label}</p>
        {hint && <p className="text-xs text-gray-600 mt-0.5">{hint}</p>}
      </div>
      <button
        onClick={() => onChange(!value)}
        className={clsx(
          "relative inline-flex h-5 w-9 flex-shrink-0 rounded-full transition-colors focus:outline-none",
          value ? "bg-brand-600" : "bg-gray-700"
        )}
      >
        <span
          className={clsx(
            "inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform mt-0.5",
            value ? "translate-x-4" : "translate-x-0.5"
          )}
        />
      </button>
    </div>
  );
}

function NumberInput({
  value, onChange, min, max, step = 1, placeholder,
}: { value: number; onChange: (v: number) => void; min?: number; max?: number; step?: number; placeholder?: string }) {
  return (
    <input
      type="number"
      value={value === 0 ? "" : value}
      onChange={e => onChange(e.target.value === "" ? 0 : Number(e.target.value))}
      min={min}
      max={max}
      step={step}
      placeholder={placeholder ?? "0 = unlimited"}
      className="w-full text-xs bg-gray-800 border border-gray-700 rounded px-3 py-2 text-gray-300
                 placeholder-gray-600 focus:outline-none focus:border-brand-500 font-mono"
    />
  );
}

function TextInput({
  value, onChange, placeholder,
}: { value: string; onChange: (v: string) => void; placeholder?: string }) {
  return (
    <input
      type="text"
      value={value}
      onChange={e => onChange(e.target.value)}
      placeholder={placeholder}
      className="w-full text-xs bg-gray-800 border border-gray-700 rounded px-3 py-2 text-gray-300
                 placeholder-gray-600 focus:outline-none focus:border-brand-500 font-mono"
    />
  );
}

function Select({ value, onChange, options }: { value: string; onChange: (v: string) => void; options: readonly string[] }) {
  return (
    <select
      value={value}
      onChange={e => onChange(e.target.value)}
      className="w-full text-xs bg-gray-800 border border-gray-700 rounded px-3 py-2 text-gray-300
                 focus:outline-none focus:border-brand-500"
    >
      {options.map(o => (
        <option key={o} value={o}>{o}</option>
      ))}
    </select>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="bg-gray-900 border border-gray-800 rounded-xl p-5 space-y-4">
      <h3 className="text-sm font-semibold text-gray-200 border-b border-gray-800 pb-2">{title}</h3>
      {children}
    </div>
  );
}

export function SettingsPanel({ apiKey }: { apiKey?: string }) {
  const [settings, setSettings] = useState<RuntimeSettings | null>(null);
  const [draft, setDraft]       = useState<RuntimeSettings | null>(null);
  const [loading, setLoading]   = useState(false);
  const [saving, setSaving]     = useState(false);
  const [status, setStatus]     = useState<"idle" | "saved" | "error">("idle");
  const [showApiKey, setShowApiKey] = useState(false);

  const headers: HeadersInit = apiKey
    ? { "Content-Type": "application/json", "X-API-Key": apiKey }
    : { "Content-Type": "application/json" };

  async function fetchSettings() {
    setLoading(true);
    try {
      const r = await fetch("/api/settings", { headers });
      if (!r.ok) throw new Error(await r.text());
      const data: RuntimeSettings = await r.json();
      setSettings(data);
      setDraft(data);
    } catch (e) {
      console.error("Failed to fetch settings", e);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { fetchSettings(); }, [apiKey]);

  async function save() {
    if (!draft) return;
    setSaving(true);
    setStatus("idle");
    try {
      const r = await fetch("/api/settings", {
        method: "POST",
        headers,
        body: JSON.stringify(draft),
      });
      if (!r.ok) throw new Error(await r.text());
      const updated: RuntimeSettings = await r.json();
      setSettings(updated);
      setDraft(updated);
      setStatus("saved");
      setTimeout(() => setStatus("idle"), 3000);
    } catch (e) {
      console.error("Save failed", e);
      setStatus("error");
    } finally {
      setSaving(false);
    }
  }

  function patch<K extends keyof RuntimeSettings>(key: K, value: RuntimeSettings[K]) {
    setDraft(d => d ? { ...d, [key]: value } : d);
  }

  const changed = JSON.stringify(draft) !== JSON.stringify(settings);

  if (loading || !draft) {
    return (
      <div className="flex items-center justify-center h-48 text-gray-600 text-sm">
        <RefreshCw className="w-4 h-4 mr-2 animate-spin" /> Loading settings…
      </div>
    );
  }

  return (
    <div className="space-y-5">

      {/* ── Save bar ───────────────────────────────────────────────────────── */}
      <div className={clsx(
        "flex items-center justify-between bg-gray-900 border rounded-xl px-5 py-3 transition-colors",
        changed ? "border-brand-700" : "border-gray-800"
      )}>
        <div className="text-xs text-gray-400">
          {status === "saved" && (
            <span className="text-emerald-400 flex items-center gap-1.5">
              <CheckCircle className="w-3.5 h-3.5" /> Settings applied — no restart needed
            </span>
          )}
          {status === "error" && (
            <span className="text-red-400 flex items-center gap-1.5">
              <XCircle className="w-3.5 h-3.5" /> Save failed — check console
            </span>
          )}
          {status === "idle" && (changed ? "Unsaved changes" : "All settings saved")}
        </div>
        <div className="flex gap-2">
          <button
            onClick={fetchSettings}
            className="text-xs text-gray-500 hover:text-gray-300 flex items-center gap-1"
          >
            <RefreshCw className="w-3.5 h-3.5" /> Reload
          </button>
          <button
            onClick={save}
            disabled={!changed || saving}
            className={clsx(
              "flex items-center gap-1.5 px-4 py-1.5 rounded text-xs font-medium transition-colors",
              changed && !saving
                ? "bg-brand-600 hover:bg-brand-500 text-white"
                : "bg-gray-800 text-gray-600 cursor-not-allowed"
            )}
          >
            <Save className="w-3.5 h-3.5" />
            {saving ? "Saving…" : "Save & Apply"}
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-5">

        {/* ── Policy ─────────────────────────────────────────────────────── */}
        <Section title="🛡 Policy Mode">
          <div className="space-y-3">
            {POLICY_MODES.map(mode => (
              <label key={mode} className="flex items-start gap-3 cursor-pointer group">
                <input
                  type="radio"
                  name="policy_mode"
                  value={mode}
                  checked={draft.policy_mode === mode}
                  onChange={() => patch("policy_mode", mode)}
                  className="mt-0.5 accent-brand-500"
                />
                <div>
                  <span className="text-xs font-medium text-gray-300 capitalize">{mode}</span>
                  <p className="text-xs text-gray-600">
                    {mode === "observer"   && "Watch only — log everything, intervene nothing"}
                    {mode === "balanced"   && "Prune context bloat, downgrade low-value calls"}
                    {mode === "aggressive" && "Block over-budget calls, hard token enforcement"}
                    {mode === "quality"    && "Block downgrades — maintain model quality always"}
                  </p>
                </div>
              </label>
            ))}
          </div>
        </Section>

        {/* ── Token Budget ───────────────────────────────────────────────── */}
        <Section title="💰 Token Budget">
          <div>
            <Label hint="Max tokens per budget window. 0 = unlimited.">Token Limit</Label>
            <NumberInput
              value={draft.budget_tokens}
              onChange={v => patch("budget_tokens", v)}
              min={0}
              step={100000}
              placeholder="0 = unlimited"
            />
          </div>
          <div>
            <Label hint="Budget resets every N seconds (3600 = 1 hr).">Window (seconds)</Label>
            <NumberInput
              value={draft.budget_window_seconds}
              onChange={v => patch("budget_window_seconds", v)}
              min={60}
              step={60}
              placeholder="3600"
            />
          </div>
          <div>
            <Label hint="Max USD cost per single LLM call. 0 = unlimited.">Max Cost / Call (USD)</Label>
            <NumberInput
              value={draft.max_cost_per_call_usd}
              onChange={v => patch("max_cost_per_call_usd", v)}
              min={0}
              step={0.01}
              placeholder="0 = unlimited"
            />
          </div>
          <div>
            <Label hint="Max total USD cost across the budget window. 0 = unlimited.">Max Total Cost (USD)</Label>
            <NumberInput
              value={draft.max_cost_total_usd}
              onChange={v => patch("max_cost_total_usd", v)}
              min={0}
              step={0.5}
              placeholder="0 = unlimited"
            />
          </div>
        </Section>

        {/* ── Drift Detection ────────────────────────────────────────────── */}
        <Section title="📈 Drift Detection">
          <Toggle
            value={draft.enable_drift_detection}
            onChange={v => patch("enable_drift_detection", v)}
            label="Enable Drift Detection"
            hint="Alert when token usage spikes vs baseline"
          />
          <div>
            <Label hint="Alert when call tokens exceed baseline by this multiple (e.g. 2.5 = 150% spike).">
              Drift Threshold (×)
            </Label>
            <NumberInput
              value={draft.drift_threshold}
              onChange={v => patch("drift_threshold", v)}
              min={1.1}
              max={10}
              step={0.1}
              placeholder="2.5"
            />
          </div>
          <div>
            <Label hint="Minimum calls needed before drift detection activates.">
              Baseline Warmup Calls
            </Label>
            <NumberInput
              value={draft.drift_baseline_calls}
              onChange={v => patch("drift_baseline_calls", v)}
              min={3}
              max={50}
              placeholder="5"
            />
          </div>
        </Section>

        {/* ── ROI & Value Scoring ────────────────────────────────────────── */}
        <Section title="📊 ROI & Value Scoring">
          <Toggle
            value={draft.enable_roi_scoring}
            onChange={v => patch("enable_roi_scoring", v)}
            label="Enable ROI Scoring"
            hint="Score every call: value_score / (tokens / 1000)"
          />
          <div>
            <Label hint="Calls below this value score get downgraded to a cheaper model.">
              Low Value Threshold (0–1)
            </Label>
            <NumberInput
              value={draft.value_score_low_threshold}
              onChange={v => patch("value_score_low_threshold", v)}
              min={0.05}
              max={0.95}
              step={0.05}
              placeholder="0.3"
            />
          </div>
          <div>
            <Label hint="EWMA smoothing factor for ROI. Higher = reacts faster to recent calls.">
              ROI EWMA Alpha (0–1)
            </Label>
            <NumberInput
              value={draft.roi_ewma_alpha}
              onChange={v => patch("roi_ewma_alpha", v)}
              min={0.05}
              max={0.95}
              step={0.05}
              placeholder="0.2"
            />
          </div>
        </Section>

        {/* ── Agent Fingerprinting ───────────────────────────────────────── */}
        <Section title="🔍 Agent Fingerprinting">
          <Toggle
            value={draft.enable_fingerprinting}
            onChange={v => patch("enable_fingerprinting", v)}
            label="Enable Fingerprinting"
            hint="Auto-detect agent patterns: RAG, ReAct, writer-critic, etc."
          />
          <Toggle
            value={draft.enable_cache_injection}
            onChange={v => patch("enable_cache_injection", v)}
            label="Enable Cache Injection"
            hint="Return cached results for repeated low-value calls"
          />
          <div>
            <Label hint="If input tokens / context window exceeds this, prune the context.">
              Context Bloat Ratio (0–1)
            </Label>
            <NumberInput
              value={draft.context_bloat_ratio}
              onChange={v => patch("context_bloat_ratio", v)}
              min={0.1}
              max={0.99}
              step={0.05}
              placeholder="0.75"
            />
          </div>
        </Section>

        {/* ── Token Causality Graph ─────────────────────────────────────── */}
        <Section title="🔗 Token Causality Graph (TCG)">
          <Toggle
            value={draft.enable_tcg}
            onChange={v => patch("enable_tcg", v)}
            label="Enable TCG"
            hint="Track how each agent's output amplifies downstream token usage"
          />
          <div>
            <Label hint="Fire an AmplificationAlert when downstream tokens ÷ upstream output exceeds this. Default: 5.0×">
              Amplification Threshold (×)
            </Label>
            <NumberInput
              value={draft.tcg_amplification_threshold}
              onChange={v => patch("tcg_amplification_threshold", v)}
              min={1.1}
              max={50}
              step={0.5}
              placeholder="5.0"
            />
          </div>
          <p className="text-xs text-gray-600">
            View the live graph on the <strong className="text-gray-400">Graph tab</strong>.
            Lower threshold = more sensitive alerts.
          </p>
        </Section>

        {/* ── Downgrade Models ───────────────────────────────────────────── */}
        <Section title="⬇ Downgrade Models">
          <p className="text-xs text-gray-600 -mt-2">
            When a call is downgraded, it switches to these cheaper fallback models automatically.
          </p>
          <div>
            <Label>OpenAI fallback</Label>
            <TextInput
              value={draft.downgrade_model_openai}
              onChange={v => patch("downgrade_model_openai", v)}
              placeholder="gpt-4o-mini"
            />
          </div>
          <div>
            <Label>Anthropic fallback</Label>
            <TextInput
              value={draft.downgrade_model_anthropic}
              onChange={v => patch("downgrade_model_anthropic", v)}
              placeholder="claude-haiku-3-5"
            />
          </div>
          <div>
            <Label>Google fallback</Label>
            <TextInput
              value={draft.downgrade_model_google}
              onChange={v => patch("downgrade_model_google", v)}
              placeholder="gemini-1.5-flash"
            />
          </div>
        </Section>

        {/* ── Authentication ─────────────────────────────────────────────── */}
        <Section title="🔐 Authentication">
          <Toggle
            value={draft.auth_enabled}
            onChange={v => patch("auth_enabled", v)}
            label="Require API Key"
            hint="Protects the dashboard and /api/* endpoints"
          />
          <div>
            <Label hint="Your dashboard API key. Store securely — shown here once.">API Key</Label>
            <div className="flex gap-2">
              <input
                type={showApiKey ? "text" : "password"}
                value="tg-••••••••••••••••"
                readOnly
                className="flex-1 text-xs bg-gray-800 border border-gray-700 rounded px-3 py-2
                           text-gray-500 font-mono focus:outline-none cursor-not-allowed"
              />
              <button
                onClick={() => setShowApiKey(s => !s)}
                className="p-2 bg-gray-800 border border-gray-700 rounded hover:bg-gray-700 transition-colors"
              >
                {showApiKey
                  ? <EyeOff className="w-3.5 h-3.5 text-gray-400" />
                  : <Eye className="w-3.5 h-3.5 text-gray-400" />
                }
              </button>
            </div>
            <p className="text-xs text-gray-600 mt-1.5">
              Retrieve via CLI: <code className="font-mono">token-governor api-key</code>
            </p>
          </div>
        </Section>

        {/* ── Logging ────────────────────────────────────────────────────── */}
        <Section title="📋 Logging">
          <div>
            <Label hint="Minimum log severity level.">Log Level</Label>
            <Select
              value={draft.log_level}
              onChange={v => patch("log_level", v)}
              options={LOG_LEVELS}
            />
          </div>
          <Toggle
            value={draft.log_json}
            onChange={v => patch("log_json", v)}
            label="JSON Log Format"
            hint="Structured JSON logs (great for Datadog / CloudWatch)"
          />
        </Section>

      </div>
    </div>
  );
}
