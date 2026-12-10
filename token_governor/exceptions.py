"""
Typed exception hierarchy for Token Governor.
Never raise a bare Exception or use bare except.
"""
from __future__ import annotations


class TokenGovernorError(Exception):
    """Base exception for all Token Governor errors."""


class BudgetExceededError(TokenGovernorError):
    """Raised when the token or cost budget is exhausted."""

    def __init__(self, spent: int | float, budget: int | float, unit: str = "tokens") -> None:
        self.spent = spent
        self.budget = budget
        self.unit = unit
        super().__init__(f"Budget exceeded: {spent} / {budget} {unit}")


class PolicyViolationError(TokenGovernorError):
    """Raised when a governance policy blocks a call."""

    def __init__(self, policy: str, reason: str) -> None:
        self.policy = policy
        self.reason = reason
        super().__init__(f"Policy '{policy}' blocked call: {reason}")


class AuthenticationError(TokenGovernorError):
    """Invalid or missing API key."""


class ConfigurationError(TokenGovernorError):
    """Invalid configuration detected at startup."""


class PersistenceError(TokenGovernorError):
    """Database read/write failure."""

    def __init__(self, operation: str, cause: Exception) -> None:
        self.operation = operation
        self.cause = cause
        super().__init__(f"Persistence error during '{operation}': {cause}")


class PatchError(TokenGovernorError):
    """Failed to monkey-patch a framework."""

    def __init__(self, framework: str, cause: Exception) -> None:
        self.framework = framework
        self.cause = cause
        super().__init__(f"Failed to patch '{framework}': {cause}")


class DashboardError(TokenGovernorError):
    """Dashboard server error."""
