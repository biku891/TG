"""
CLI entry point: `token-governor`

Usage:
    token-governor start          # First-run wizard + launch dashboard
    token-governor dashboard      # Start dashboard (no wizard)
    token-governor api-key        # Print current API key
    token-governor stats          # Print live stats as JSON
    token-governor version        # Print version
    token-governor configure      # Interactive configuration wizard
"""
from __future__ import annotations

import os
import sys
import time
import json
import pathlib

# ── ANSI helpers ──────────────────────────────────────────────────────────────

_NO_COLOR = not sys.stdout.isatty() or os.environ.get("NO_COLOR")


def _c(code: str, text: str) -> str:
    if _NO_COLOR:
        return text
    return f"\033[{code}m{text}\033[0m"


def bold(t: str)   -> str: return _c("1", t)
def green(t: str)  -> str: return _c("32", t)
def cyan(t: str)   -> str: return _c("36", t)
def yellow(t: str) -> str: return _c("33", t)
def red(t: str)    -> str: return _c("31", t)
def dim(t: str)    -> str: return _c("2", t)


# ── Config file helpers ───────────────────────────────────────────────────────

CONFIG_DIR  = pathlib.Path.home() / ".token_governor"
CONFIG_FILE = CONFIG_DIR / "config.json"
FIRST_RUN_FLAG = CONFIG_DIR / ".first_run_done"


def _load_config() -> dict:
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text())
        except Exception:
            pass
    return {}


def _save_config(cfg: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2))


def _is_first_run() -> bool:
    return not FIRST_RUN_FLAG.exists()


def _mark_first_run_done() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    FIRST_RUN_FLAG.touch()


# ── Banner ────────────────────────────────────────────────────────────────────

BANNER = r"""
  ╔════════════════════════════════════════════════╗
  ║   🛡  Token Governor v2 — Enterprise Edition   ║
  ╚════════════════════════════════════════════════╝
"""


def _print_banner() -> None:
    print(cyan(BANNER))


# ── First-run wizard ──────────────────────────────────────────────────────────

def _prompt(label: str, default: str = "", secret: bool = False) -> str:
    """Simple interactive prompt with default."""
    suffix = f" [{dim(default)}]" if default and not secret else ""
    try:
        if secret:
            import getpass
            val = getpass.getpass(f"  {label}: ")
        else:
            val = input(f"  {label}{suffix}: ").strip()
        return val or default
    except (EOFError, KeyboardInterrupt):
        return default


def _yn(label: str, default: bool = True) -> bool:
    hint = "[Y/n]" if default else "[y/N]"
    try:
        raw = input(f"  {label} {dim(hint)}: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return default
    if raw in ("y", "yes"):
        return True
    if raw in ("n", "no"):
        return False
    return default


def _run_wizard() -> dict:
    """Interactive first-run wizard. Returns config dict."""
    print()
    print(bold("  Welcome to Token Governor! Let's get you set up."))
    print(dim("  Press Enter to accept defaults.\n"))

    cfg: dict = _load_config()

    # ── Port ──────────────────────────────────────────────────────────────
    print(bold("  1. Dashboard port"))
    port_str = _prompt("Port", str(cfg.get("port", 7788)))
    try:
        cfg["port"] = int(port_str)
    except ValueError:
        cfg["port"] = 7788
    print()

    # ── Auth ──────────────────────────────────────────────────────────────
    print(bold("  2. Authentication"))
    auth = _yn("Enable login (username + password)?", default=bool(cfg.get("auth_enabled", False)))
    cfg["auth_enabled"] = auth
    if auth:
        cfg["auth_username"] = _prompt("Username", cfg.get("auth_username", "admin"))
        pw = _prompt("Password", secret=True)
        if pw:
            cfg["auth_password"] = pw
        elif "auth_password" not in cfg:
            # generate one
            import secrets
            cfg["auth_password"] = secrets.token_urlsafe(12)
            print(f"  {yellow('Generated password:')} {bold(cfg['auth_password'])}")
    print()

    # ── Alerts ────────────────────────────────────────────────────────────
    print(bold("  3. Alert channels"))
    if _yn("Enable Slack alerts?", default=bool(cfg.get("slack_enabled", False))):
        cfg["slack_enabled"] = True
        cfg["slack_webhook"] = _prompt("Slack webhook URL", cfg.get("slack_webhook", ""))
    else:
        cfg["slack_enabled"] = False

    if _yn("Enable email alerts?", default=bool(cfg.get("email_enabled", False))):
        cfg["email_enabled"] = True
        cfg["email_smtp_host"] = _prompt("SMTP host", cfg.get("email_smtp_host", "smtp.gmail.com"))
        cfg["email_smtp_port"] = int(_prompt("SMTP port", str(cfg.get("email_smtp_port", 587))))
        cfg["email_username"]  = _prompt("SMTP username", cfg.get("email_username", ""))
        cfg["email_password"]  = _prompt("SMTP password", cfg.get("email_password", ""), secret=True)
        cfg["email_from"]      = _prompt("From address", cfg.get("email_from", cfg.get("email_username", "")))
        to_raw = _prompt("To address(es) (comma-separated)", ", ".join(cfg.get("email_to", [])))
        cfg["email_to"] = [e.strip() for e in to_raw.split(",") if e.strip()]
    else:
        cfg["email_enabled"] = False
    print()

    # ── Project name ──────────────────────────────────────────────────────
    print(bold("  4. Project"))
    cfg["project"] = _prompt("Project name", cfg.get("project", "default"))
    print()

    _save_config(cfg)
    _mark_first_run_done()
    print(green("  ✓ Configuration saved to ~/.token_governor/config.json\n"))
    return cfg


# ── Apply config to environment ───────────────────────────────────────────────

def _apply_config_to_env(cfg: dict) -> None:
    """Push config dict into env vars so Settings() picks them up."""
    mapping = {
        "port":             "TG_DASHBOARD_PORT",
        "auth_enabled":     "TG_AUTH_ENABLED",
        "auth_username":    "TG_AUTH_USERNAME",
        "auth_password":    "TG_AUTH_PASSWORD",
        "project":          "TG_PROJECT",
    }
    for key, env in mapping.items():
        if key in cfg:
            os.environ.setdefault(env, str(cfg[key]).lower() if isinstance(cfg[key], bool) else str(cfg[key]))


# ── Open browser ──────────────────────────────────────────────────────────────

def _open_browser(url: str, delay: float = 1.5) -> None:
    """Open the browser after a short delay (non-blocking)."""
    import threading

    def _do_open() -> None:
        time.sleep(delay)
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass  # Non-fatal if browser can't be opened

    t = threading.Thread(target=_do_open, daemon=True)
    t.start()


# ── Launch dashboard ──────────────────────────────────────────────────────────

def _launch(open_browser: bool = True, project: str = "default") -> None:
    from token_governor.config import get_settings
    from token_governor.dashboard import DashboardServer
    from token_governor.governor import governor

    settings = get_settings()

    # Apply saved alert config to governor
    cfg = _load_config()
    if any(cfg.get(k) for k in ("slack_enabled", "email_enabled")):
        try:
            from token_governor.alerts import AlertConfig
            ac = AlertConfig(
                slack_enabled=cfg.get("slack_enabled", False),
                slack_webhook=cfg.get("slack_webhook", ""),
                email_enabled=cfg.get("email_enabled", False),
                email_smtp_host=cfg.get("email_smtp_host", "smtp.gmail.com"),
                email_smtp_port=cfg.get("email_smtp_port", 587),
                email_username=cfg.get("email_username", ""),
                email_password=cfg.get("email_password", ""),
                email_from=cfg.get("email_from", ""),
                email_to=cfg.get("email_to", []),
            )
            governor.configure_alerts(ac)
        except Exception:
            pass

    srv = DashboardServer(governor, settings)
    srv.start()

    url = settings.dashboard_url

    print(_status_line(settings, url))

    if open_browser:
        _open_browser(url)
        print(f"  {dim('Opening browser...')}\n")

    print(dim("  Press Ctrl+C to stop.\n"))
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print(f"\n  {yellow('Shutting down...')}")
        srv.stop()
        print(green("  ✓ Stopped.\n"))


def _status_line(settings, url: str) -> str:
    lines = [
        f"\n  {green('✓')} Dashboard:  {bold(cyan(url))}",
    ]
    if settings.auth_enabled:
        lines.append(f"  {green('✓')} Auth:       {bold('enabled')}  (API key: {dim(settings.api_key[:8] + '...')})")
    else:
        lines.append(f"  {yellow('!')} Auth:       {bold('disabled')}  {dim('(set TG_AUTH_ENABLED=true)')}")
    return "\n".join(lines)


# ── Commands ──────────────────────────────────────────────────────────────────

def cmd_start(args) -> None:
    """First-run wizard + launch. The recommended entry point."""
    _print_banner()

    cfg = _load_config()

    if _is_first_run() or getattr(args, "wizard", False):
        print(cyan("  Running first-time setup wizard...\n"))
        cfg = _run_wizard()
    else:
        print(dim(f"  Config loaded from {CONFIG_FILE}\n"))

    _apply_config_to_env(cfg)
    _launch(open_browser=not getattr(args, "no_browser", False),
            project=cfg.get("project", "default"))


def cmd_dashboard(args) -> None:
    """Launch dashboard without wizard."""
    _print_banner()
    cfg = _load_config()
    _apply_config_to_env(cfg)
    _launch(open_browser=not getattr(args, "no_browser", False))


def cmd_configure(args) -> None:
    """Re-run the configuration wizard."""
    _print_banner()
    _run_wizard()
    print(dim("  Run `token-governor start` to launch with the new config.\n"))


def cmd_api_key(args) -> None:
    cfg = _load_config()
    _apply_config_to_env(cfg)
    from token_governor.config import get_settings
    s = get_settings()
    if s.api_key:
        print(s.api_key)
    else:
        print("No API key configured (auth disabled).")


def cmd_stats(args) -> None:
    cfg = _load_config()
    _apply_config_to_env(cfg)
    from token_governor.governor import governor
    print(json.dumps(governor.get_stats(), default=str, indent=2))


def cmd_report(args) -> None:
    """Generate a weekly report immediately."""
    cfg = _load_config()
    _apply_config_to_env(cfg)
    from token_governor.governor import governor
    out = getattr(args, "output", None)
    result = governor.generate_report(save_path=out)
    print(green("✓ Report generated"))
    if result.get("saved"):
        print(f"  Saved: {bold(result['saved'])}")
    if result.get("emailed"):
        print(f"  {green('✓')} Emailed to recipients")
    else:
        print(f"  {yellow('!')} Email not sent (configure via --wizard or ~/.token_governor/config.json)")


def cmd_version(args) -> None:
    from token_governor._version import __version__
    print(f"token-governor {__version__}")


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        prog="token-governor",
        description="Token Governor — Enterprise LLM governance platform",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
commands:
  start        First-run wizard + launch dashboard (recommended)
  configure    Re-run the configuration wizard
  dashboard    Launch dashboard without wizard
  api-key      Print the current API key
  stats        Print live stats as JSON
  version      Print version

examples:
  token-governor start
  token-governor start --no-browser
  token-governor start --wizard
  token-governor configure
""",
    )
    parser.add_argument("--version", action="version",
                        version=f"token-governor {_get_version()}")

    sub = parser.add_subparsers(dest="command")

    p_start = sub.add_parser("start", help="First-run wizard + launch dashboard")
    p_start.add_argument("--no-browser", action="store_true",
                         help="Don't auto-open browser")
    p_start.add_argument("--wizard", action="store_true",
                         help="Force wizard even if already configured")

    p_dash = sub.add_parser("dashboard", help="Launch dashboard (no wizard)")
    p_dash.add_argument("--no-browser", action="store_true",
                        help="Don't auto-open browser")

    p_report = sub.add_parser("report", help="Generate weekly report now")
    p_report.add_argument("-o", "--output", metavar="PATH",
                          help="Save report to this path (.pdf or .html)")

    sub.add_parser("configure", help="Re-run configuration wizard")
    sub.add_parser("api-key",   help="Print current API key")
    sub.add_parser("stats",     help="Print live stats as JSON")
    sub.add_parser("version",   help="Print version")

    args = parser.parse_args()

    dispatch = {
        "start":     cmd_start,
        "dashboard": cmd_dashboard,
        "configure": cmd_configure,
        "report":    cmd_report,
        "api-key":   cmd_api_key,
        "stats":     cmd_stats,
        "version":   cmd_version,
    }

    if args.command in dispatch:
        dispatch[args.command](args)
    else:
        # Default: show help + offer to start
        _print_banner()
        parser.print_help()
        print()


def _get_version() -> str:
    try:
        from token_governor._version import __version__
        return __version__
    except Exception:
        return "2.0.0"


if __name__ == "__main__":
    main()
