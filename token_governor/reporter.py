"""
Token Governor — Weekly Report Generator

Produces a manager-readable weekly summary as:
  • An HTML string (for email body)
  • A PDF file (via reportlab, optional — falls back to HTML)
  • Auto-emailed via SMTP if AlertConfig is configured

Usage:
    from token_governor.reporter import WeeklyReporter
    reporter = WeeklyReporter(governor, alert_config)
    reporter.send_now()          # generate + email immediately
    reporter.start_scheduler()   # background thread fires every Monday 08:00
"""
from __future__ import annotations

import io
import json
import math
import smtplib
import threading
import time
import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from typing import TYPE_CHECKING, Optional

import structlog

if TYPE_CHECKING:
    from token_governor.governor import TokenGovernor
    from token_governor.alerts import AlertConfig

logger = structlog.get_logger(__name__)


# ── HTML report template ──────────────────────────────────────────────────────

_STYLE = """
<style>
  body { font-family: -apple-system, Segoe UI, Arial, sans-serif; background:#f5f7fa;
         color:#1a1a2e; margin:0; padding:0; }
  .wrapper { max-width:680px; margin:32px auto; }
  .header { background:linear-gradient(135deg,#1a1a2e 0%,#16213e 100%);
             color:#fff; padding:28px 32px; border-radius:12px 12px 0 0; }
  .header h1 { margin:0 0 4px; font-size:22px; }
  .header p  { margin:0; opacity:.7; font-size:13px; }
  .body { background:#fff; padding:28px 32px; border-radius:0 0 12px 12px;
          box-shadow:0 2px 12px rgba(0,0,0,.08); }
  .kpi-row { display:flex; gap:16px; margin:20px 0; flex-wrap:wrap; }
  .kpi { flex:1; min-width:120px; background:#f0f4ff; border-radius:10px;
         padding:16px; text-align:center; }
  .kpi .num { font-size:28px; font-weight:700; color:#2563eb; }
  .kpi .lbl { font-size:11px; color:#64748b; margin-top:4px; text-transform:uppercase;
              letter-spacing:.5px; }
  .section { margin:24px 0 8px; }
  .section h2 { font-size:15px; font-weight:600; color:#1e3a5f; margin:0 0 12px;
                padding-bottom:6px; border-bottom:2px solid #e2e8f0; }
  table { width:100%; border-collapse:collapse; font-size:13px; }
  th { background:#f8fafc; color:#475569; font-weight:600; padding:8px 12px;
       text-align:left; border-bottom:1px solid #e2e8f0; }
  td { padding:8px 12px; border-bottom:1px solid #f1f5f9; color:#1e293b; }
  tr:last-child td { border-bottom:none; }
  .badge { display:inline-block; padding:2px 8px; border-radius:20px;
           font-size:11px; font-weight:600; }
  .badge-green  { background:#dcfce7; color:#15803d; }
  .badge-yellow { background:#fef9c3; color:#854d0e; }
  .badge-red    { background:#fee2e2; color:#991b1b; }
  .alert-row { background:#fff7ed; }
  .footer { text-align:center; color:#94a3b8; font-size:11px; margin:20px 0 0; }
</style>
"""


def _fmt_usd(v: float) -> str:
    if v >= 1000:
        return f"${v:,.0f}"
    if v >= 1:
        return f"${v:.2f}"
    return f"${v:.4f}"


def _fmt_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n/1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n/1_000:.1f}K"
    return str(n)


def _roi_badge(roi: float) -> str:
    if roi >= 10:
        return '<span class="badge badge-green">🚀 Excellent</span>'
    if roi >= 3:
        return '<span class="badge badge-green">✅ Good</span>'
    if roi >= 1:
        return '<span class="badge badge-yellow">⚠️ Break-even</span>'
    return '<span class="badge badge-red">❌ Loss</span>'


def build_html_report(stats: dict, period_label: str = "Last 7 days") -> str:
    """Build a complete HTML email from a get_stats() snapshot."""
    now_str = datetime.datetime.now().strftime("%B %d, %Y %H:%M UTC")

    # ── KPIs ──────────────────────────────────────────────────────────────
    total_calls   = stats.get("total_calls", 0)
    total_tokens  = stats.get("total_tokens_used", 0)
    total_cost    = stats.get("total_cost_usd", 0.0)
    avg_roi       = stats.get("avg_roi_score", 0.0)
    zombie_alerts = stats.get("zombie_alerts", [])
    pools         = stats.get("budget_pools", [])
    outcomes      = stats.get("outcomes", [])
    outcome_stats = stats.get("outcome_stats", {})
    alerts        = stats.get("alert_history", [])
    model_recs    = stats.get("model_recommendations", {})

    # Critical / high alerts this week
    critical_alerts = [a for a in alerts if a.get("severity") in ("critical", "high")]

    kpi_html = f"""
    <div class="kpi-row">
      <div class="kpi"><div class="num">{_fmt_tokens(total_tokens)}</div><div class="lbl">Tokens Used</div></div>
      <div class="kpi"><div class="num">{_fmt_usd(total_cost)}</div><div class="lbl">Total Cost</div></div>
      <div class="kpi"><div class="num">{total_calls:,}</div><div class="lbl">API Calls</div></div>
      <div class="kpi"><div class="num">{avg_roi:.1f}×</div><div class="lbl">Avg ROI</div></div>
    </div>"""

    # ── Cost efficiency ────────────────────────────────────────────────────
    agents = stats.get("agents", {})
    agent_rows = ""
    top_agents = sorted(agents.values(),
                        key=lambda a: a.get("total_cost_usd", 0), reverse=True)[:10]
    for ag in top_agents:
        roi = ag.get("roi_score", 0.0)
        agent_rows += f"""<tr>
          <td>{ag.get("agent_id","?")}</td>
          <td>{ag.get("call_count",0):,}</td>
          <td>{_fmt_tokens(ag.get("total_tokens",0))}</td>
          <td>{_fmt_usd(ag.get("total_cost_usd",0))}</td>
          <td>{_roi_badge(roi)} ({roi:.1f}×)</td>
        </tr>"""

    agents_section = f"""
    <div class="section">
      <h2>🤖 Top Agents by Cost</h2>
      <table>
        <tr><th>Agent</th><th>Calls</th><th>Tokens</th><th>Cost</th><th>ROI</th></tr>
        {agent_rows or '<tr><td colspan="5">No agent data yet</td></tr>'}
      </table>
    </div>"""

    # ── Zombie summary ─────────────────────────────────────────────────────
    killed = [z for z in zombie_alerts if z.get("killed")]
    tokens_saved = sum(z.get("total_tokens", 0) for z in killed)
    cost_saved   = sum(z.get("total_tokens", 0) * 0.000002 for z in killed)  # rough estimate

    zombie_section = f"""
    <div class="section">
      <h2>🧟 Zombie Loop Terminator</h2>
      <div class="kpi-row" style="margin:0 0 12px">
        <div class="kpi"><div class="num">{len(killed)}</div><div class="lbl">Loops Killed</div></div>
        <div class="kpi"><div class="num">{_fmt_tokens(tokens_saved)}</div><div class="lbl">Tokens Saved</div></div>
        <div class="kpi"><div class="num">{_fmt_usd(cost_saved)}</div><div class="lbl">Cost Avoided</div></div>
      </div>
    </div>"""

    # ── Budget pools ───────────────────────────────────────────────────────
    pool_rows = ""
    for p in pools:
        pct = p.get("used_pct", 0)
        status = "🔴 Exhausted" if p.get("exhausted") else ("🟡 Throttling" if p.get("throttling") else "🟢 OK")
        pool_rows += f"""<tr>
          <td>{p.get("name", p.get("pool_id","?"))}</td>
          <td>{_fmt_tokens(p.get("used_tokens",0))} / {_fmt_tokens(p.get("budget_tokens",0))}</td>
          <td>{pct:.1f}%</td>
          <td>{status}</td>
        </tr>"""

    pools_section = f"""
    <div class="section">
      <h2>💰 Budget Pools</h2>
      <table>
        <tr><th>Pool</th><th>Usage</th><th>%</th><th>Status</th></tr>
        {pool_rows or '<tr><td colspan="4">No pools configured</td></tr>'}
      </table>
    </div>"""

    # ── ROI outcomes ───────────────────────────────────────────────────────
    total_value  = outcome_stats.get("total_value_usd", 0.0)
    total_oc     = outcome_stats.get("total_cost_usd", 0.0)
    resolved     = outcome_stats.get("resolved_outcomes", 0)
    overall_roi  = (total_value / total_oc) if total_oc > 0 else 0.0

    roi_section = f"""
    <div class="section">
      <h2>📈 ROI & Outcome Attribution</h2>
      <div class="kpi-row" style="margin:0 0 12px">
        <div class="kpi"><div class="num">{resolved}</div><div class="lbl">Resolved Outcomes</div></div>
        <div class="kpi"><div class="num">{_fmt_usd(total_value)}</div><div class="lbl">Total Value</div></div>
        <div class="kpi"><div class="num">{_fmt_usd(total_oc)}</div><div class="lbl">Total Cost</div></div>
        <div class="kpi"><div class="num">{overall_roi:.1f}×</div><div class="lbl">Overall ROI</div></div>
      </div>
    </div>"""

    # ── Model recommendations ──────────────────────────────────────────────
    rec_rows = ""
    for task_type, rec in list(model_recs.items())[:6]:
        rec_rows += f"""<tr>
          <td>{task_type}</td>
          <td><strong>{rec.get("recommended_model","?")}</strong></td>
          <td>{rec.get("avg_quality_score",0):.2f}</td>
          <td>{_fmt_usd(rec.get("avg_cost_per_call",0))}</td>
        </tr>"""

    models_section = f"""
    <div class="section">
      <h2>🔀 Model Router Recommendations</h2>
      <table>
        <tr><th>Task Type</th><th>Recommended Model</th><th>Quality</th><th>Avg Cost/Call</th></tr>
        {rec_rows or '<tr><td colspan="4">Not enough data yet</td></tr>'}
      </table>
    </div>"""

    # ── Critical alerts this week ──────────────────────────────────────────
    alert_rows = ""
    for a in critical_alerts[:10]:
        ts = datetime.datetime.fromtimestamp(a.get("timestamp", 0)).strftime("%m/%d %H:%M")
        alert_rows += f"""<tr class="alert-row">
          <td>{ts}</td>
          <td>{a.get("event","?")}</td>
          <td>{a.get("title","")}</td>
        </tr>"""

    alerts_section = f"""
    <div class="section">
      <h2>🚨 Critical Alerts This Week</h2>
      <table>
        <tr><th>Time</th><th>Event</th><th>Details</th></tr>
        {alert_rows or '<tr><td colspan="3">No critical alerts 🎉</td></tr>'}
      </table>
    </div>"""

    html = f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8">{_STYLE}</head>
<body>
  <div class="wrapper">
    <div class="header">
      <h1>🛡 Token Governor — Weekly Report</h1>
      <p>{period_label} · Generated {now_str}</p>
    </div>
    <div class="body">
      {kpi_html}
      {agents_section}
      {zombie_section}
      {pools_section}
      {roi_section}
      {models_section}
      {alerts_section}
      <div class="footer">
        Token Governor v2 · <a href="http://localhost:7788" style="color:#2563eb;">Open Dashboard</a>
      </div>
    </div>
  </div>
</body>
</html>"""
    return html


def build_pdf_report(stats: dict, period_label: str = "Last 7 days") -> Optional[bytes]:
    """Generate a PDF bytes object using reportlab. Returns None if not available."""
    try:
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import inch
        from reportlab.lib import colors
        from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer,
                                        Table, TableStyle, HRFlowable)
        from reportlab.lib.enums import TA_CENTER, TA_LEFT
    except ImportError:
        logger.info("reportlab_not_installed", msg="PDF export unavailable; pip install reportlab")
        return None

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter,
                            topMargin=0.6*inch, bottomMargin=0.6*inch,
                            leftMargin=0.75*inch, rightMargin=0.75*inch)
    styles = getSampleStyleSheet()
    story = []

    # Title
    title_style = ParagraphStyle("Title2", parent=styles["Title"],
                                 fontSize=18, textColor=colors.HexColor("#1e3a5f"),
                                 spaceAfter=4)
    sub_style   = ParagraphStyle("Sub", parent=styles["Normal"],
                                 fontSize=10, textColor=colors.gray, spaceAfter=16)
    h2_style    = ParagraphStyle("H2", parent=styles["Heading2"],
                                 fontSize=12, textColor=colors.HexColor("#2563eb"),
                                 spaceBefore=16, spaceAfter=6)

    now_str = datetime.datetime.now().strftime("%B %d, %Y")
    story.append(Paragraph("🛡 Token Governor — Weekly Report", title_style))
    story.append(Paragraph(f"{period_label} · {now_str}", sub_style))
    story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#e2e8f0")))
    story.append(Spacer(1, 12))

    total_calls  = stats.get("total_calls", 0)
    total_tokens = stats.get("total_tokens_used", 0)
    total_cost   = stats.get("total_cost_usd", 0.0)
    avg_roi      = stats.get("avg_roi_score", 0.0)

    # KPI table
    kpi_data = [
        ["Metric", "Value"],
        ["Total API Calls", f"{total_calls:,}"],
        ["Total Tokens Used", _fmt_tokens(total_tokens)],
        ["Total Cost", _fmt_usd(total_cost)],
        ["Average ROI", f"{avg_roi:.2f}×"],
    ]
    kpi_tbl = Table(kpi_data, colWidths=[3*inch, 3*inch])
    kpi_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3a5f")),
        ("TEXTCOLOR",  (0, 0), (-1, 0), colors.white),
        ("FONTNAME",   (0, 0), (-1, 0), "Helvetica-Bold"),
        ("BACKGROUND", (0, 1), (-1, -1), colors.HexColor("#f0f4ff")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1),
         [colors.HexColor("#f0f4ff"), colors.white]),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("PADDING", (0, 0), (-1, -1), 8),
        ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
    ]))
    story.append(kpi_tbl)
    story.append(Spacer(1, 12))

    # Agents section
    story.append(Paragraph("Top Agents by Cost", h2_style))
    agents = stats.get("agents", {})
    top_agents = sorted(agents.values(),
                        key=lambda a: a.get("total_cost_usd", 0), reverse=True)[:8]
    if top_agents:
        ag_data = [["Agent", "Calls", "Tokens", "Cost", "ROI"]]
        for ag in top_agents:
            ag_data.append([
                ag.get("agent_id", "?")[:30],
                str(ag.get("call_count", 0)),
                _fmt_tokens(ag.get("total_tokens", 0)),
                _fmt_usd(ag.get("total_cost_usd", 0)),
                f"{ag.get('roi_score',0):.1f}×",
            ])
        ag_tbl = Table(ag_data, colWidths=[2.5*inch, 0.8*inch, 0.8*inch, 0.8*inch, 0.8*inch])
        ag_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#475569")),
            ("TEXTCOLOR",  (0, 0), (-1, 0), colors.white),
            ("FONTNAME",   (0, 0), (-1, 0), "Helvetica-Bold"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1),
             [colors.white, colors.HexColor("#f8fafc")]),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("PADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(ag_tbl)
    else:
        story.append(Paragraph("No agent data yet.", styles["Normal"]))

    # Zombie section
    story.append(Paragraph("Zombie Loop Terminator", h2_style))
    zombie_alerts = stats.get("zombie_alerts", [])
    killed = [z for z in zombie_alerts if z.get("killed")]
    tokens_saved = sum(z.get("total_tokens", 0) for z in killed)
    story.append(Paragraph(
        f"Loops killed: <b>{len(killed)}</b> · "
        f"Tokens saved: <b>{_fmt_tokens(tokens_saved)}</b> · "
        f"Cost avoided: <b>{_fmt_usd(tokens_saved * 0.000002)}</b>",
        styles["Normal"],
    ))

    doc.build(story)
    return buf.getvalue()


# ── Email delivery ────────────────────────────────────────────────────────────

def send_report_email(html: str, pdf: Optional[bytes],
                      config: "AlertConfig",
                      subject: str = "Token Governor — Weekly Report") -> bool:
    """Send the report via SMTP. Returns True on success."""
    if not config.email_enabled:
        return False
    if not config.email_to:
        logger.warning("report_email_no_recipients")
        return False

    try:
        msg = MIMEMultipart("mixed")
        msg["Subject"] = subject
        msg["From"]    = config.email_from or config.email_username
        msg["To"]      = ", ".join(config.email_to)

        # HTML body
        alt = MIMEMultipart("alternative")
        alt.attach(MIMEText("Token Governor Weekly Report (view in HTML-capable client)", "plain"))
        alt.attach(MIMEText(html, "html"))
        msg.attach(alt)

        # PDF attachment
        if pdf:
            part = MIMEBase("application", "pdf")
            part.set_payload(pdf)
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", "attachment",
                            filename="token_governor_weekly.pdf")
            msg.attach(part)

        with smtplib.SMTP(config.email_smtp_host, config.email_smtp_port, timeout=30) as s:
            s.ehlo()
            s.starttls()
            if config.email_username:
                s.login(config.email_username, config.email_password)
            s.sendmail(msg["From"], config.email_to, msg.as_string())

        logger.info("weekly_report_sent", to=config.email_to, has_pdf=pdf is not None)
        return True

    except Exception as exc:
        logger.error("weekly_report_email_failed", error=str(exc))
        return False


# ── Scheduler ─────────────────────────────────────────────────────────────────

class WeeklyReporter:
    """
    Background scheduler that fires every Monday at 08:00 local time.
    Can also be triggered manually with .send_now().
    """

    def __init__(self, governor: "TokenGovernor",
                 alert_config: Optional["AlertConfig"] = None,
                 day_of_week: int = 0,   # 0 = Monday
                 hour: int = 8) -> None:
        self._governor     = governor
        self._alert_config = alert_config
        self._dow          = day_of_week
        self._hour         = hour
        self._thread: Optional[threading.Thread] = None
        self._stop_evt     = threading.Event()

    def update_alert_config(self, cfg: "AlertConfig") -> None:
        self._alert_config = cfg

    def send_now(self, save_path: Optional[str] = None) -> dict:
        """Generate and optionally email the report right now."""
        stats = self._governor.get_stats()
        period = "Current snapshot"
        html   = build_html_report(stats, period)
        pdf    = build_pdf_report(stats, period)

        result: dict = {"html_length": len(html), "pdf_bytes": len(pdf) if pdf else 0,
                        "emailed": False, "saved": None}

        if save_path:
            import pathlib
            p = pathlib.Path(save_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            if pdf:
                pdf_path = p.with_suffix(".pdf")
                pdf_path.write_bytes(pdf)
                result["saved"] = str(pdf_path)
            else:
                html_path = p.with_suffix(".html")
                html_path.write_text(html)
                result["saved"] = str(html_path)

        if self._alert_config:
            result["emailed"] = send_report_email(html, pdf, self._alert_config)

        return result

    def start_scheduler(self) -> None:
        """Start the background weekly scheduler thread."""
        if self._thread and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="tg-weekly-reporter")
        self._thread.start()
        logger.info("weekly_reporter_started", day=self._dow, hour=self._hour)

    def stop(self) -> None:
        self._stop_evt.set()

    def _loop(self) -> None:
        while not self._stop_evt.is_set():
            now = datetime.datetime.now()
            if now.weekday() == self._dow and now.hour == self._hour and now.minute < 1:
                try:
                    result = self.send_now()
                    logger.info("weekly_report_generated", **result)
                except Exception as exc:
                    logger.error("weekly_report_failed", error=str(exc))
                # Sleep 61 minutes to avoid double-fire within same window
                self._stop_evt.wait(61 * 60)
            else:
                # Check every minute
                self._stop_evt.wait(60)
