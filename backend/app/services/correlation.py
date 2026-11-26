"""Compatibility alias: correlation logic lives in :mod:`app.services.dependencies`."""

from __future__ import annotations

from app.services.dependencies import (  # noqa: F401
    dependency_state as correlation_for,
)
from app.services.dependencies import (
    dependency_state,
    down_upstreams,
    extract_dependency_ids,
    is_blocked,
    load_upstreams,
    refresh_dependents_after_check,
    validate_dependencies,
)

get_correlation = dependency_state
correlation_state = dependency_state
blocked_by_down_upstream = is_blocked
affected_upstreams = down_upstreams

__all__ = [
    "correlation_for",
    "dependency_state",
    "get_correlation",
    "correlation_state",
    "down_upstreams",
    "affected_upstreams",
    "extract_dependency_ids",
    "is_blocked",
    "blocked_by_down_upstream",
    "load_upstreams",
    "refresh_dependents_after_check",
    "validate_dependencies",
]
