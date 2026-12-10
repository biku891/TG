"""
Async HTTP dashboard server built with Python's built-in http.server + asyncio.
No external web framework required — zero extra dependencies.

Endpoints:
  GET  /             → React dashboard SPA (served from dashboard/dist/)
  GET  /api/stats    → JSON snapshot (new shape for React frontend)
  GET  /stream       → SSE event stream
  GET  /metrics      → Prometheus metrics
  GET  /health       → {"status": "ok"}
  GET  /stats        → JSON snapshot (legacy alias, same as /api/stats)
  POST /api/emit     → Record a call from an external process (agent integration)
"""
from __future__ import annotations

import json
import mimetypes
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from token_governor.auth import (
    AuthenticationError,
    extract_api_key_from_headers,
    extract_api_key_from_query,
    extract_session_token,
    verify_api_key,
    validate_session,
    create_session,
    revoke_session,
    verify_credentials,
)
from token_governor.logging_config import get_logger
from token_governor.metrics import render_metrics

logger = get_logger("token_governor.dashboard")

# React build lives at <repo>/dashboard/dist/
_DIST_DIR = Path(__file__).parent.parent / "dashboard" / "dist"

# ── Settings read/write helpers ───────────────────────────────────────────────

#: Fields the React dashboard may read and write via /api/settings
_EDITABLE_FIELDS = {
    "policy_mode", "budget_tokens", "budget_window_seconds",
    "max_cost_per_call_usd", "max_cost_total_usd",
    "drift_threshold", "drift_baseline_calls",
    "enable_roi_scoring", "enable_fingerprinting",
    "enable_drift_detection", "enable_cache_injection",
    "value_score_low_threshold", "roi_ewma_alpha", "context_bloat_ratio",
    "downgrade_model_openai", "downgrade_model_anthropic",
    "downgrade_model_google", "downgrade_model_groq",
    "auth_enabled", "log_level", "log_json",
    "enable_tcg", "tcg_amplification_threshold",
}


def _settings_to_dict(settings: Any) -> dict:
    """Serialize editable fields from a Settings object."""
    result: dict = {}
    for field in _EDITABLE_FIELDS:
        val = getattr(settings, field, None)
        # Enums → their string value
        result[field] = val.value if hasattr(val, "value") else val
    return result


def _apply_settings(settings: Any, governor: Any, updates: dict) -> dict:
    """
    Apply a partial dict of settings to the live settings object.
    Uses object.__setattr__ to bypass Pydantic's frozen-model protection
    on individual fields that are mutable at runtime.
    """
    from token_governor.config import PolicyMode, LogLevel

    type_coercions: dict[str, Any] = {
        "policy_mode": lambda v: PolicyMode(v),
        "log_level":   lambda v: LogLevel(v),
        "budget_tokens":              int,
        "budget_window_seconds":      int,
        "drift_baseline_calls":       int,
        "max_cost_per_call_usd":      float,
        "max_cost_total_usd":         float,
        "drift_threshold":            float,
        "value_score_low_threshold":  float,
        "roi_ewma_alpha":             float,
        "context_bloat_ratio":        float,
        "enable_roi_scoring":         bool,
        "enable_fingerprinting":      bool,
        "enable_drift_detection":     bool,
        "enable_cache_injection":     bool,
        "enable_tcg":                 bool,
        "tcg_amplification_threshold": float,
        "auth_enabled":               bool,
        "log_json":                   bool,
    }

    for key, raw_value in updates.items():
        if key not in _EDITABLE_FIELDS:
            continue  # silently ignore unknown or protected fields
        coerce = type_coercions.get(key, lambda v: v)
        try:
            value = coerce(raw_value)
        except (ValueError, KeyError) as exc:
            raise ValueError(f"Invalid value for {key!r}: {raw_value!r} — {exc}") from exc

        # Pydantic v2 models use model_config frozen=False by default
        # but we set via object.__setattr__ to skip any validator overhead
        try:
            object.__setattr__(settings, key, value)
        except Exception:
            setattr(settings, key, value)  # fallback for non-frozen models

    # Apply policy_mode change to governor immediately
    if "policy_mode" in updates and hasattr(governor, "_settings"):
        try:
            object.__setattr__(governor._settings, "policy_mode", settings.policy_mode)
        except Exception:
            pass

    logger.info("settings_updated", fields=list(updates.keys()))
    return _settings_to_dict(settings)


def _find_react_file(url_path: str) -> Optional[Path]:
    """
    Resolve a URL path to a file inside the React dist directory.
    Falls back to index.html for SPA client-side routing.
    """
    if not _DIST_DIR.exists():
        return None
    # Strip leading slash
    rel = url_path.lstrip("/") or "index.html"
    candidate = _DIST_DIR / rel
    if candidate.exists() and candidate.is_file():
        return candidate
    # SPA fallback: return index.html for any non-asset path
    if not rel.startswith("assets/"):
        index = _DIST_DIR / "index.html"
        return index if index.exists() else None
    return None


class _Handler(BaseHTTPRequestHandler):
    """Synchronous HTTP handler (runs in a thread pool)."""

    governor: Any = None
    settings: Any = None

    def log_message(self, fmt: str, *args: Any) -> None:  # type: ignore[override]
        logger.debug("http_request", path=self.path, args=args)

    def _send_cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, X-API-Key")

    def _auth(self) -> bool:
        if not self.settings.auth_enabled:
            return True

        headers_dict = dict(self.headers)
        parsed = urlparse(self.path)

        # 1. Accept session cookie (username/password login)
        session_token = extract_session_token(headers_dict, parsed.query or "")
        if session_token and validate_session(session_token):
            return True

        # 2. Accept API key (programmatic / legacy)
        provided = extract_api_key_from_headers(headers_dict)
        if provided is None:
            provided = extract_api_key_from_query(parsed.query or "")
        try:
            verify_api_key(provided, self.settings.api_key, auth_enabled=True)
            return True
        except AuthenticationError as exc:
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self._send_cors()
            self.end_headers()
            self.wfile.write(json.dumps({"error": str(exc), "login_required": True}).encode())
            return False

    def do_OPTIONS(self) -> None:
        """CORS preflight — React dev server calls this."""
        self.send_response(204)
        self._send_cors()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()

    def _read_body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(length)) if length else {}

    def _json_ok(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self._send_cors()
        self.end_headers()
        self.wfile.write(body)

    def _json_err(self, msg: str, status: int = 400) -> None:
        self._json_ok({"error": msg}, status)

    def do_POST(self) -> None:
        path = urlparse(self.path).path

        # ── Feature #4: Budget Pool management ───────────────────────────────
        if path == "/api/pool/create":
            try:
                body = self._read_body()
                result = self.governor.create_pool(
                    pool_id=str(body["pool_id"]),
                    name=str(body.get("name", body["pool_id"])),
                    budget_tokens=int(body["budget_tokens"]),
                    throttle_at_pct=float(body.get("throttle_at_pct", 80.0)),
                )
                self._json_ok({"ok": True, "pool": result})
            except Exception as exc:
                self._json_err(str(exc))
            return

        if path == "/api/pool/reset":
            try:
                body = self._read_body()
                ok = self.governor.reset_pool(str(body["pool_id"]))
                self._json_ok({"ok": ok})
            except Exception as exc:
                self._json_err(str(exc))
            return

        if path == "/api/pool/delete":
            try:
                body = self._read_body()
                ok = self.governor.delete_pool(str(body["pool_id"]))
                self._json_ok({"ok": ok})
            except Exception as exc:
                self._json_err(str(exc))
            return

        if path == "/api/pool/register":
            try:
                body = self._read_body()
                ok = self.governor.register_agent_to_pool(
                    str(body["pool_id"]), str(body["agent_id"])
                )
                self._json_ok({"ok": ok})
            except Exception as exc:
                self._json_err(str(exc))
            return

        # ── Feature #1: Zombie session reset ─────────────────────────────────
        if path == "/api/zombie/reset":
            try:
                body = self._read_body()
                self.governor.reset_zombie_session(
                    str(body["agent_id"]),
                    str(body.get("session_id", "")),
                )
                self._json_ok({"ok": True})
            except Exception as exc:
                self._json_err(str(exc))
            return

        # ── Multi-project: create / delete ────────────────────────────────────
        if path == "/api/project/create":
            if not self._auth():
                return
            try:
                from token_governor.projects import registry
                body = self._read_body()
                name = str(body.get("name", "")).strip()
                if not name:
                    self._json_err("'name' is required", 400)
                    return
                registry.get_or_create(name)
                self._json_ok({"ok": True, "project": name,
                               "projects": registry.list_projects()})
            except Exception as exc:
                self._json_err(str(exc))
            return

        if path == "/api/project/delete":
            if not self._auth():
                return
            try:
                from token_governor.projects import registry
                body = self._read_body()
                name = str(body.get("name", ""))
                ok = registry.delete(name)
                self._json_ok({"ok": ok, "projects": registry.list_projects()})
            except Exception as exc:
                self._json_err(str(exc))
            return

        # ── Alerts configuration ──────────────────────────────────────────────
        if path == "/api/alerts/configure":
            if not self._auth():
                return
            try:
                from token_governor.alerts import AlertConfig
                body = self._read_body()
                cfg = AlertConfig(**{k: v for k, v in body.items()
                                     if hasattr(AlertConfig, k)})
                self.governor.configure_alerts(cfg)
                self._json_ok({"ok": True})
            except Exception as exc:
                self._json_err(str(exc))
            return

        # ── Feature #2: Outcome resolution ───────────────────────────────────
        if path == "/api/outcome":
            try:
                body = self._read_body()
                result = self.governor.resolve_outcome(
                    outcome_id=str(body["outcome_id"]),
                    value_usd=float(body.get("value_usd", 0.0)),
                    description=str(body.get("description", "")),
                )
                self._json_ok({"ok": True, "outcome": result})
            except Exception as exc:
                self._json_err(str(exc))
            return

        if path == "/api/settings":
            if not self._auth():
                return
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length)
                updates = json.loads(body)
                updated = _apply_settings(self.settings, self.governor, updates)
                resp = json.dumps(updated).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self._send_cors()
                self.end_headers()
                self.wfile.write(resp)
            except Exception as exc:
                logger.error("settings_update_failed", error=str(exc))
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self._send_cors()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(exc)}).encode())
            return

        # ── Auth: login / logout ──────────────────────────────────────────────
        if path == "/auth/login":
            try:
                body = self._read_body()
                username = str(body.get("username", ""))
                password = str(body.get("password", ""))
                expected_user = self.settings.auth_username
                expected_pass = self.settings.auth_password
                if verify_credentials(username, password, expected_user, expected_pass):
                    token = create_session(username)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header(
                        "Set-Cookie",
                        f"tg_session={token}; HttpOnly; Path=/; SameSite=Lax"
                    )
                    self._send_cors()
                    self.end_headers()
                    self.wfile.write(json.dumps({"ok": True, "username": username}).encode())
                else:
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self._send_cors()
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": "Invalid credentials"}).encode())
            except Exception as exc:
                self._json_err(str(exc))
            return

        if path == "/auth/logout":
            headers_dict = dict(self.headers)
            parsed = urlparse(self.path)
            token = extract_session_token(headers_dict, parsed.query or "")
            revoke_session(token)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header(
                "Set-Cookie",
                "tg_session=; HttpOnly; Path=/; Max-Age=0; SameSite=Lax"
            )
            self._send_cors()
            self.end_headers()
            self.wfile.write(json.dumps({"ok": True}).encode())
            return

        if path == "/api/emit":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body   = json.loads(self.rfile.read(length))
                kwargs: dict = dict(
                    in_tokens  = int(body.get("in_tokens",  0)),
                    out_tokens = int(body.get("out_tokens", 0)),
                    model      = str(body.get("model",      "unknown")),
                    framework  = str(body.get("framework",  "custom")),
                    agent_id   = str(body.get("agent_id",   "default")),
                    task_type  = str(body.get("task_type",  "generation")),
                    latency_ms = float(body.get("latency_ms", 0)),
                    value_hint = float(body.get("value_hint", 0.5)),
                    metadata   = body.get("metadata", {}),
                )
                if body.get("caused_by"):
                    kwargs["caused_by"] = str(body["caused_by"])
                record = self.governor.emit(**kwargs)
                # Debug: log TCG state after each emit
                edge_count = len(self.governor.tcg._edges)
                logger.info("emit_ok", agent=kwargs["agent_id"],
                            caused_by=kwargs.get("caused_by"), tcg_edges=edge_count)
                resp = json.dumps({"ok": True, "call_id": record.call_id}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self._send_cors()
                self.end_headers()
                self.wfile.write(resp)
            except Exception as exc:
                logger.error("emit_failed", error=str(exc))
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self._send_cors()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(exc)}).encode())
            return

        self.send_response(404)
        self.end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path

        # ── Health (no auth) ──────────────────────────────────────────────────
        if path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._send_cors()
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
            return

        # ── Prometheus metrics (no auth) ──────────────────────────────────────
        if path == "/metrics":
            body, content_type = render_metrics()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.end_headers()
            self.wfile.write(body)
            return

        # ── SSE stream (auth required) ────────────────────────────────────────
        if path == "/stream":
            if not self._auth():
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self._send_cors()
            self.end_headers()

            # Send initial snapshot wrapped in {type, data} envelope
            snap = self.governor.get_stats()
            try:
                envelope = json.dumps({"type": "snapshot", "data": snap}, default=str)
                self.wfile.write(("data: " + envelope + "\n\n").encode())
                self.wfile.flush()
            except BrokenPipeError:
                return

            import queue as _q

            q: _q.Queue[str] = _q.Queue(maxsize=100)
            with self.governor._lock:
                self.governor._sync_sse_subscribers.append(q)

            keepalive = self.settings.sse_keepalive_seconds
            try:
                while True:
                    try:
                        payload = q.get(timeout=keepalive)
                        self.wfile.write(payload.encode())
                        self.wfile.flush()
                    except _q.Empty:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                with self.governor._lock:
                    try:
                        self.governor._sync_sse_subscribers.remove(q)
                    except ValueError:
                        pass
            return

        # ── JSON stats API (auth required) ────────────────────────────────────
        if path in ("/api/stats", "/stats"):
            if not self._auth():
                return
            snap = self.governor.get_stats()
            body = json.dumps(snap, default=str).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._send_cors()
            self.end_headers()
            self.wfile.write(body)
            return

        # ── Feature #4: Pool status ───────────────────────────────────────────
        if path == "/api/pools":
            if not self._auth():
                return
            self._json_ok(self.governor.budget_ledger.all_pools_dict())
            return

        if path.startswith("/api/pool/"):
            if not self._auth():
                return
            pool_id = path[len("/api/pool/"):]
            status = self.governor.check_pool(pool_id)
            self._json_ok(status)
            return

        # ── Feature #4: Token Causality Graph ────────────────────────────────
        if path == "/api/tcg/debug":
            # Raw internal TCG state for diagnostics — no auth required
            tcg = self.governor.tcg
            with tcg._lock:
                raw_edges = {
                    f"{k[0]}->{k[1]}": {
                        "call_count": v.call_count,
                        "total_upstream_out_tokens": v.total_upstream_out_tokens,
                        "total_downstream_tokens": v.total_downstream_tokens,
                        "amplification_ratio": round(v.amplification_ratio, 3),
                    }
                    for k, v in tcg._edges.items()
                }
                reg_size = len(tcg._call_registry)
                total_causal = tcg._total_causal
                total_root = tcg._total_root
                pending_alerts = len(tcg._pending_alerts)
            self._json_ok({
                "edges_count": len(raw_edges),
                "total_causal_calls": total_causal,
                "total_root_calls": total_root,
                "pending_alerts": pending_alerts,
                "call_registry_size": reg_size,
                "edges": raw_edges,
            })
            return

        if path == "/api/tcg":
            if not self._auth():
                return
            summary = self.governor.tcg.get_summary()
            graph   = self.governor.tcg.get_graph()
            alerts  = list(self.governor.tcg._pending_alerts)   # peek, don't drain
            edges = []
            for upstream, edge_list in graph.items():
                for e in edge_list:
                    edges.append({
                        "upstream_agent":           e.upstream_agent,
                        "downstream_agent":         e.downstream_agent,
                        "call_count":               e.call_count,
                        "amplification_ratio":      round(e.amplification_ratio, 2),
                        "cascade_cost_tokens":      e.cascade_cost_tokens,
                        "total_upstream_out_tokens":  e.total_upstream_out_tokens,
                        "total_downstream_tokens":    e.total_downstream_tokens,
                    })
            self._json_ok({
                "edges": edges,
                "summary": {
                    "total_edges":               len(edges),
                    "top_amplifier_agent":        summary.top_amplifier,
                    "max_amplification_ratio":    round(summary.top_amplifier_ratio, 2),
                    "total_cascade_cost_tokens":  summary.total_cascade_tokens,
                },
                "alerts": [
                    {
                        "upstream_agent":      a.upstream_agent,
                        "downstream_agent":    a.downstream_agent,
                        "amplification_ratio": round(a.amplification_ratio, 2),
                        "cascade_cost_tokens": max(0, a.downstream_tokens - a.upstream_out_tokens),
                    }
                    for a in alerts
                ],
            })
            return

        # ── Feature #1: Zombie status ─────────────────────────────────────────
        if path == "/api/zombies":
            if not self._auth():
                return
            self._json_ok([a.model_dump() for a in self.governor.zombie_terminator.get_alerts()])
            return

        if path.startswith("/api/zombie/"):
            if not self._auth():
                return
            parts = path[len("/api/zombie/"):].split("/")
            agent_id = parts[0]
            session_id = parts[1] if len(parts) > 1 else ""
            self._json_ok(self.governor.zombie_status(agent_id, session_id))
            return

        # ── Feature #2: Outcomes ──────────────────────────────────────────────
        if path == "/api/outcomes":
            if not self._auth():
                return
            self._json_ok({
                "outcomes": self.governor.outcome_attributor.all_dict(),
                "stats": self.governor.outcome_attributor.stats(),
            })
            return

        if path.startswith("/api/outcome/"):
            if not self._auth():
                return
            outcome_id = path[len("/api/outcome/"):]
            rec = self.governor.get_outcome(outcome_id)
            if rec:
                self._json_ok(rec)
            else:
                self._json_err(f"Outcome '{outcome_id}' not found", 404)
            return

        # ── Feature #3: Forecaster ────────────────────────────────────────────
        if path == "/api/forecast":
            if not self._auth():
                return
            from urllib.parse import parse_qs
            parsed_url = urlparse(self.path)
            qs = parse_qs(parsed_url.query)
            task_type = qs.get("task_type", ["generation"])[0]
            agent_id = qs.get("agent_id", ["*"])[0]
            prompt_length = int(qs.get("prompt_length", [0])[0])
            budget = qs.get("budget_tokens", [None])[0]
            result = self.governor.forecast(
                task_type=task_type,
                agent_id=agent_id,
                prompt_length=prompt_length,
                budget_tokens=int(budget) if budget else None,
            )
            self._json_ok(result)
            return

        # ── Feature #5: Model Router ──────────────────────────────────────────
        if path == "/api/model/recommend":
            if not self._auth():
                return
            from urllib.parse import parse_qs
            parsed_url = urlparse(self.path)
            qs = parse_qs(parsed_url.query)
            task_type = qs.get("task_type", ["generation"])[0]
            threshold = float(qs.get("quality_threshold", [0.75])[0])
            rec = self.governor.recommend_model(task_type, threshold)
            if rec:
                self._json_ok(rec)
            else:
                self._json_ok({"message": f"Not enough data for task_type='{task_type}' yet"})
            return

        if path == "/api/model/leaderboard":
            if not self._auth():
                return
            from urllib.parse import parse_qs
            parsed_url = urlparse(self.path)
            qs = parse_qs(parsed_url.query)
            task_type = qs.get("task_type", ["generation"])[0]
            self._json_ok(self.governor.model_leaderboard(task_type))
            return

        if path == "/api/model/recommendations":
            if not self._auth():
                return
            self._json_ok(self.governor.model_router.all_recommendations())
            return

        # ── Multi-project: list all projects & summaries ───────────────────────
        if path == "/api/projects":
            if not self._auth():
                return
            try:
                from token_governor.projects import registry
                self._json_ok({
                    "projects": registry.list_projects(),
                    "active":   registry.active_name(),
                    "summaries": registry.stats_all(),
                })
            except Exception as exc:
                self._json_err(str(exc))
            return

        if path.startswith("/api/project/switch/"):
            if not self._auth():
                return
            name = path[len("/api/project/switch/"):]
            try:
                from token_governor.projects import registry
                ok = registry.set_active(name)
                if ok:
                    # Swap the governor this handler instance uses
                    new_gov = registry.get(name)
                    if new_gov:
                        self.governor = new_gov   # type: ignore[assignment]
                self._json_ok({"ok": ok, "active": registry.active_name()})
            except Exception as exc:
                self._json_err(str(exc))
            return

        # ── Weekly report (download HTML) ─────────────────────────────────────
        if path == "/api/report":
            if not self._auth():
                return
            try:
                from token_governor.reporter import build_html_report, build_pdf_report
                stats = self.governor.get_stats()
                want_pdf = "pdf" in urlparse(self.path).query
                if want_pdf:
                    pdf = build_pdf_report(stats)
                    if pdf:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/pdf")
                        self.send_header("Content-Disposition",
                                         "attachment; filename=token_governor_weekly.pdf")
                        self._send_cors()
                        self.end_headers()
                        self.wfile.write(pdf)
                        return
                # Fallback: serve HTML
                html = build_html_report(stats)
                body = html.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self._send_cors()
                self.end_headers()
                self.wfile.write(body)
            except Exception as exc:
                self._json_err(str(exc))
            return

        # ── Alerts history ────────────────────────────────────────────────────
        if path == "/api/alerts":
            if not self._auth():
                return
            self._json_ok(self.governor.get_alert_history())
            return

        # ── Settings GET (read current runtime config) ────────────────────────
        if path == "/api/settings":
            if not self._auth():
                return
            cfg = _settings_to_dict(self.settings)
            body = json.dumps(cfg).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._send_cors()
            self.end_headers()
            self.wfile.write(body)
            return

        # ── React SPA static files (auth required for the app itself) ─────────
        if not self._auth():
            return

        react_file = _find_react_file(path)
        if react_file is not None:
            mime, _ = mimetypes.guess_type(str(react_file))
            mime = mime or "application/octet-stream"
            data = react_file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        # ── 404 ───────────────────────────────────────────────────────────────
        self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"error":"not found"}')


class DashboardServer:
    """Runs the dashboard in a background daemon thread."""

    def __init__(self, governor: Any, settings: Any) -> None:
        self._governor = governor
        self._settings = settings
        self._server: Optional[HTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        # Inject sync SSE subscriber list into governor if not present
        if not hasattr(self._governor, "_sync_sse_subscribers"):
            self._governor._sync_sse_subscribers = []

        # Patch governor._fire_sse to also push to sync thread-based subscribers
        _orig_fire = self._governor._fire_sse

        def _patched_fire_sse() -> None:
            _orig_fire()
            snap = self._governor.get_stats()
            payload = "data: " + json.dumps({"type": "snapshot", "data": snap}, default=str) + "\n\n"
            with self._governor._lock:
                dead = []
                for q in self._governor._sync_sse_subscribers:
                    try:
                        q.put_nowait(payload)
                    except Exception:
                        dead.append(q)
                for q in dead:
                    try:
                        self._governor._sync_sse_subscribers.remove(q)
                    except ValueError:
                        pass

        self._governor._fire_sse = _patched_fire_sse

        handler = _Handler
        handler.governor = self._governor
        handler.settings = self._settings

        self._server = ThreadingHTTPServer(
            (self._settings.dashboard_host, self._settings.dashboard_port),
            handler,
        )
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            daemon=True,
            name="tg-dashboard",
        )
        self._thread.start()

        react_ready = _DIST_DIR.exists()
        logger.info(
            "dashboard_started",
            url=self._settings.dashboard_url,
            auth=self._settings.auth_enabled,
            react_ui=react_ready,
        )
        if not react_ready:
            logger.warning(
                "react_build_missing",
                hint="Run `cd dashboard && npm run build` to enable the React UI",
            )

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server = None
        logger.info("dashboard_stopped")
