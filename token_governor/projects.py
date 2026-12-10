"""
Multi-project support for Token Governor.

A "project" is a named governor instance with its own state, settings,
and persistent storage. The ProjectRegistry holds all loaded projects
and exposes thread-safe access.

Usage:
    from token_governor.projects import registry

    # Register or get a project
    gov = registry.get_or_create("billing-agent", settings=Settings(mode="aggressive"))

    # List all projects
    names = registry.list_projects()

    # Switch active project (used by dashboard URL routing)
    registry.set_active("billing-agent")
    gov = registry.active()
"""
from __future__ import annotations

import threading
from typing import Dict, Optional, List

import structlog

logger = structlog.get_logger(__name__)


class ProjectRegistry:
    """Thread-safe registry of named TokenGovernor instances."""

    def __init__(self) -> None:
        self._lock    = threading.Lock()
        self._projects: Dict[str, object] = {}   # name → TokenGovernor
        self._active: str = "default"

    # ── Core API ──────────────────────────────────────────────────────────

    def get_or_create(self, name: str, settings=None) -> object:
        """Return existing project governor or create a new one."""
        with self._lock:
            if name not in self._projects:
                from token_governor.governor import TokenGovernor
                from token_governor.config import Settings
                s = settings or Settings()
                gov = TokenGovernor(s)
                self._projects[name] = gov
                logger.info("project_created", project=name)
            return self._projects[name]

    def get(self, name: str) -> Optional[object]:
        with self._lock:
            return self._projects.get(name)

    def set_active(self, name: str) -> bool:
        """Mark a project as the dashboard's active view."""
        with self._lock:
            if name in self._projects:
                self._active = name
                return True
            return False

    def active(self) -> object:
        """Return the currently active governor (creates 'default' if empty)."""
        with self._lock:
            if self._active not in self._projects:
                # Lazily create default
                pass
        return self.get_or_create(self._active)

    def list_projects(self) -> List[str]:
        with self._lock:
            return list(self._projects.keys())

    def active_name(self) -> str:
        with self._lock:
            return self._active

    def stats_all(self) -> Dict[str, dict]:
        """Return a snapshot from every project (for sidebar summary cards)."""
        result: Dict[str, dict] = {}
        with self._lock:
            names = list(self._projects.keys())
        for name in names:
            gov = self.get(name)
            if gov:
                try:
                    s = gov.get_stats()          # type: ignore[union-attr]
                    result[name] = {
                        "total_calls":       s.get("total_calls", 0),
                        "total_cost_usd":    s.get("total_cost_usd", 0.0),
                        "total_tokens_used": s.get("total_tokens_used", 0),
                        "zombie_alerts":     len(s.get("zombie_alerts", [])),
                        "pools":             len(s.get("budget_pools", [])),
                    }
                except Exception:
                    result[name] = {}
        return result

    def delete(self, name: str) -> bool:
        """Remove a project from the registry (does not wipe its data)."""
        if name == "default":
            return False   # never delete the default project
        with self._lock:
            if name in self._projects:
                del self._projects[name]
                if self._active == name:
                    self._active = "default"
                logger.info("project_deleted", project=name)
                return True
            return False


# Global singleton
registry = ProjectRegistry()
# Seed the default project
registry.get_or_create("default")
