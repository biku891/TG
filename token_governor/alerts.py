"""
Sentinel AI — Alerts Engine
Sends notifications via Email, Slack, or generic Webhook
when zombie loops, budget exhaustion, or drift are detected.
"""

from __future__ import annotations

import json
import smtplib
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from enum import Enum
from typing import Any, Callable, Optional
import logging

log = logging.getLogger(__name__)


class AlertLevel(str, Enum):
    INFO    = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class AlertEvent(str, Enum):
    ZOMBIE_KILLED       = "zombie_killed"
    ZOMBIE_DETECTED     = "zombie_detected"
    POOL_EXHAUSTED      = "pool_exhausted"
    POOL_THROTTLING     = "pool_throttling"
    DRIFT_DETECTED      = "drift_detected"
    BUDGET_WARNING      = "budget_warning"       # global budget > 80%
    DAILY_SUMMARY       = "daily_summary"
    COST_SPIKE          = "cost_spike"            # single call > threshold


@dataclass
class AlertConfig:
    # ── Email ──────────────────────────────────────────────────────────────
    email_enabled:   bool = False
    email_smtp_host: str  = "smtp.gmail.com"
    email_smtp_port: int  = 587
    email_username:  str  = ""
    email_password:  str  = ""
    email_from:      str  = ""
    email_to:        list = field(default_factory=list)   # list of addresses

    # ── Slack ──────────────────────────────────────────────────────────────
    slack_enabled:   bool = False
    slack_webhook:   str  = ""    # https://hooks.slack.com/services/...

    # ── Generic webhook ───────────────────────────────────────────────────
    webhook_enabled: bool = False
    webhook_url:     str  = ""
    webhook_headers: dict = field(default_factory=dict)

    # ── Which events to fire ──────────────────────────────────────────────
    events: list = field(default_factory=lambda: [e.value for e in AlertEvent])

    # ── Throttle: don't repeat same alert within N seconds ────────────────
    throttle_seconds: int = 300   # 5 minutes


@dataclass
class Alert:
    event:      AlertEvent
    level:      AlertLevel
    title:      str
    message:    str
    data:       dict = field(default_factory=dict)
    timestamp:  float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "event":     self.event.value,
            "level":     self.level.value,
            "title":     self.title,
            "message":   self.message,
            "data":      self.data,
            "timestamp": self.timestamp,
        }

    def emoji(self) -> str:
        return {
            AlertLevel.CRITICAL: "🚨",
            AlertLevel.WARNING:  "⚠️",
            AlertLevel.INFO:     "ℹ️",
        }[self.level]

    def slack_payload(self, project: str = "default") -> dict:
        color = {"critical": "#ef4444", "warning": "#f59e0b", "info": "#3b82f6"}[self.level.value]
        ts = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(self.timestamp))
        return {
            "text": f"{self.emoji()} *Sentinel AI* [{project}] — {self.title}",
            "attachments": [{
                "color": color,
                "text": self.message,
                "footer": f"Sentinel AI | {ts}",
                "fields": [
                    {"title": k, "value": str(v), "short": True}
                    for k, v in self.data.items()
                ],
            }],
        }

    def email_html(self, project: str = "default") -> str:
        level_color = {"critical": "#ef4444", "warning": "#f59e0b", "info": "#3b82f6"}[self.level.value]
        ts = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(self.timestamp))
        rows = "".join(
            f"<tr><td style='padding:4px 8px;color:#94a3b8;'>{k}</td>"
            f"<td style='padding:4px 8px;font-weight:600;'>{v}</td></tr>"
            for k, v in self.data.items()
        )
        return f"""
<html><body style='font-family:sans-serif;background:#0f172a;color:#e2e8f0;padding:24px;'>
  <div style='max-width:560px;margin:auto;background:#1e293b;border-radius:12px;overflow:hidden;'>
    <div style='background:{level_color};padding:16px 24px;'>
      <span style='font-size:20px;'>{self.emoji()}</span>
      <span style='font-size:18px;font-weight:700;margin-left:8px;color:#fff;'>{self.title}</span>
    </div>
    <div style='padding:20px 24px;'>
      <p style='color:#cbd5e1;'>{self.message}</p>
      {"<table style='width:100%;border-collapse:collapse;margin-top:12px;'>" + rows + "</table>" if rows else ""}
      <p style='margin-top:16px;font-size:12px;color:#475569;'>
        Project: <b>{project}</b> &nbsp;·&nbsp; {ts}
      </p>
    </div>
  </div>
</body></html>"""


class AlertsEngine:
    """
    Thread-safe alerts engine. Call .fire(alert) from anywhere.
    Delivery happens on a background thread so it never blocks the governor.
    """

    def __init__(self, config: AlertConfig, project: str = "default"):
        self.config  = config
        self.project = project
        self._queue: list[Alert] = []
        self._lock   = threading.Lock()
        self._throttle: dict[str, float] = {}   # event_key → last_sent_ts
        self._history: list[dict] = []           # last 200 alerts for dashboard
        self._callbacks: list[Callable[[Alert], None]] = []

        # Background delivery thread
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    # ── Public API ─────────────────────────────────────────────────────────

    def fire(self, alert: Alert) -> None:
        """Queue an alert for async delivery."""
        if alert.event.value not in self.config.events:
            return
        with self._lock:
            self._queue.append(alert)

    def add_callback(self, fn: Callable[[Alert], None]) -> None:
        """Register a sync callback (called in delivery thread)."""
        self._callbacks.append(fn)

    def update_config(self, config: "AlertConfig") -> None:
        """Replace config at runtime (thread-safe)."""
        with self._lock:
            self.config = config

    def history(self) -> list[dict]:
        with self._lock:
            return list(self._history[-200:])

    # ── Pre-built alert constructors ───────────────────────────────────────

    def zombie_killed(self, agent_id: str, session_id: str,
                      tokens: int, score: float, postmortem: str) -> None:
        self.fire(Alert(
            event=AlertEvent.ZOMBIE_KILLED,
            level=AlertLevel.CRITICAL,
            title=f"Zombie Loop Killed — {agent_id}",
            message=f"Agent '{agent_id}' was terminated after entering an infinite loop. "
                    f"{tokens:,} tokens wasted before detection.",
            data={
                "Agent":      agent_id,
                "Session":    session_id,
                "Zombie Score": f"{score*100:.0f}%",
                "Tokens Wasted": f"{tokens:,}",
                "Reason":     postmortem,
            },
        ))

    def zombie_detected(self, agent_id: str, score: float) -> None:
        self.fire(Alert(
            event=AlertEvent.ZOMBIE_DETECTED,
            level=AlertLevel.WARNING,
            title=f"Zombie Loop Detected — {agent_id}",
            message=f"Agent '{agent_id}' shows signs of looping (score {score*100:.0f}%). "
                    f"Will be killed if behaviour continues.",
            data={"Agent": agent_id, "Score": f"{score*100:.0f}%"},
        ))

    def pool_exhausted(self, pool_id: str, name: str, budget: int) -> None:
        self.fire(Alert(
            event=AlertEvent.POOL_EXHAUSTED,
            level=AlertLevel.CRITICAL,
            title=f"Budget Pool Exhausted — {name}",
            message=f"Pool '{name}' has used its entire budget of {budget:,} tokens. "
                    f"All agents in this pool are now blocked.",
            data={"Pool": name, "Pool ID": pool_id, "Budget": f"{budget:,} tokens"},
        ))

    def pool_throttling(self, pool_id: str, name: str, pct: float) -> None:
        self.fire(Alert(
            event=AlertEvent.POOL_THROTTLING,
            level=AlertLevel.WARNING,
            title=f"Budget Pool Throttling — {name}",
            message=f"Pool '{name}' has used {pct:.1f}% of its budget and is now throttling agents.",
            data={"Pool": name, "Used": f"{pct:.1f}%"},
        ))

    def drift_detected(self, agent_id: str, ratio: float, severity: str) -> None:
        self.fire(Alert(
            event=AlertEvent.DRIFT_DETECTED,
            level=AlertLevel.CRITICAL if severity == "high" else AlertLevel.WARNING,
            title=f"Cost Drift Detected — {agent_id}",
            message=f"Agent '{agent_id}' is spending {ratio:.1f}× its normal token rate.",
            data={"Agent": agent_id, "Drift Ratio": f"{ratio:.1f}×", "Severity": severity},
        ))

    def cost_spike(self, agent_id: str, cost_usd: float, threshold_usd: float) -> None:
        self.fire(Alert(
            event=AlertEvent.COST_SPIKE,
            level=AlertLevel.WARNING,
            title=f"Cost Spike — {agent_id}",
            message=f"Single call by '{agent_id}' cost ${cost_usd:.4f}, "
                    f"exceeding your spike threshold of ${threshold_usd:.4f}.",
            data={"Agent": agent_id, "Call Cost": f"${cost_usd:.4f}",
                  "Threshold": f"${threshold_usd:.4f}"},
        ))

    def daily_summary(self, stats: dict) -> None:
        self.fire(Alert(
            event=AlertEvent.DAILY_SUMMARY,
            level=AlertLevel.INFO,
            title="Sentinel AI — Daily Summary",
            message="Here's your AI usage summary for the past 24 hours.",
            data={
                "Total Calls":    stats.get("total_calls", 0),
                "Total Cost":     f"${stats.get('total_cost_usd', 0):.4f}",
                "Total Tokens":   f"{stats.get('total_tokens', 0):,}",
                "Zombies Killed": stats.get("zombies_killed", 0),
                "Avg ROI":        f"{stats.get('avg_roi_score', 0):.2f}",
            },
        ))

    # ── Internal delivery ──────────────────────────────────────────────────

    def _worker(self) -> None:
        while True:
            time.sleep(0.5)
            with self._lock:
                batch = list(self._queue)
                self._queue.clear()
            for alert in batch:
                self._deliver(alert)

    def _throttle_key(self, alert: Alert) -> str:
        # Throttle per (event, primary data key)
        primary = next(iter(alert.data.values()), "") if alert.data else ""
        return f"{alert.event.value}::{primary}"

    def _deliver(self, alert: Alert) -> None:
        key = self._throttle_key(alert)
        now = time.time()
        last = self._throttle.get(key, 0)
        # Daily summary never throttled
        if alert.event != AlertEvent.DAILY_SUMMARY:
            if now - last < self.config.throttle_seconds:
                return
        self._throttle[key] = now

        # Store in history
        with self._lock:
            self._history.append(alert.to_dict())
            if len(self._history) > 200:
                self._history.pop(0)

        # Callbacks
        for cb in self._callbacks:
            try:
                cb(alert)
            except Exception as e:
                log.warning(f"Alert callback error: {e}")

        # Channels
        if self.config.email_enabled and self.config.email_to:
            self._send_email(alert)
        if self.config.slack_enabled and self.config.slack_webhook:
            self._send_slack(alert)
        if self.config.webhook_enabled and self.config.webhook_url:
            self._send_webhook(alert)

    def _send_email(self, alert: Alert) -> None:
        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = f"[Sentinel AI] {alert.emoji()} {alert.title}"
            msg["From"]    = self.config.email_from or self.config.email_username
            msg["To"]      = ", ".join(self.config.email_to)
            msg.attach(MIMEText(alert.message, "plain"))
            msg.attach(MIMEText(alert.email_html(self.project), "html"))

            with smtplib.SMTP(self.config.email_smtp_host, self.config.email_smtp_port) as s:
                s.starttls()
                s.login(self.config.email_username, self.config.email_password)
                s.sendmail(msg["From"], self.config.email_to, msg.as_string())
            log.info(f"Alert email sent: {alert.title}")
        except Exception as e:
            log.error(f"Alert email failed: {e}")

    def _send_slack(self, alert: Alert) -> None:
        try:
            payload = json.dumps(alert.slack_payload(self.project)).encode()
            req = urllib.request.Request(
                self.config.slack_webhook,
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            urllib.request.urlopen(req, timeout=5)
            log.info(f"Slack alert sent: {alert.title}")
        except Exception as e:
            log.error(f"Slack alert failed: {e}")

    def _send_webhook(self, alert: Alert) -> None:
        try:
            payload = json.dumps({
                "project": self.project,
                **alert.to_dict(),
            }).encode()
            headers = {"Content-Type": "application/json", **self.config.webhook_headers}
            req = urllib.request.Request(
                self.config.webhook_url, data=payload, headers=headers
            )
            urllib.request.urlopen(req, timeout=5)
            log.info(f"Webhook alert sent: {alert.title}")
        except Exception as e:
            log.error(f"Webhook alert failed: {e}")
