"""
Token Governor v2.0 — Enterprise-grade autonomous token governance for LLM agents.

Auto-patches all installed LLM frameworks at import time.
"""
from token_governor._version import __version__
from token_governor.config import Settings, get_settings
from token_governor.governor import TokenGovernor, governor
from token_governor.patch import patch_all, unpatch_all

__all__ = [
    "__version__",
    "Settings",
    "get_settings",
    "TokenGovernor",
    "governor",
    "patch_all",
    "unpatch_all",
]

# Auto-patch on import (can be disabled via TG_AUTO_PATCH=false)
_settings = get_settings()
if _settings.auto_patch:
    patch_all()
