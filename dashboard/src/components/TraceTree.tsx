import { useState } from "react";
import { ChevronRight, ChevronDown, Zap, ArrowDown } from "lucide-react";
import { clsx } from "clsx";
import type { TraceSpan } from "../types";

// ── Build tree from flat span list ─────────────────────────────────────────

function buildTree(spans: TraceSpan[]): TraceSpan[] {
  const byId = new Map<string, TraceSpan>();
  const roots: TraceSpan[] = [];

  // Clone each span with empty children
  for (const s of spans) {
    byId.set(s.span_id, { ...s, children: [] });
  }

  for (const s of byId.values()) {
    if (s.parent_span_id && byId.has(s.parent_span_id)) {
      byId.get(s.parent_span_id)!.children!.push(s);
    } else {
      roots.push(s);
    }
  }

  return roots;
}

// ── Policy badge ────────────────────────────────────────────────────────────

function PolicyBadge({ action }: { action: string | null }) {
  if (!action) return null;
  const map: Record<string, string> = {
    block:     "badge badge-red",
    downgrade: "badge badge-yellow",
    prune:     "badge badge-purple",
    cache:     "badge badge-blue",
  };
  return <span className={map[action] ?? "badge badge-gray"}>{action}</span>;
}

// ── Single span row ─────────────────────────────────────────────────────────

interface SpanRowProps {
  span: TraceSpan;
  depth: number;
}

function SpanRow({ span, depth }: SpanRowProps) {
  const [open, setOpen] = useState(depth < 2);
  const hasChildren = (span.children?.length ?? 0) > 0;
  const indent = depth * 20;

  const latencyColor =
    span.latency_ms < 500  ? "text-emerald-400" :
    span.latency_ms < 2000 ? "text-yellow-400"  : "text-red-400";

  const roiColor =
    span.roi_score > 5  ? "text-emerald-400" :
    span.roi_score > 1  ? "text-gray-300"    : "text-red-400";

  const ts = new Date(span.timestamp * 1000).toLocaleTimeString();

  return (
    <>
      <tr
        className={clsx(
          "border-b border-gray-800/60 hover:bg-gray-800/40 cursor-pointer transition-colors",
          span.policy_action === "block" && "bg-red-950/20"
        )}
        onClick={() => hasChildren && setOpen(o => !o)}
      >
        {/* Expand icon + name */}
        <td className="py-2 pr-3 pl-4 whitespace-nowrap">
          <div className="flex items-center gap-1" style={{ paddingLeft: indent }}>
            {hasChildren ? (
              open
                ? <ChevronDown className="w-3.5 h-3.5 text-gray-500 shrink-0" />
                : <ChevronRight className="w-3.5 h-3.5 text-gray-500 shrink-0" />
            ) : (
              <span className="w-3.5 h-3.5 shrink-0" />
            )}
            {/* Connector line for children */}
            {depth > 0 && (
              <ArrowDown className="w-3 h-3 text-gray-700 shrink-0" />
            )}
            <span className="font-mono text-xs text-gray-200 truncate max-w-[180px]">
              {span.agent_id || "(root)"}
            </span>
          </div>
        </td>

        <td className="py-2 px-3 text-xs text-gray-400 font-mono">{span.model}</td>
        <td className="py-2 px-3 text-xs text-gray-400">{span.framework}</td>
        <td className="py-2 px-3 text-xs font-mono text-right">
          <span className="text-blue-300">{span.in_tokens.toLocaleString()}</span>
          <span className="text-gray-600 mx-1">+</span>
          <span className="text-purple-300">{span.out_tokens.toLocaleString()}</span>
        </td>
        <td className={clsx("py-2 px-3 text-xs font-mono text-right", latencyColor)}>
          {span.latency_ms.toFixed(0)}ms
        </td>
        <td className="py-2 px-3 text-xs font-mono text-right text-orange-300">
          ${span.cost_usd.toFixed(5)}
        </td>
        <td className={clsx("py-2 px-3 text-xs font-mono text-right", roiColor)}>
          {span.roi_score.toFixed(2)}
        </td>
        <td className="py-2 px-3 text-center">
          <PolicyBadge action={span.policy_action} />
        </td>
        <td className="py-2 px-3 text-xs text-gray-600 font-mono">{ts}</td>
      </tr>

      {/* Recursively render children */}
      {open && span.children?.map(child => (
        <SpanRow key={child.span_id} span={child} depth={depth + 1} />
      ))}
    </>
  );
}

// ── Main TraceTree component ────────────────────────────────────────────────

interface Props {
  spans: TraceSpan[];
}

export function TraceTree({ spans }: Props) {
  const roots = buildTree(spans);
  const [filter, setFilter] = useState("");

  const filtered = filter
    ? roots.filter(s =>
        s.agent_id.includes(filter) ||
        s.model.includes(filter) ||
        s.framework.includes(filter)
      )
    : roots;

  return (
    <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden">
      {/* Header */}
      <div className="flex items-center justify-between px-5 py-3 border-b border-gray-800">
        <div className="flex items-center gap-2">
          <Zap className="w-4 h-4 text-brand-400" />
          <h2 className="text-sm font-semibold text-gray-200">Trace Tree</h2>
          <span className="badge badge-blue">{spans.length} spans</span>
        </div>
        <input
          type="text"
          placeholder="Filter by agent / model / framework…"
          value={filter}
          onChange={e => setFilter(e.target.value)}
          className="text-xs bg-gray-800 border border-gray-700 rounded px-3 py-1.5
                     text-gray-300 placeholder-gray-600 focus:outline-none focus:border-brand-500 w-64"
        />
      </div>

      {/* Table */}
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-gray-500 uppercase tracking-wider border-b border-gray-800">
              <th className="py-2 pl-4 pr-3 font-medium">Agent / Span</th>
              <th className="py-2 px-3 font-medium">Model</th>
              <th className="py-2 px-3 font-medium">Framework</th>
              <th className="py-2 px-3 font-medium text-right">Tokens (in+out)</th>
              <th className="py-2 px-3 font-medium text-right">Latency</th>
              <th className="py-2 px-3 font-medium text-right">Cost</th>
              <th className="py-2 px-3 font-medium text-right">ROI</th>
              <th className="py-2 px-3 font-medium text-center">Policy</th>
              <th className="py-2 px-3 font-medium">Time</th>
            </tr>
          </thead>
          <tbody>
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={9} className="py-12 text-center text-gray-600 text-sm">
                  {spans.length === 0
                    ? "No spans yet — make an LLM call to see traces appear here"
                    : "No spans match your filter"}
                </td>
              </tr>
            ) : (
              filtered.map(span => (
                <SpanRow key={span.span_id} span={span} depth={0} />
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
